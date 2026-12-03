"""Zero-dependency JSON-RPC 2.0 over stdio LSP diagnostics client.

Speaks Content-Length framed LSP messages (``initialize`` -> ``initialized`` ->
``textDocument/didOpen`` -> ``textDocument/publishDiagnostics`` -> ``shutdown``
-> ``exit``) to local language servers when installed on PATH, or to an
injectable ``runner`` callable for offline testing.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ctx import safety

LSP_SERVERS: dict[str, list[str]] = {
    ".py": ["pyright-langserver", "--stdio"],
    ".ts": ["typescript-language-server", "--stdio"],
    ".tsx": ["typescript-language-server", "--stdio"],
    ".go": ["gopls"],
    ".rs": ["rust-analyzer"],
}

_LANGUAGE_IDS: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescriptreact",
    ".go": "go",
    ".rs": "rust",
}

_SEVERITY_MAP: dict[int, str] = {
    1: "error",
    2: "warning",
    3: "information",
    4: "hint",
}

LspRunner = Callable[[list[str], bytes, Path, float], bytes]


def encode_lsp_message(payload: dict) -> bytes:
    """Encode a JSON-RPC 2.0 dict as a Content-Length framed LSP message."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def _decode_lsp_stream(data: bytes) -> tuple[list[dict], bytes]:
    """Decode all complete Content-Length framed JSON-RPC messages from ``data``.

    Returns ``(messages, remainder_bytes)`` so streaming pipe readers can
    preserve partial frames across reads.
    """
    buf = bytes(data or b"")
    messages: list[dict] = []
    pos = 0
    total = len(buf)

    while pos < total:
        # Skip leading whitespace / blank keepalive lines between frames if any
        while pos < total and buf[pos:pos + 1] in (b"\r", b"\n"):
            pos += 1
        if pos >= total:
            break

        sep_idx = buf.find(b"\r\n\r\n", pos)
        sep_len = 4
        if sep_idx < 0:
            sep_idx = buf.find(b"\n\n", pos)
            sep_len = 2
        if sep_idx < 0:
            # Incomplete header block
            break

        header_raw = buf[pos:sep_idx].decode("ascii", errors="replace")
        content_length: int | None = None
        for line in header_raw.splitlines():
            key, colon, val = line.partition(":")
            if colon and key.strip().lower() == "content-length":
                try:
                    content_length = int(val.strip())
                except ValueError:
                    content_length = None
                break

        body_start = sep_idx + sep_len
        if content_length is None or content_length < 0:
            # Malformed header; advance past it to avoid infinite loops
            pos = body_start
            continue

        body_end = body_start + content_length
        if body_end > total:
            # Incomplete body; wait for more bytes
            break

        body_bytes = buf[body_start:body_end]
        pos = body_end
        try:
            decoded = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(decoded, dict):
            messages.append(decoded)

    return messages, buf[pos:]


def decode_lsp_messages(data: bytes) -> list[dict]:
    """Decode all complete Content-Length framed JSON-RPC messages in ``data``."""
    messages, _remainder = _decode_lsp_stream(data)
    return messages


def _severity_name(raw: object) -> str:
    if isinstance(raw, int) and raw in _SEVERITY_MAP:
        return _SEVERITY_MAP[raw]
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"error", "warning", "information", "hint"}:
            return low
    return "warning"


def _uri_to_rel(uri: str, code_root: Path, uri_to_rel: dict[str, str]) -> str | None:
    if not uri:
        return None
    if uri in uri_to_rel:
        return uri_to_rel[uri]
    unquoted = urllib.parse.unquote(uri)
    if unquoted in uri_to_rel:
        return uri_to_rel[unquoted]
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme != "file":
        return None
    try:
        fs_path = Path(urllib.request.url2pathname(parsed.path)).resolve()
        rel = fs_path.relative_to(code_root).as_posix()
    except (ValueError, OSError):
        return None
    if safety.secret_by(rel):
        return None
    return rel


def _build_session_messages(
    code_root: Path,
    entries: list[tuple[str, str, str, str]],
) -> tuple[dict, dict, list[dict], dict, dict]:
    """Build standard LSP request/notification dicts for one server session.

    ``entries`` is a list of ``(rel_path, uri, language_id, text)``.
    """
    init_req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "processId": os.getpid(),
            "rootUri": code_root.as_uri(),
            "capabilities": {
                "textDocument": {
                    "publishDiagnostics": {},
                },
            },
        },
    }
    initialized_notif = {
        "jsonrpc": "2.0",
        "method": "initialized",
        "params": {},
    }
    did_open_notifs = [
        {
            "jsonrpc": "2.0",
            "method": "textDocument/didOpen",
            "params": {
                "textDocument": {
                    "uri": uri,
                    "languageId": lang_id,
                    "version": 1,
                    "text": text,
                },
            },
        }
        for _rel, uri, lang_id, text in entries
    ]
    shutdown_req = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "shutdown",
        "params": None,
    }
    exit_notif = {
        "jsonrpc": "2.0",
        "method": "exit",
        "params": None,
    }
    return init_req, initialized_notif, did_open_notifs, shutdown_req, exit_notif


def _extract_diagnostics(
    messages: list[dict],
    code_root: Path,
    uri_to_rel: dict[str, str],
) -> list[dict]:
    """Extract normalized diagnostics from ``textDocument/publishDiagnostics`` messages."""
    latest_by_rel: dict[str, list[dict]] = {}
    for msg in messages:
        if msg.get("method") != "textDocument/publishDiagnostics":
            continue
        params = msg.get("params")
        if not isinstance(params, dict):
            continue
        uri = str(params.get("uri") or "")
        rel = _uri_to_rel(uri, code_root, uri_to_rel)
        if not rel:
            continue
        raw_diags = params.get("diagnostics")
        if not isinstance(raw_diags, list):
            continue
        parsed: list[dict] = []
        for item in raw_diags:
            if not isinstance(item, dict):
                continue
            rng = item.get("range")
            start = rng.get("start") if isinstance(rng, dict) else None
            raw_line = start.get("line", 0) if isinstance(start, dict) else 0
            try:
                line_num = max(1, int(raw_line) + 1)
            except (TypeError, ValueError):
                line_num = 1
            parsed.append({
                "path": rel,
                "line": line_num,
                "severity": _severity_name(item.get("severity")),
                "message": str(item.get("message") or "").strip(),
            })
        latest_by_rel[rel] = parsed

    out: list[dict] = []
    for rel in sorted(latest_by_rel):
        out.extend(latest_by_rel[rel])
    out.sort(key=lambda d: (d["path"], d["line"], d["severity"], d["message"]))
    return out


def _run_lsp_subprocess(
    cmd: list[str],
    code_root: Path,
    entries: list[tuple[str, str, str, str]],
    timeout: float,
) -> list[dict]:
    init_req, initialized_notif, did_open_notifs, shutdown_req, exit_notif = (
        _build_session_messages(code_root, entries)
    )
    opened_uris = {uri for _rel, uri, _lang, _txt in entries}
    deadline = time.monotonic() + max(0.5, float(timeout))
    msg_queue: queue.Queue[dict | None] = queue.Queue()

    proc = subprocess.Popen(
        cmd,
        cwd=str(code_root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    def _reader() -> None:
        buf = b""
        assert proc.stdout is not None
        try:
            while True:
                chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
                if not chunk:
                    break
                buf += chunk
                msgs, buf = _decode_lsp_stream(buf)
                for m in msgs:
                    msg_queue.put(m)
        except OSError:
            pass  # LSP server stdout closed during shutdown
        finally:
            msg_queue.put(None)

    def _send(payload: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(encode_lsp_message(payload))
        proc.stdin.flush()

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()
    collected: list[dict] = []

    try:
        _send(init_req)
        # Wait for initialize response (id == 1)
        init_done = False
        while not init_done and time.monotonic() < deadline:
            wait = max(0.01, min(0.25, deadline - time.monotonic()))
            try:
                msg = msg_queue.get(timeout=wait)
            except queue.Empty:
                continue
            if msg is None:
                break
            collected.append(msg)
            if msg.get("id") == 1:
                init_done = True

        if init_done:
            _send(initialized_notif)
            for notif in did_open_notifs:
                _send(notif)

            seen_uris: set[str] = set()
            while time.monotonic() < deadline:
                wait = max(0.01, min(0.25, deadline - time.monotonic()))
                try:
                    msg = msg_queue.get(timeout=wait)
                except queue.Empty:
                    if seen_uris >= opened_uris:
                        break
                    continue
                if msg is None:
                    break
                collected.append(msg)
                if msg.get("method") == "textDocument/publishDiagnostics":
                    params = msg.get("params") or {}
                    uri = str(params.get("uri") or "")
                    if uri:
                        seen_uris.add(uri)
                    if seen_uris >= opened_uris:
                        break

            try:
                _send(shutdown_req)
                shut_deadline = min(deadline, time.monotonic() + 1.0)
                while time.monotonic() < shut_deadline:
                    wait = max(0.01, min(0.1, shut_deadline - time.monotonic()))
                    try:
                        msg = msg_queue.get(timeout=wait)
                    except queue.Empty:
                        continue
                    if msg is None:
                        break
                    collected.append(msg)
                    if msg.get("id") == 2:
                        break
                _send(exit_notif)
            except OSError:
                pass  # LSP server may already have closed stdin before exit
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass  # best-effort stdin close during LSP teardown
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass  # best-effort stdout close during LSP teardown

    return collected


def collect_diagnostics(
    code_dir: Path,
    rel_paths: list[str],
    *,
    runner: LspRunner | None = None,
    timeout: float = 10.0,
) -> dict:
    """Collect LSP diagnostics for ``rel_paths`` inside ``code_dir``.

    Returns ``{"available": bool, "server": str, "diagnostics":
    [{"path": str, "line": int, "severity": str, "message": str}]}``.
    Gracefully returns ``available=False`` when the matching server binary is
    not on PATH. When ``runner`` is supplied, it is called as
    ``runner(cmd, stdin_bytes, code_root, timeout) -> stdout_bytes`` so tests
    can exercise the full ``initialize`` -> ``textDocument/didOpen`` ->
    ``textDocument/publishDiagnostics`` -> ``shutdown`` exchange offline.
    """
    code_root = Path(code_dir).resolve()
    if not code_root.is_dir() or not rel_paths:
        return {"available": False, "server": "", "diagnostics": []}

    grouped: dict[tuple[str, ...], list[tuple[str, str, str, str]]] = {}
    uri_to_rel: dict[str, str] = {}
    seen_rels: set[str] = set()

    for raw_rel in rel_paths:
        clean = str(raw_rel or "").strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        if not clean or clean.startswith("/") or ".." in Path(clean).parts:
            continue
        if safety.secret_by(clean):
            continue
        target = (code_root / clean).resolve()
        if not target.is_relative_to(code_root) or not target.is_file():
            continue
        resolved_rel = target.relative_to(code_root).as_posix()
        if resolved_rel in seen_rels or safety.secret_by(resolved_rel):
            continue
        ext = target.suffix.casefold()
        cmd = LSP_SERVERS.get(ext)
        if not cmd:
            continue
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        seen_rels.add(resolved_rel)
        uri = target.as_uri()
        uri_to_rel[uri] = resolved_rel
        uri_to_rel[urllib.parse.unquote(uri)] = resolved_rel
        lang_id = _LANGUAGE_IDS.get(ext, "plaintext")
        grouped.setdefault(tuple(cmd), []).append((resolved_rel, uri, lang_id, text))

    if not grouped:
        return {"available": False, "server": "", "diagnostics": []}

    ran_servers: list[str] = []
    missing_servers: list[str] = []
    all_diagnostics: list[dict] = []

    for cmd_tuple, entries in grouped.items():
        cmd = list(cmd_tuple)
        server_name = cmd[0]
        if runner is None:
            if shutil.which(server_name) is None:
                missing_servers.append(server_name)
                continue
            try:
                messages = _run_lsp_subprocess(cmd, code_root, entries, timeout)
            except (OSError, subprocess.SubprocessError):
                missing_servers.append(server_name)
                continue
        else:
            init_req, initialized_notif, did_open_notifs, shutdown_req, exit_notif = (
                _build_session_messages(code_root, entries)
            )
            wire_parts = [
                encode_lsp_message(init_req),
                encode_lsp_message(initialized_notif),
                *(encode_lsp_message(n) for n in did_open_notifs),
                encode_lsp_message(shutdown_req),
                encode_lsp_message(exit_notif),
            ]
            wire_in = b"".join(wire_parts)
            try:
                raw_out = runner(cmd, wire_in, code_root, timeout)
            except (FileNotFoundError, OSError, TimeoutError):
                missing_servers.append(server_name)
                continue
            messages = decode_lsp_messages(raw_out if isinstance(raw_out, bytes | bytearray) else b"")

        ran_servers.append(server_name)
        all_diagnostics.extend(_extract_diagnostics(messages, code_root, uri_to_rel))

    if not ran_servers:
        return {
            "available": False,
            "server": ", ".join(missing_servers),
            "diagnostics": [],
        }

    all_diagnostics.sort(key=lambda d: (d["path"], d["line"], d["severity"], d["message"]))
    return {
        "available": True,
        "server": ", ".join(ran_servers),
        "diagnostics": all_diagnostics,
    }
