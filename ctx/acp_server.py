"""Zero-dependency Agent Client Protocol (ACP) JSON-RPC 2.0 server (`stead acp`).

Exposes Stead over stdio (newline-delimited JSON or Content-Length framing) so
ACP-compatible editors (Zed, JetBrains, Obsidian, Neovim) can connect to Stead
as a spec-gated context and coding agent with zero third-party dependencies.

Supports:
- ``initialize``
- ``ping``
- ``session/new`` (binds optional ``repo`` or auto-resolves repo from ``cwd`` via ``code_path``)
- ``session/load`` (resumes/inspects a session and returns prior history messages)
- ``session/cancel`` (marks an active session prompt cancelled)
- ``session/prompt`` (streams ``session/update`` notifications for ``plan`` and
  ``agent_message_chunk``; works deterministically offline and optionally drafts
  a provenance-cited answer with the configured Stead ``draft`` model when
  ``use_model=True``).
"""

from __future__ import annotations

import io
import json
import re
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from ctx import __version__, bundle, doctor, graph, models, objects

PROTOCOL_VERSION = "2025-11-01"
SUPPORTED_ACP_CLIENTS = ("zed", "jetbrains", "neovim", "generic")

_CONTRIB_REF_RE = re.compile(r"\b(contribution-[a-z0-9][a-z0-9_-]*)\b", re.IGNORECASE)
_DOCTOR_RE = re.compile(r"\b(?:doctor|drift|lint|health\s*check)\b", re.IGNORECASE)
_STATUS_RE = re.compile(
    r"\b(?:repo\s+status|workspace\s+status|status|summary|summarize|overview|onboard)\b",
    re.IGNORECASE,
)
_DEAD_END_HEADING_RE = re.compile(
    r"^##+\s*(?:dead\s*ends?|rejected(?:\s+approaches?)?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)

NotifyFn = Callable[[dict], None]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _object_visibility(otype: str, meta: dict) -> str:
    default_vis = "public" if otype in ("repo", "contribution") else "private"
    return str(meta.get("visibility") or default_vis).strip().lower()


def _resolve_repo_ref(root: Path, repo_ref: str) -> str:
    ref = str(repo_ref or "").strip()
    if not ref:
        return ""
    found = objects.find(root, "repo", ref)
    if found is None:
        return ref
    path, meta, _body = found
    return str(meta.get("id") or path.stem)


def resolve_repo_for_cwd(root: Path, cwd: str) -> str:
    """Resolve the Stead repo ID whose ``code_path`` matches or contains ``cwd``."""
    raw_cwd = str(cwd or "").strip()
    if not raw_cwd:
        return ""
    try:
        target = Path(raw_cwd).expanduser().resolve()
    except OSError:
        return ""

    best_repo = ""
    best_depth = -1
    for path, meta, _body in objects.iter_objects(root, "repo"):
        raw_code = str(meta.get("code_path") or "").strip()
        if not raw_code:
            continue
        try:
            code_dir = Path(raw_code).expanduser().resolve()
        except OSError:
            continue
        if target == code_dir or target.is_relative_to(code_dir):
            depth = len(code_dir.parts)
            if depth > best_depth:
                best_depth = depth
                best_repo = str(meta.get("id") or path.stem)
    return best_repo


def _extract_prompt_parts(raw_prompt: object) -> tuple[str, list[dict]]:
    """Extract user text and any embedded context blocks from ACP prompt input."""
    if isinstance(raw_prompt, str):
        return raw_prompt.strip(), []
    if not isinstance(raw_prompt, list):
        return "", []

    texts: list[str] = []
    embedded: list[dict] = []
    for block in raw_prompt:
        if isinstance(block, str):
            if block.strip():
                texts.append(block.strip())
            continue
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "text").strip().lower()
        if btype == "text":
            txt = str(block.get("text") or "").strip()
            if txt:
                texts.append(txt)
        elif btype in ("resource", "context", "embedded_context", "resource_link"):
            res = block.get("resource") if isinstance(block.get("resource"), dict) else block
            uri = str(res.get("uri") or block.get("uri") or "").strip()
            txt = str(res.get("text") or block.get("text") or "").strip()
            name = str(res.get("name") or block.get("name") or "").strip()
            embedded.append({"type": btype, "uri": uri, "name": name, "text": txt})
            if txt:
                texts.append(txt)
    return "\n\n".join(texts).strip(), embedded


def _extract_dead_end_lines(body: str) -> list[str]:
    match = _DEAD_END_HEADING_RE.search(body or "")
    if not match:
        return []
    tail = (body or "")[match.end():]
    next_heading = re.search(r"^##+\s+", tail, re.MULTILINE)
    section = tail[:next_heading.start()] if next_heading else tail
    out: list[str] = []
    for line in section.splitlines():
        stripped = line.strip()
        if stripped:
            out.append(stripped)
        if len(out) >= 4:
            break
    return out


def _collect_decisions_and_dead_ends(
    root: Path,
    repo_id: str,
    *,
    public_only: bool = False,
) -> tuple[list[dict], list[dict]]:
    decisions: list[dict] = []
    dead_ends: list[dict] = []

    for path, meta, _body in objects.iter_objects(root, "document"):
        if public_only and _object_visibility("document", meta) != "public":
            continue
        oid = str(meta.get("id") or path.stem)
        title = str(meta.get("title") or oid)
        rel_path = path.relative_to(root).as_posix()
        tags = meta.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        tag_set = {str(t).lower() for t in tags}
        rel = meta.get("related") or []
        if isinstance(rel, str):
            rel = [rel]
        if repo_id and repo_id not in rel and str(meta.get("repo") or "") != repo_id:
            continue
        if "decision" in tag_set and len(decisions) < 5:
            decisions.append({"id": oid, "type": "document", "title": title, "path": rel_path})
        status = str(meta.get("status") or "").lower()
        if (status == "rejected" or "dead-end" in tag_set) and len(dead_ends) < 5:
            dead_ends.append({
                "id": oid,
                "type": "document",
                "title": title,
                "path": rel_path,
                "note": "rejected document" if status == "rejected" else "dead-end note",
            })

    for path, meta, body in objects.iter_objects(root, "contribution"):
        if public_only and _object_visibility("contribution", meta) != "public":
            continue
        if repo_id and str(meta.get("repo") or "") != repo_id:
            continue
        lines = _extract_dead_end_lines(body)
        if lines and len(dead_ends) < 5:
            cid = str(meta.get("id") or path.stem)
            dead_ends.append({
                "id": cid,
                "type": "contribution",
                "title": str(meta.get("title") or cid),
                "path": path.relative_to(root).as_posix(),
                "note": " ".join(lines)[:200],
            })

    return decisions, dead_ends


def _summarize_repo_status(
    root: Path,
    repo_id: str,
    *,
    public_only: bool = False,
) -> tuple[str, list[dict]]:
    provenance: list[dict] = []
    if repo_id:
        found = objects.find(root, "repo", repo_id)
        if found is None:
            return f"Repository `{repo_id}` was not found in this Stead workspace.", []
        rpath, rmeta, _rbody = found
        if public_only and _object_visibility("repo", rmeta) != "public":
            return f"Repository `{repo_id}` is hidden in public-only mode.", []
        rid = str(rmeta.get("id") or rpath.stem)
        title = str(rmeta.get("title") or rid)
        provenance.append({
            "id": rid,
            "type": "repo",
            "title": title,
            "path": rpath.relative_to(root).as_posix(),
        })

        open_specs: list[dict] = []
        merged_specs = 0
        for cpath, cmeta, _cbody in objects.iter_objects(root, "contribution"):
            if str(cmeta.get("repo") or "") != rid:
                continue
            if public_only and _object_visibility("contribution", cmeta) != "public":
                continue
            state = str(cmeta.get("state") or "open").lower()
            if state == "merged":
                merged_specs += 1
            elif state == "open":
                cid = str(cmeta.get("id") or cpath.stem)
                entry = {
                    "id": cid,
                    "type": "contribution",
                    "title": str(cmeta.get("title") or cid),
                    "path": cpath.relative_to(root).as_posix(),
                }
                open_specs.append(entry)
                if len(provenance) < 12:
                    provenance.append(entry)

        decisions, dead_ends = _collect_decisions_and_dead_ends(root, rid, public_only=public_only)
        for dec in decisions:
            if len(provenance) < 12:
                provenance.append(dec)

        lines = [
            f"### Repo status — {title} (`{rid}`)",
            f"- **Status:** `{rmeta.get('status') or 'active'}` · **Autonomy reach:** `{rmeta.get('reach') or 'observe'}`",
        ]
        if rmeta.get("checks"):
            lines.append(f"- **Checks:** `{rmeta['checks']}`")
        if rmeta.get("code_path"):
            lines.append(f"- **Code path:** `{rmeta['code_path']}`")
        lines.append(f"- **Specs:** {len(open_specs)} open, {merged_specs} merged")
        if open_specs:
            lines.append("")
            lines.append("**Open specs / contributions:**")
            for sp in open_specs[:5]:
                lines.append(f"- `{sp['id']}` — {sp['title']} (`{sp['path']}`)")
        if decisions:
            lines.append("")
            lines.append("**Recent decisions (ADRs):**")
            for dec in decisions:
                lines.append(f"- `{dec['id']}` — {dec['title']} (`{dec['path']}`)")
        if dead_ends:
            lines.append("")
            lines.append("**Dead ends / rejected approaches:**")
            for de in dead_ends:
                lines.append(f"- `{de['id']}` — {de['title']}: {de['note']}")
        return "\n".join(lines), provenance

    # No single repo bound: summarize all visible repos in the workspace.
    repos: list[dict] = []
    for rpath, rmeta, _rbody in objects.iter_objects(root, "repo"):
        if public_only and _object_visibility("repo", rmeta) != "public":
            continue
        rid = str(rmeta.get("id") or rpath.stem)
        entry = {
            "id": rid,
            "type": "repo",
            "title": str(rmeta.get("title") or rid),
            "reach": str(rmeta.get("reach") or "observe"),
            "status": str(rmeta.get("status") or "active"),
            "path": rpath.relative_to(root).as_posix(),
        }
        repos.append(entry)
        provenance.append({
            "id": entry["id"],
            "type": "repo",
            "title": entry["title"],
            "path": entry["path"],
        })
    repos.sort(key=lambda r: r["id"])
    lines = [f"### Workspace status ({len(repos)} repos)"]
    if not repos:
        lines.append("- No repositories are registered in this Stead workspace yet.")
    else:
        for r in repos:
            lines.append(f"- `{r['id']}` — {r['title']} (status: `{r['status']}`, reach: `{r['reach']}`)")
    return "\n".join(lines), provenance


def _chunk_text(text: str, *, chunk_size: int = 400) -> list[str]:
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    lines = text.splitlines(keepends=True)
    buf = ""
    for line in lines:
        if buf and len(buf) + len(line) > chunk_size:
            chunks.append(buf)
            buf = line
        else:
            buf += line
    if buf:
        chunks.append(buf)
    return chunks


class AcpServer:
    """Stateful JSON-RPC 2.0 ACP server bound to one Stead workspace root."""

    def __init__(
        self,
        root: Path,
        *,
        public_only: bool = False,
        use_model: bool = False,
        model_transport=None,
    ) -> None:
        self.root = Path(root)
        self.public_only = bool(public_only)
        self.use_model = bool(use_model)
        self.model_transport = model_transport
        self.sessions: dict[str, dict] = {}

    def _emit_update(self, notify: NotifyFn | None, session_id: str, update: dict) -> None:
        if notify is None:
            return
        notify({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": session_id,
                "update": update,
            },
        })

    def _plan_entries(self, steps: list[tuple[str, str]]) -> list[dict]:
        return [
            {"content": content, "priority": "high", "status": status}
            for content, status in steps
        ]

    def _execute_offline_context(
        self,
        prompt_text: str,
        repo_id: str,
    ) -> tuple[str, str, list[dict]]:
        """Run deterministic offline Stead retrieval/checks for ``prompt_text``."""
        contrib_match = _CONTRIB_REF_RE.search(prompt_text)
        if contrib_match:
            contrib_ref = contrib_match.group(1)
            try:
                assembled = bundle.assemble_bundle(
                    self.root,
                    contrib_ref,
                    include_private=not self.public_only,
                )
            except bundle.BundleError as exc:
                return "bundle", f"Could not assemble context bundle for `{contrib_ref}`: {exc}", []

            items = assembled.get("items") or []
            provenance = [
                {
                    "id": str(it.get("id") or ""),
                    "type": str(it.get("type") or ""),
                    "title": str(it.get("title") or ""),
                    "path": str(it.get("path") or ""),
                }
                for it in items
            ]
            lines = [
                f"### Context bundle — `{assembled.get('contribution') or contrib_ref}`",
                f"- **Items:** {len(items)} · **Chars:** {assembled.get('chars', 0)} / {assembled.get('budget', bundle.DEFAULT_BUDGET)}",
                "",
                "**Provenance:**",
            ]
            for it in items:
                lines.append(
                    f"- [{str(it.get('tier') or 'tier').upper()}] `{it.get('id')}` — "
                    f"{it.get('title')} (`{it.get('path')}`)"
                )
            markdown = str(assembled.get("markdown") or "").strip()
            if markdown:
                excerpt = markdown[:1600] + ("\n...(truncated)" if len(markdown) > 1600 else "")
                lines.extend(["", excerpt])
            return "bundle", "\n".join(lines), provenance

        if _DOCTOR_RE.search(prompt_text):
            want_drift = (not self.public_only) and ("drift" in prompt_text.lower())
            report = doctor.run(self.root, drift=want_drift, repo=repo_id or None)
            errors = report.get("errors") or []
            warnings = report.get("warnings") or []
            checked = int(report.get("checked") or 0)
            lines = [
                f"### Stead doctor report ({'with drift' if want_drift else 'standard'})",
                f"- **Checked:** {checked} files · **Errors:** {len(errors)} · **Warnings:** {len(warnings)}",
            ]
            for err in errors[:5]:
                lines.append(f"- [ERROR] `{err.get('path')}`: {err.get('message')}")
            for warn in warnings[:5]:
                lines.append(f"- [WARN] `{warn.get('path')}`: {warn.get('message')}")
            if not errors and not warnings:
                lines.append("- Workspace context is clean.")
            return "doctor", "\n".join(lines), []

        if _STATUS_RE.search(prompt_text):
            text, provenance = _summarize_repo_status(
                self.root, repo_id, public_only=self.public_only,
            )
            return "status", text, provenance

        # Default: federated search + decisions/dead-ends grounding.
        query = bundle._extract_query_terms(prompt_text) if prompt_text else ""
        repos = [repo_id] if repo_id else None
        hits = graph.federated_search(
            self.root,
            query or prompt_text,
            repos=repos,
            limit=8,
            public_only=self.public_only,
        )
        decisions, dead_ends = _collect_decisions_and_dead_ends(
            self.root, repo_id, public_only=self.public_only,
        )

        provenance: list[dict] = []
        seen_ids: set[str] = set()
        for h in hits:
            oid = str(h.get("id") or h.get("path") or "")
            if oid and oid not in seen_ids:
                seen_ids.add(oid)
                provenance.append({
                    "id": oid,
                    "type": str(h.get("type") or ""),
                    "title": str(h.get("title") or oid),
                    "path": str(h.get("path") or ""),
                })
        for dec in decisions:
            if dec["id"] not in seen_ids:
                seen_ids.add(dec["id"])
                provenance.append(dec)

        scope_label = f" in `{repo_id}`" if repo_id else ""
        lines = [f"### Stead context search{scope_label}"]
        if hits:
            lines.append(f"Found {len(hits)} matching context object(s) for `{query or prompt_text}`:")
            lines.append("")
            for h in hits:
                snippet = str(h.get("snippet") or h.get("preview") or "").strip().replace("\n", " ")
                snip_part = f" — {snippet[:140]}" if snippet else ""
                lines.append(
                    f"- `{h.get('id')}` ({h.get('type')}) **{h.get('title')}** "
                    f"(`{h.get('path')}`){snip_part}"
                )
        else:
            lines.append(f"No direct search matches for `{query or prompt_text}`.")

        if decisions:
            lines.extend(["", "**Active decisions (ADRs):**"])
            for dec in decisions[:3]:
                lines.append(f"- `{dec['id']}` — {dec['title']} (`{dec['path']}`)")
        if dead_ends:
            lines.extend(["", "**Known dead ends / rejected approaches:**"])
            for de in dead_ends[:3]:
                lines.append(f"- `{de['id']}` — {de['title']}: {de['note']}")
        return "search", "\n".join(lines), provenance

    def _maybe_draft_with_model(
        self,
        prompt_text: str,
        context_markdown: str,
        provenance: list[dict],
        embedded: list[dict],
        *,
        use_model: bool,
    ) -> tuple[str | None, bool]:
        if not use_model:
            return None, False
        try:
            settings = models.resolve(self.root, "draft")
        except models.ModelError:
            return None, False

        prov_lines = "\n".join(
            f"- {p['id']} ({p['type']}): {p['title']} [{p['path']}]"
            for p in provenance
        ) or "(no context objects matched)"
        embedded_txt = "\n\n".join(
            f"[{e.get('uri') or e.get('name') or 'embedded'}]\n{e.get('text') or ''}"
            for e in embedded if e.get("text")
        )
        user_payload = (
            f"User request:\n{prompt_text}\n\n"
            f"Retrieved Stead context:\n{context_markdown}\n\n"
            f"Provenance list:\n{prov_lines}"
        )
        if embedded_txt:
            user_payload += f"\n\nEmbedded editor context:\n{embedded_txt}"

        system_prompt = (
            "You are Stead, a spec-gated engineering context assistant. "
            "Answer concisely using the retrieved Stead context and cite relevant "
            "object IDs and paths from the provenance list. Do not invent facts or files."
        )
        try:
            drafted = models.complete(
                user_payload,
                settings,
                transport=self.model_transport,
                system=system_prompt,
            )
            return drafted.strip(), True
        except models.ModelError:
            return None, False

    def handle_rpc(
        self,
        request: dict,
        *,
        notify: NotifyFn | None = None,
    ) -> dict | None:
        """Handle one JSON-RPC 2.0 ACP request dict; returns response dict or None for notifications."""
        method = request.get("method")
        req_id = request.get("id")
        params = request.get("params") if isinstance(request.get("params"), dict) else {}

        if req_id is None and isinstance(method, str) and method.startswith("notifications/"):
            return None

        def _ok(result: dict) -> dict:
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        def _err(code: int, message: str) -> dict:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

        if method == "initialize":
            return _ok({
                "protocolVersion": PROTOCOL_VERSION,
                "agentInfo": {"name": "stead", "version": __version__},
                "capabilities": {
                    "loadSession": True,
                    "promptCapabilities": {"embeddedContext": True},
                },
            })

        if method == "ping":
            return _ok({})

        if method == "session/new":
            cwd = str(params.get("cwd") or "").strip()
            explicit_repo = str(params.get("repo") or "").strip()
            repo_id = (
                _resolve_repo_ref(self.root, explicit_repo)
                if explicit_repo
                else resolve_repo_for_cwd(self.root, cwd)
            )
            sid = f"acp-{uuid.uuid4().hex[:12]}"
            self.sessions[sid] = {
                "sessionId": sid,
                "createdAt": _utc_now(),
                "cwd": cwd,
                "repo": repo_id,
                "cancelled": False,
                "history": [],
            }
            return _ok({
                "sessionId": sid,
                "repo": repo_id,
                "cwd": cwd,
            })

        if method == "session/load":
            sid = str(params.get("sessionId") or "").strip()
            if not sid:
                return _err(-32602, "sessionId is required")
            session = self.sessions.get(sid)
            if session is None:
                return _err(-32004, f"session not found: {sid}")
            return _ok({
                "sessionId": sid,
                "repo": session["repo"],
                "cwd": session["cwd"],
                "cancelled": bool(session["cancelled"]),
                "messages": list(session["history"]),
                "history": list(session["history"]),
            })

        if method == "session/cancel":
            sid = str(params.get("sessionId") or "").strip()
            if not sid:
                return None if req_id is None else _err(-32602, "sessionId is required")
            session = self.sessions.get(sid)
            if session is None:
                return None if req_id is None else _err(-32004, f"session not found: {sid}")
            session["cancelled"] = True
            self._emit_update(notify, sid, {
                "sessionUpdate": "status",
                "status": "cancelled",
            })
            if req_id is None:
                return None
            return _ok({"sessionId": sid, "cancelled": True})

        if method == "session/prompt":
            sid = str(params.get("sessionId") or "").strip()
            if not sid:
                return _err(-32602, "sessionId is required")
            session = self.sessions.get(sid)
            if session is None:
                return _err(-32004, f"session not found: {sid}")

            raw_prompt = params.get("prompt")
            prompt_text, embedded = _extract_prompt_parts(raw_prompt)
            if not prompt_text:
                return _err(-32602, "prompt must contain at least one non-empty text block")

            # Reset cancellation state at the start of a new turn unless explicitly
            # toggled by a concurrent/notification hook during this turn.
            session["cancelled"] = False
            want_model = bool(params.get("use_model", self.use_model))

            # Step 1: Emit initial plan update.
            self._emit_update(notify, sid, {
                "sessionUpdate": "plan",
                "entries": self._plan_entries([
                    ("Retrieve Stead context for prompt", "in_progress"),
                    ("Check specs, decisions, and dead ends", "pending"),
                    ("Compose grounded response", "pending"),
                ]),
            })
            if session["cancelled"]:
                return _ok({
                    "stopReason": "cancelled",
                    "sessionId": sid,
                    "summary": "Prompt cancelled before context retrieval.",
                    "provenance": [],
                    "usedModel": False,
                })

            # Step 2: Retrieve offline Stead context, specs, decisions, and dead ends.
            mode, offline_text, provenance = self._execute_offline_context(
                prompt_text, session["repo"],
            )
            self._emit_update(notify, sid, {
                "sessionUpdate": "plan",
                "entries": self._plan_entries([
                    ("Retrieve Stead context for prompt", "completed"),
                    ("Check specs, decisions, and dead ends", "completed"),
                    ("Compose grounded response", "in_progress"),
                ]),
            })
            if session["cancelled"]:
                return _ok({
                    "stopReason": "cancelled",
                    "sessionId": sid,
                    "summary": "Prompt cancelled after context retrieval.",
                    "provenance": provenance,
                    "usedModel": False,
                })

            # Step 3: Optionally draft grounded answer using configured Stead draft model.
            drafted, used_model = self._maybe_draft_with_model(
                prompt_text,
                offline_text,
                provenance,
                embedded,
                use_model=want_model,
            )
            final_text = drafted if drafted else offline_text

            for chunk in _chunk_text(final_text):
                if session["cancelled"]:
                    return _ok({
                        "stopReason": "cancelled",
                        "sessionId": sid,
                        "summary": "Prompt cancelled while streaming response.",
                        "provenance": provenance,
                        "usedModel": used_model,
                    })
                self._emit_update(notify, sid, {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": chunk},
                })

            self._emit_update(notify, sid, {
                "sessionUpdate": "plan",
                "entries": self._plan_entries([
                    ("Retrieve Stead context for prompt", "completed"),
                    ("Check specs, decisions, and dead ends", "completed"),
                    ("Compose grounded response", "completed"),
                ]),
            })

            ts = _utc_now()
            session["history"].append({
                "role": "user",
                "content": [{"type": "text", "text": prompt_text}],
                "timestamp": ts,
            })
            session["history"].append({
                "role": "assistant",
                "content": [{"type": "text", "text": final_text}],
                "mode": "model" if used_model else mode,
                "provenance": provenance,
                "timestamp": ts,
            })

            return _ok({
                "stopReason": "end_turn",
                "sessionId": sid,
                "summary": final_text,
                "mode": "model" if used_model else mode,
                "provenance": provenance,
                "usedModel": used_model,
            })

        return _err(-32601, f"method not found: {method}")


def _read_message(stream: BinaryIO) -> tuple[dict | None, str]:
    """Read one JSON-RPC message (supports both newline JSON and Content-Length framing)."""
    while True:
        line = stream.readline()
        if not line:
            return None, "jsonl"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            return json.loads(stripped.decode("utf-8")), "jsonl"
        headers: dict[str, str] = {}
        cur = line
        while cur and cur.strip():
            text = cur.decode("ascii", errors="replace")
            if ":" in text:
                k, v = text.split(":", 1)
                headers[k.strip().lower()] = v.strip()
            cur = stream.readline()
        length = int(headers.get("content-length", "0"))
        if length <= 0:
            return None, "framed"
        body = stream.read(length)
        if not body:
            return None, "framed"
        return json.loads(body.decode("utf-8")), "framed"


def _write_message(stream: BinaryIO, payload: dict, framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framing == "framed":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    root: Path,
    *,
    public_only: bool = False,
    use_model: bool = False,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    server: AcpServer | None = None,
    model_transport=None,
) -> int:
    """Run the Stead ACP JSON-RPC 2.0 server loop over stdio."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    acp = server if server is not None else AcpServer(
        root,
        public_only=public_only,
        use_model=use_model,
        model_transport=model_transport,
    )
    while True:
        try:
            msg, framing = _read_message(in_stream)
        except (ValueError, json.JSONDecodeError) as exc:
            _write_message(
                out_stream,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"parse error: {exc}"},
                },
                "jsonl",
            )
            continue
        if msg is None:
            break
        if not isinstance(msg, dict):
            _write_message(
                out_stream,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "invalid request"},
                },
                framing,
            )
            continue

        def _notify(note: dict, *, _framing: str = framing) -> None:
            _write_message(out_stream, note, _framing)

        reply = acp.handle_rpc(msg, notify=_notify)
        if reply is not None:
            _write_message(out_stream, reply, framing)
    return 0


_ACP_CONFIG_HINTS: dict[str, str] = {
    "zed": "Merge into ~/.config/zed/settings.json",
    "jetbrains": "Add under Settings -> Tools -> AI / ACP Servers",
    "neovim": "Add to your Neovim ACP plugin configuration",
    "generic": "Add to your ACP client server configuration",
}


def generate_client_config(
    root: Path,
    client: str = "zed",
    *,
    public_only: bool = False,
    use_model: bool = False,
    python_cmd: str | None = None,
) -> dict:
    """Generate an ACP editor/agent client configuration snippet for this Stead workspace."""
    from ctx import mcp_server

    client_key = (client or "zed").strip().lower()
    if client_key not in SUPPORTED_ACP_CLIENTS:
        raise ValueError(
            f"unsupported ACP client: {client!r}; choose from {', '.join(SUPPORTED_ACP_CLIENTS)}"
        )
    ws_root = str(Path(root).resolve())
    cmd, prefix_args = mcp_server.resolve_stead_command(python_cmd)
    args = [*prefix_args, "--root", ws_root, "acp"]
    if public_only:
        args.append("--public-only")
    if use_model:
        args.append("--use-model")

    if client_key == "zed":
        payload = {
            "agent_servers": {
                "stead": {
                    "command": cmd,
                    "args": args,
                }
            }
        }
    else:
        payload = {
            "acpServers": {
                "stead": {
                    "command": cmd,
                    "args": args,
                }
            }
        }
    snippet = json.dumps(payload, indent=2, ensure_ascii=False)
    return {
        "client": client_key,
        "format": "json",
        "command": cmd,
        "args": args,
        "public_only": bool(public_only),
        "use_model": bool(use_model),
        "config_hint": _ACP_CONFIG_HINTS.get(client_key, ""),
        "snippet": snippet,
    }


def run_acp_self_test(
    root: Path,
    *,
    public_only: bool = False,
) -> dict:
    """Run an in-memory ACP round-trip self-test: initialize -> session/new -> session/prompt -> session/load."""
    acp = AcpServer(root, public_only=public_only)

    # Phase 1: initialize + session/new over stdio.
    stage1_reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {}},
    ]
    in1 = io.BytesIO(("\n".join(json.dumps(r) for r in stage1_reqs) + "\n").encode("utf-8"))
    out1 = io.BytesIO()
    rc1 = serve_stdio(root, public_only=public_only, stdin=in1, stdout=out1, server=acp)
    msgs1 = [
        json.loads(line)
        for line in out1.getvalue().decode("utf-8").splitlines()
        if line.strip()
    ]
    by_id1 = {m.get("id"): m for m in msgs1 if isinstance(m, dict) and "id" in m}
    init_res = (by_id1.get(1) or {}).get("result") or {}
    new_res = (by_id1.get(2) or {}).get("result") or {}
    session_id = str(new_res.get("sessionId") or "")

    # Phase 2: session/prompt + session/load over stdio with the created sessionId.
    stage2_reqs = [
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/prompt",
            "params": {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": "Summarize workspace status"}],
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "session/load",
            "params": {"sessionId": session_id},
        },
    ]
    in2 = io.BytesIO(("\n".join(json.dumps(r) for r in stage2_reqs) + "\n").encode("utf-8"))
    out2 = io.BytesIO()
    rc2 = serve_stdio(root, public_only=public_only, stdin=in2, stdout=out2, server=acp)
    msgs2 = [
        json.loads(line)
        for line in out2.getvalue().decode("utf-8").splitlines()
        if line.strip()
    ]

    notifications = [
        m for m in msgs2
        if isinstance(m, dict) and m.get("method") == "session/update" and "id" not in m
    ]
    by_id2 = {m.get("id"): m for m in msgs2 if isinstance(m, dict) and "id" in m}
    prompt_res = (by_id2.get(3) or {}).get("result") or {}
    load_res = (by_id2.get(4) or {}).get("result") or {}

    update_kinds = [
        str(((n.get("params") or {}).get("update") or {}).get("sessionUpdate") or "")
        for n in notifications
    ]
    protocol_version = str(init_res.get("protocolVersion") or "")
    stop_reason = str(prompt_res.get("stopReason") or "")
    history = load_res.get("history") or []

    ok = (
        rc1 == 0
        and rc2 == 0
        and protocol_version == PROTOCOL_VERSION
        and bool(session_id)
        and stop_reason == "end_turn"
        and "plan" in update_kinds
        and "agent_message_chunk" in update_kinds
        and len(history) >= 2
    )
    return {
        "ok": ok,
        "protocol_version": protocol_version,
        "session_id": session_id,
        "stop_reason": stop_reason,
        "notification_count": len(notifications),
        "update_kinds": update_kinds,
        "history_count": len(history),
        "public_only": bool(public_only),
    }
