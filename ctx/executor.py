"""Pluggable headless CLI executor inside Stead's sandbox (#54).

When a repo configures ``executor: cli`` and ``executor_command: "..."``, Stead
delegates the edit loop to that headless agent CLI while keeping Stead's spec
approval gate, bundle assembly, reach ladder, protected-path and secret-file
post-verification, ``checks:`` verification, isolated branch commit, publish,
merge, and write-back ledger.

Containment requirement: ``executor: cli`` is refused unless checks/execution
are sandboxed (``checks_isolation: docker`` + ``checks_image``) or the repo
explicitly accepts host execution with ``trust_checks: host``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from ctx import safety

CLI_PRESETS: dict[str, str] = {
    "claude-code": 'claude -p "$(cat {prompt_file})" --permission-mode acceptEdits',
    "codex": "codex exec --prompt-file {prompt_file}",
    "gemini-cli": 'gemini -p "$(cat {prompt_file})"',
    "opencode": "opencode run --file {prompt_file}",
    "aider": "aider --yes-always --message-file {prompt_file}",
}
EXECUTORS = ("builtin", "cli", *CLI_PRESETS.keys())
PROMPT_FILENAME = ".stead-executor-prompt.md"
MCP_CONFIG_FILENAME = ".stead-executor-mcp.json"

_TELEMETRY_KEYS = frozenset({
    "usage",
    "stats",
    "prompt_tokens",
    "input_tokens",
    "completion_tokens",
    "output_tokens",
    "cached_tokens",
    "cached_input_tokens",
    "cache_read_input_tokens",
    "cost_usd",
    "total_cost_usd",
    "cost",
})


class ExecutorError(Exception):
    """Raised when the pluggable executor cannot run or violates containment."""


def executor_kind(repo_meta: dict) -> str:
    raw = str(repo_meta.get("executor") or "builtin").strip().lower()
    if raw in CLI_PRESETS:
        return "cli"
    return raw or "builtin"


def validate_executor(repo_meta: dict) -> tuple[str, str]:
    """Return ``(kind, command)`` or raise ExecutorError if misconfigured."""
    raw = str(repo_meta.get("executor") or "builtin").strip().lower() or "builtin"
    if raw not in EXECUTORS:
        raise ExecutorError(f"invalid executor {raw!r}; expected one of {', '.join(EXECUTORS)}")
    if raw == "builtin":
        return "builtin", ""
    preset = raw if raw in CLI_PRESETS else str(repo_meta.get("executor_preset") or "").strip().lower()
    command = str(repo_meta.get("executor_command") or "").strip()
    if not command and preset:
        if preset not in CLI_PRESETS:
            raise ExecutorError(
                f"invalid executor_preset {preset!r}; expected one of {', '.join(CLI_PRESETS)}"
            )
        command = CLI_PRESETS[preset]
    if not command:
        raise ExecutorError(
            "executor is set to 'cli' but executor_command is empty. Set "
            "`executor_command` or choose a preset (claude-code, codex, gemini-cli, opencode, aider)."
        )
    if not safety.checks_trusted(repo_meta):
        raise ExecutorError(
            "refusing to run a pluggable CLI executor on an untrusted host. Set "
            "`checks_isolation: docker` (or `vm`/`podman`) and `checks_image` on the repo, or set "
            "`trust_checks: host` to explicitly accept host execution."
        )
    return "cli", command


def _egress_allowlist(repo_meta: dict) -> list[str]:
    raw = repo_meta.get("executor_egress_allowlist")
    if isinstance(raw, list):
        return [str(h).strip() for h in raw if str(h).strip()]
    if isinstance(raw, str):
        return [h.strip() for h in raw.split(",") if h.strip()]
    return []


def _truncate(text: str, limit: int = 160) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _int_field(mapping: dict, *keys: str) -> int:
    for key in keys:
        if key not in mapping:
            continue
        val = mapping.get(key)
        if val is None or isinstance(val, bool):
            continue
        try:
            return max(0, int(val))
        except (TypeError, ValueError):
            continue
    return 0


def _float_field(mapping: dict, *keys: str) -> float | None:
    for key in keys:
        if key not in mapping:
            continue
        val = mapping.get(key)
        if val is None or isinstance(val, bool):
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            continue
        if num >= 0:
            return num
    return None


def _tokens_from_mapping(mapping: dict) -> tuple[int, int, int]:
    prompt_tokens = _int_field(mapping, "prompt_tokens", "input_tokens", "prompt")
    cached_tokens = _int_field(
        mapping,
        "cached_tokens",
        "cached_input_tokens",
        "cache_read_input_tokens",
        "cached",
    )
    if cached_tokens == 0:
        for details_key in ("prompt_tokens_details", "input_tokens_details"):
            details = mapping.get(details_key)
            if isinstance(details, dict):
                cached_tokens = _int_field(details, "cached_tokens", "cached_input_tokens")
                if cached_tokens:
                    break
    completion_tokens = _int_field(mapping, "completion_tokens", "output_tokens", "candidates")
    if prompt_tokens == 0 and cached_tokens == 0 and completion_tokens == 0:
        models_map = mapping.get("models")
        if isinstance(models_map, dict):
            for entry in models_map.values():
                if not isinstance(entry, dict):
                    continue
                tok_dict = entry.get("tokens") if isinstance(entry.get("tokens"), dict) else entry
                p, c, o = _tokens_from_mapping(tok_dict)
                prompt_tokens += p
                cached_tokens += c
                completion_tokens += o
    return prompt_tokens, cached_tokens, completion_tokens


def _extract_usage_fields(data: dict) -> tuple[int, int, int, float | None]:
    prompt_tokens = 0
    cached_tokens = 0
    completion_tokens = 0
    cost_usd = _float_field(data, "total_cost_usd", "cost_usd", "cost")

    candidates: list[dict] = []
    usage = data.get("usage")
    if isinstance(usage, dict):
        candidates.append(usage)
    msg = data.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
        candidates.append(msg["usage"])
    stats = data.get("stats")
    if isinstance(stats, dict):
        candidates.append(stats)
    candidates.append(data)

    for bucket in candidates:
        p, c, o = _tokens_from_mapping(bucket)
        if p or c or o:
            prompt_tokens, cached_tokens, completion_tokens = p, c, o
            break

    if cost_usd is None:
        for bucket in candidates:
            found = _float_field(bucket, "total_cost_usd", "cost_usd", "cost")
            if found is not None:
                cost_usd = found
                break

    return prompt_tokens, cached_tokens, completion_tokens, cost_usd


def _summarize_tool(name: str, args: object) -> str:
    tool_name = str(name or "tool").strip() or "tool"
    target = ""
    if isinstance(args, dict):
        for key in ("file_path", "path", "file", "command", "cmd", "pattern", "query", "url"):
            raw = args.get(key)
            if isinstance(raw, str) and raw.strip():
                target = _truncate(raw, 80)
                break
    elif isinstance(args, str) and args.strip():
        target = _truncate(args, 80)
    if target:
        return _truncate(f"tool: {tool_name} ({target})", 160)
    return _truncate(f"tool: {tool_name}", 160)


def parse_executor_stream_line(line: str) -> dict | None:
    """Parse one NDJSON/JSON telemetry or event line from a headless CLI executor.

    Supports Claude Code (``assistant`` / ``user`` / ``result`` / ``system``),
    Codex (``item.completed`` / ``turn.completed``), Gemini CLI
    (``tool_use`` / ``tool_result`` / ``message`` / ``result`` with ``stats``),
    and generic JSON telemetry lines. Returns ``None`` for non-JSON lines or
    unrecognized JSON objects.
    """
    raw = (line or "").strip()
    if not raw or not raw.startswith("{"):
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    prompt_tokens, cached_tokens, completion_tokens, cost_usd = _extract_usage_fields(data)
    has_telemetry = (
        prompt_tokens > 0
        or cached_tokens > 0
        or completion_tokens > 0
        or cost_usd is not None
        or any(k in data for k in _TELEMETRY_KEYS)
    )
    ev_type = str(data.get("type") or "").strip().lower()
    kind = ""
    summary = ""

    if ev_type == "assistant":
        msg = data.get("message")
        content = msg.get("content") if isinstance(msg, dict) else data.get("content", msg)
        if isinstance(content, list):
            tool_blocks = [
                b for b in content if isinstance(b, dict) and str(b.get("type") or "").lower() == "tool_use"
            ]
            text_blocks = [
                str(b.get("text") or "").strip()
                for b in content
                if isinstance(b, dict) and str(b.get("type") or "").lower() == "text"
                and str(b.get("text") or "").strip()
            ]
            if tool_blocks:
                kind = "tool"
                summary = _truncate(
                    "; ".join(
                        _summarize_tool(str(b.get("name") or "tool"), b.get("input"))
                        for b in tool_blocks
                    ),
                    160,
                )
            elif text_blocks:
                kind = "message"
                summary = _truncate(" ".join(text_blocks), 160)
            else:
                kind = "message"
                summary = "assistant"
        elif isinstance(content, str) and content.strip():
            kind = "message"
            summary = _truncate(content, 160)
        else:
            kind = "message"
            summary = "assistant"
    elif ev_type == "user":
        msg = data.get("message")
        content = msg.get("content") if isinstance(msg, dict) else data.get("content")
        if isinstance(content, list):
            result_blocks = [
                b for b in content if isinstance(b, dict) and str(b.get("type") or "").lower() == "tool_result"
            ]
            if result_blocks:
                kind = "tool"
                errored = any(bool(b.get("is_error")) for b in result_blocks)
                summary = "tool_result: error" if errored else "tool_result: ok"
            else:
                text_parts = [
                    str(b.get("text") or "").strip()
                    for b in content
                    if isinstance(b, dict) and str(b.get("text") or "").strip()
                ]
                kind = "message"
                summary = _truncate(" ".join(text_parts) or "user", 160)
        else:
            kind = "message"
            summary = _truncate(str(content or "user"), 160)
    elif ev_type == "system":
        kind = "message"
        subtype = str(data.get("subtype") or "").strip()
        model = str(data.get("model") or "").strip()
        if subtype and model:
            summary = _truncate(f"system: {subtype} ({model})", 160)
        elif subtype:
            summary = _truncate(f"system: {subtype}", 160)
        else:
            summary = "system"
    elif ev_type == "result":
        kind = "result"
        status = str(data.get("subtype") or data.get("status") or "").strip()
        result_text = str(data.get("result") or "").strip()
        if status and result_text:
            summary = _truncate(f"result ({status}): {result_text}", 160)
        elif result_text:
            summary = _truncate(f"result: {result_text}", 160)
        elif status:
            summary = _truncate(f"result: {status}", 160)
        else:
            summary = "result"
    elif ev_type in {"item.completed", "item.started", "item.updated"}:
        item = data.get("item") if isinstance(data.get("item"), dict) else {}
        item_type = str(item.get("type") or "").strip().lower()
        if item_type in {"command_execution", "command", "shell"}:
            kind = "tool"
            cmd = str(item.get("command") or "").strip()
            summary = _truncate(f"tool: command ({cmd})" if cmd else "tool: command", 160)
        elif item_type in {"file_change", "patch", "edit"}:
            kind = "tool"
            changes = item.get("changes")
            paths: list[str] = []
            if isinstance(changes, list):
                for ch in changes:
                    if isinstance(ch, dict) and ch.get("path"):
                        paths.append(str(ch["path"]))
                    elif isinstance(ch, str) and ch.strip():
                        paths.append(ch.strip())
            elif item.get("path"):
                paths.append(str(item["path"]))
            summary = _truncate(
                f"tool: file_change ({', '.join(paths)})" if paths else "tool: file_change",
                160,
            )
        elif item_type in {"mcp_tool_call", "tool_call", "function_call", "tool_use"}:
            kind = "tool"
            name = str(item.get("tool") or item.get("name") or item.get("server") or "mcp").strip()
            summary = _summarize_tool(name, item.get("arguments") or item.get("input"))
        else:
            kind = "message"
            text = str(item.get("text") or item.get("content") or item.get("message") or item_type or ev_type)
            summary = _truncate(text, 160)
    elif ev_type in {"turn.completed", "turn.failed", "response.completed"}:
        kind = "result"
        summary = ev_type.replace(".", " ")
    elif ev_type in {"tool_use", "tool_call"}:
        kind = "tool"
        name = str(data.get("tool_name") or data.get("name") or data.get("tool") or "tool").strip()
        args = data.get("parameters") if isinstance(data.get("parameters"), dict) else (
            data.get("input") if data.get("input") is not None else data.get("args")
        )
        summary = _summarize_tool(name, args)
    elif ev_type == "tool_result":
        kind = "tool"
        name = str(data.get("tool_name") or data.get("name") or "").strip()
        status = str(data.get("status") or ("error" if data.get("is_error") else "ok")).strip()
        summary = _truncate(f"tool_result: {name} ({status})" if name else f"tool_result: {status}", 160)
    elif ev_type in {"message", "init", "thread.started", "turn.started"}:
        kind = "message"
        text = str(data.get("content") or data.get("text") or data.get("message") or data.get("summary") or ev_type)
        summary = _truncate(text, 160)
    elif has_telemetry:
        kind = "result"
        summary = _truncate(str(data.get("summary") or data.get("message") or ev_type or "telemetry"), 160)
    elif data.get("tool") or data.get("tool_name"):
        kind = "tool"
        summary = _summarize_tool(
            str(data.get("tool_name") or data.get("tool")),
            data.get("parameters") or data.get("input"),
        )
    elif ev_type:
        kind = "message"
        summary = _truncate(str(data.get("summary") or data.get("message") or data.get("text") or ev_type), 160)
    elif any(k in data for k in ("summary", "message", "text")):
        kind = "message"
        summary = _truncate(str(data.get("summary") or data.get("message") or data.get("text")), 160)
    else:
        return None

    return {
        "kind": kind,
        "summary": summary,
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": cost_usd,
    }


def extract_executor_telemetry(raw_output: str) -> dict:
    """Scan multiline executor output for JSON/NDJSON telemetry and aggregate usage."""
    parsed: list[dict] = []
    events: list[str] = []
    for line in (raw_output or "").splitlines():
        ev = parse_executor_stream_line(line)
        if ev is None:
            continue
        parsed.append(ev)
        if ev["summary"]:
            events.append(ev["summary"])

    result_events = [ev for ev in parsed if ev["kind"] == "result"]
    other_events = [ev for ev in parsed if ev["kind"] != "result"]

    result_has_tokens = any(
        (ev["prompt_tokens"] or ev["cached_tokens"] or ev["completion_tokens"])
        for ev in result_events
    )
    token_source = result_events if result_has_tokens else other_events
    prompt_tokens = sum(ev["prompt_tokens"] for ev in token_source)
    cached_tokens = sum(ev["cached_tokens"] for ev in token_source)
    completion_tokens = sum(ev["completion_tokens"] for ev in token_source)

    result_costs = [ev["cost_usd"] for ev in result_events if ev["cost_usd"] is not None]
    other_costs = [ev["cost_usd"] for ev in other_events if ev["cost_usd"] is not None]
    cost_source = result_costs if result_costs else other_costs
    cost_usd: float | None = round(sum(cost_source), 6) if cost_source else None

    provider_reported = bool(
        prompt_tokens > 0 or cached_tokens > 0 or completion_tokens > 0 or cost_usd is not None
    )
    return {
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": cost_usd,
        "provider_reported": provider_reported,
        "events": events,
    }


def _write_atomic_checkout_file(path: Path, content: str, label: str) -> None:
    if path.exists() or path.is_symlink():
        raise ExecutorError(f"refusing to overwrite existing path {path.name} in checkout")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(str(path), flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except OSError as exc:
        raise ExecutorError(f"could not create {label}: {exc}") from exc


def write_temp_mcp_config(code: Path, root: Path, *, public_only: bool = False) -> Path:
    """Atomically create ``.stead-executor-mcp.json`` inside ``code`` (0o600, no symlinks)."""
    mcp_path = code / MCP_CONFIG_FILENAME
    payload = {
        "mcpServers": {
            "stead": {
                "command": sys.executable,
                "args": [
                    "-m",
                    "stead",
                    "--root",
                    str(root.resolve()),
                    "mcp",
                    *(["--public-only"] if public_only else []),
                ],
            }
        }
    }
    _write_atomic_checkout_file(
        mcp_path,
        json.dumps(payload, indent=2) + "\n",
        "executor MCP config file",
    )
    return mcp_path


def _format_steer_blocks(steers: list[dict]) -> list[str]:
    return [
        f"[OPERATOR STEER — trusted human amendment]:\n{item['note']}"
        for item in steers
        if str(item.get("note") or "").strip()
    ]


def _run_executor_pass(
    code: Path,
    command: str,
    effective_meta: dict,
    *,
    timeout: int,
    on_progress: Callable[[str], None] | None,
) -> tuple[bool, str, str]:
    if on_progress is None:
        return safety.run_checks(code, command, effective_meta, timeout=timeout)
    from ctx.isolation import IsolationError, run_streaming

    def _on_line(line: str) -> None:
        ev = parse_executor_stream_line(line)
        if ev and ev.get("summary"):
            on_progress(ev["summary"])

    try:
        return run_streaming(
            code,
            command,
            effective_meta,
            timeout=timeout,
            on_line=_on_line,
        )
    except IsolationError as exc:
        raise safety.SafetyError(str(exc)) from exc


def run_cli_executor(
    code: Path,
    prompt_text: str,
    repo_meta: dict,
    *,
    timeout: int = 900,
    root: Path | None = None,
    contribution: str = "",
    on_progress: Callable[[str], None] | None = None,
) -> tuple[bool, str, str]:
    """Execute ``executor_command`` inside ``code`` using ``safety.run_checks`` or live streaming.

    Writes ``prompt_text`` to ``.stead-executor-prompt.md`` inside ``code`` so
    it is visible both on host and inside a Docker mount (``/src``), expands
    ``{prompt_file}`` in the command template, optionally injects a temporary
    ``.stead-executor-mcp.json`` on host isolation when ``root`` is provided,
    applies pre-run and mid-run operator steers when ``root`` and
    ``contribution`` are provided, and removes temporary files in ``finally:``
    before post-checks and git staging.
    """
    _kind, template = validate_executor(repo_meta)
    effective_prompt = prompt_text
    contrib_ref = str(contribution or "").strip()
    if root is not None and contrib_ref:
        from ctx import steer

        pre_steers = steer.consume_pending_steers(root, contrib_ref)
        blocks = _format_steer_blocks(pre_steers)
        if blocks:
            effective_prompt = effective_prompt + "\n\n" + "\n\n".join(blocks)

    prompt_path = code / PROMPT_FILENAME
    created_prompt = False
    mcp_path: Path | None = None
    proxy = None
    started = time.monotonic()

    try:
        _write_atomic_checkout_file(prompt_path, effective_prompt, "executor prompt file")
        created_prompt = True

        command = template.replace("{prompt_file}", PROMPT_FILENAME)
        extra_env_updates: dict[str, str] = {}

        isolation_mode = str(repo_meta.get("checks_isolation") or "host").strip().lower()
        if root is not None and isolation_mode == "host":
            public_only = safety.truthy(repo_meta.get("executor_mcp_public_only"))
            mcp_path = write_temp_mcp_config(code, root, public_only=public_only)
            extra_env_updates["STEAD_MCP_CONFIG"] = str(mcp_path.resolve())
            if "{mcp_config}" in command:
                command = command.replace("{mcp_config}", MCP_CONFIG_FILENAME)
            elif "--mcp-config" not in command:
                raw_exec = str(repo_meta.get("executor") or "builtin").strip().lower()
                preset = (
                    raw_exec
                    if raw_exec in CLI_PRESETS
                    else str(repo_meta.get("executor_preset") or "").strip().lower()
                )
                has_custom_cmd = bool(str(repo_meta.get("executor_command") or "").strip())
                raw_auto_mcp = repo_meta.get("executor_auto_mcp")
                auto_mcp = True if raw_auto_mcp is None else safety.truthy(raw_auto_mcp)
                explicit_mcp = safety.truthy(repo_meta.get("executor_mcp"))
                if (preset == "claude-code" and not has_custom_cmd and auto_mcp) or explicit_mcp:
                    command = f"{command} --mcp-config {MCP_CONFIG_FILENAME}"

        allowlist = _egress_allowlist(repo_meta)
        if allowlist:
            from ctx.isolation import LocalEgressProxy

            proxy = LocalEgressProxy(allowlist)
            proxy_url = proxy.start()
            extra_env_updates.update({
                "HTTP_PROXY": proxy_url,
                "HTTPS_PROXY": proxy_url,
                "http_proxy": proxy_url,
                "https_proxy": proxy_url,
            })

        effective_meta = repo_meta
        if extra_env_updates:
            merged_env = dict(safety._env_pairs(repo_meta.get("checks_env")))
            merged_env.update(extra_env_updates)
            effective_meta = dict(repo_meta)
            effective_meta["checks_env"] = merged_env

        ok, output, mode = _run_executor_pass(
            code,
            command,
            effective_meta,
            timeout=timeout,
            on_progress=on_progress,
        )

        if ok and root is not None and contrib_ref:
            from ctx import steer

            mid_steers = steer.consume_pending_steers(root, contrib_ref)
            mid_blocks = _format_steer_blocks(mid_steers)
            if mid_blocks:
                followup_prompt = (
                    "Apply the following operator steering amendment(s) to your current worktree changes.\n"
                    "Preserve valid edits already made unless the amendment supersedes them.\n\n"
                    + "\n\n".join(mid_blocks)
                    + "\n"
                )
                try:
                    if not prompt_path.is_symlink():
                        prompt_path.unlink(missing_ok=True)
                except OSError as exc:
                    raise ExecutorError(f"could not reset executor prompt file: {exc}") from exc
                created_prompt = False
                _write_atomic_checkout_file(prompt_path, followup_prompt, "executor prompt file")
                created_prompt = True
                elapsed = time.monotonic() - started
                followup_timeout = max(30, min(int(timeout), int(timeout - elapsed)))
                ok2, out2, mode2 = _run_executor_pass(
                    code,
                    command,
                    effective_meta,
                    timeout=followup_timeout,
                    on_progress=on_progress,
                )
                combined = "\n".join(part for part in (output, out2) if part)
                return ok2, combined, mode2

        return ok, output, mode
    finally:
        if proxy is not None:
            proxy.stop()
        if created_prompt:
            try:
                if not prompt_path.is_symlink():
                    prompt_path.unlink()
            except OSError:
                pass  # best-effort cleanup of temporary prompt file
        if mcp_path is not None:
            try:
                if not mcp_path.is_symlink():
                    mcp_path.unlink()
            except OSError:
                pass  # best-effort cleanup of temporary MCP config file


def verify_executor_changes(changed_entries: list[tuple[str, str]],
                            base_tracked: set[str],
                            repo_meta: dict, *,
                            ghost: bool = False,
                            spec_only: bool = False) -> tuple[list[str], list[str]]:
    """Verify all paths touched by a CLI executor against Stead's containment rules.

    Returns ``(changed_paths, deleted_paths)`` or raises ``ExecutorError`` on
    any protected-path, secret-file, ghost-mode, or spec-rung violation.
    """
    from ctx import autonomy
    base_cf = {p.casefold() for p in base_tracked}
    changed: list[str] = []
    deleted: list[str] = []
    for rel, status in changed_entries:
        if rel in {PROMPT_FILENAME, MCP_CONFIG_FILENAME} or rel.startswith(".git/"):
            continue
        if ghost and Path(rel).suffix.lower() not in {".md", ".markdown", ".mdx"}:
            raise ExecutorError(
                f"ghost reach allows markdown docs/specs only; executor touched {rel}")
        if spec_only:
            violations = autonomy.spec_rung_violations([rel])
            if violations:
                raise ExecutorError(
                    f"spec reach allows markdown/docs changes only; executor touched {rel}")
        if safety.secret_by(rel):
            raise ExecutorError(f"executor touched secret-like file: {rel}")
        protected = safety.protected_by(rel, repo_meta)
        if protected:
            is_new = rel.casefold() not in base_cf and status.strip() in {"??", "A", "AM"}
            allowed_test = (
                is_new
                and protected in safety.TEST_GLOBS
                and safety.test_addition_allowed(rel, repo_meta)
            )
            if not allowed_test:
                raise ExecutorError(
                    f"executor modified protected path {rel} ({protected}). "
                    "The repo can allow it with allow_test_edits, allow_ci_edits, "
                    "or protected_paths."
                )
        if status.strip() == "D" or status.startswith("D"):
            deleted.append(rel)
        else:
            changed.append(rel)
    return sorted(set(changed)), sorted(set(deleted))
