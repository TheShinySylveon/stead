"""Shared repo and context tool executors for agent build and review-address loops.

Extracted from ``ctx/agent.py`` and ``ctx/agent_address.py`` so path containment,
secret refusal, protected-path enforcement, edit/patch retry guards, and JIT
context tools execute through one single implementation.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from collections.abc import Callable

from ctx import objects, safety


def _agent():
    return importlib.import_module("ctx.agent")


def tool_list(code: Path, action: dict) -> tuple[str, str | None]:
    """Execute a ``list`` action inside ``code``; return ``(transcript_line, rel_or_None)``."""
    ag = _agent()
    rel = ag._safe_rel(action.get("path") or ".")
    target = code / rel
    if not target.is_dir() or (rel != "." and ag._ignored(target, code)):
        return f"list: not a directory: {rel}", None
    try:
        ag._resolved_rel(target, code)
    except ag.BuildError:
        return f"list: not a directory: {rel}", None
    names = []
    for p in sorted(target.iterdir()):
        if p.name in ag.IGNORE_DIRS or p.name == ag.LOCK_NAME:
            continue
        try:
            p_rel = ag._resolved_rel(p, code)
        except ag.BuildError:
            continue
        if safety.secret_by(p.relative_to(code).as_posix()) or safety.secret_by(p_rel):
            continue
        names.append(p.name + ("/" if p.is_dir() else ""))
    return f"list {rel}:\n" + "\n".join(names[:200]), rel


def tool_read(code: Path, action: dict, *, fresh_reads: set[str],
              edit_fails: dict[str, int]) -> tuple[str, str | None]:
    """Execute a ``read`` action inside ``code``; return ``(transcript_line, rel_or_None)``."""
    ag = _agent()
    rel = ag._safe_rel(action.get("path") or "")
    target = code / rel
    if not target.is_file() or ag._ignored(target, code):
        return f"read: no readable file at {rel}", None
    if safety.secret_by(rel) or safety.secret_by(ag._resolved_rel(target, code)):
        return f"read: {rel} looks like a secret; refused", None
    text = target.read_text(encoding="utf-8", errors="replace")
    fresh_reads.add(rel)
    edit_fails[rel] = 0
    return ag._read_view(rel, text, action.get("start"), action.get("end")), rel


def tool_search(code: Path, action: dict) -> tuple[str, str | None]:
    """Execute a ``search`` action inside ``code``; return ``(transcript_line, query_or_None)``."""
    ag = _agent()
    query = str(action.get("query") or "").strip()
    if len(query) < 2:
        return "search: query must be at least two characters", None
    hits = ag._search(code, query)
    return f"search {query!r}:\n" + ("\n".join(hits) or "no matches"), query


def tool_write_edit_patch(
    code: Path,
    kind: str,
    action: dict,
    repo_meta: dict,
    *,
    fresh_reads: set[str],
    edit_fails: dict[str, int],
    allow_test_add_fn: Callable[[str, str, Path, str], bool] | None = None,
    max_total_edits: int | None = None,
    edits_so_far: int = 0,
) -> tuple[str, str | None, str | None, int]:
    """Execute ``write``, ``edit``, or ``patch`` with full containment and safety gates.

    Returns ``(transcript_line, rel_or_None, written_text_or_None, payload_bytes)``.
    Raises ``BuildError`` on gate or budget violations.
    """
    ag = _agent()
    BuildError = ag.BuildError
    rel = ag._safe_rel(action.get("path") or "")
    target = code / rel
    resolved_rel = ag._resolved_rel(target, code)
    protected = safety.protected_by(rel, repo_meta)
    if protected is None and resolved_rel != rel:
        protected = safety.protected_by(resolved_rel, repo_meta)
    allowed_test = bool(
        protected and allow_test_add_fn is not None
        and allow_test_add_fn(rel, resolved_rel, target, protected)
    )
    if protected and not allowed_test:
        raise BuildError(
            f"refusing to write protected path {rel} ({protected}). "
            "The repo can allow it with allow_test_edits, "
            "allow_ci_edits, or protected_paths.",
            reason="gate",
        )
    if safety.secret_by(rel) or safety.secret_by(resolved_rel):
        raise BuildError(f"refusing to write {rel}: it looks like a secret file", reason="gate")
    text = action.get("content") if kind == "write" else ""
    if not isinstance(text, str):
        return "write: content must be a string", None, None, 0
    note = ""
    payload_bytes = 0
    if kind in ("edit", "patch"):
        if ag._ignored(target, code) or not target.is_file():
            return f"{kind}: no file at {rel}. Use write to create a new file.", None, None, 0
        edit_fail_at = ag._edit_fail_threshold()
        if edit_fails.get(rel, 0) >= edit_fail_at and rel not in fresh_reads:
            return (
                f"Your last {edit_fail_at} edits on {rel} failed because "
                f"the target text did not match. Read {rel} again and copy "
                "the current text exactly before the next edit or patch. Do not "
                "edit it again until you have re-read it."
            ), None, None, 0
        raw_payload = action.get("new") if kind == "edit" else action.get("diff")
        payload_bytes = len(str(raw_payload or "").encode("utf-8"))
        if payload_bytes > ag.MAX_FILE_BYTES:
            return f"{kind}: change payload for {rel} is over {ag.MAX_FILE_BYTES} bytes", None, None, 0
        current = target.read_text(encoding="utf-8", errors="replace")
        try:
            if kind == "edit":
                text, note = ag._apply_edit(current, action.get("old"), action.get("new"))
            else:
                text, note = ag._apply_unified_diff(current, action.get("diff"))
        except ValueError as exc:
            edit_fails[rel] = edit_fails.get(rel, 0) + 1
            fresh_reads.discard(rel)
            return f"{kind} {rel}: {exc}", None, None, 0
        edit_fails[rel] = 0
        fresh_reads.discard(rel)
    data = text.encode("utf-8")
    if kind == "write":
        payload_bytes = len(data)
        if payload_bytes > ag.MAX_FILE_BYTES:
            return f"write: {rel} would be over {ag.MAX_FILE_BYTES} bytes", None, None, 0
    if max_total_edits is not None and (edits_so_far + payload_bytes) > max_total_edits:
        raise BuildError("the model tried to write too much in one build", reason="budget")
    if ag._ignored(target, code):
        raise BuildError(f"refusing to write an ignored path: {rel}", reason="gate")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    msg = (
        f"{'patched' if kind == 'patch' else 'edited'} {rel}: {note}"
        if kind in ("edit", "patch")
        else f"wrote {rel} ({len(data)} bytes)"
    )
    return msg, rel, text, payload_bytes


def tool_context_search(root: Path, action: dict, repo_meta: dict,
                        spec: dict) -> tuple[str, dict | None]:
    """Execute a ``context_search`` JIT retrieval tool call."""
    query = str(action.get("query") or "").strip()
    if len(query) < 2:
        return "context_search: query must be at least two characters", None
    from ctx import search as ctx_search, semantic as ctx_semantic
    repo_id_ctx = str(repo_meta.get("id") or spec.get("repo") or "").strip() or None
    allow_priv = str(repo_meta.get("kind") or "oss").lower() == "own"
    if ctx_semantic.load_embeddings_config(root).get("enabled"):
        hits = ctx_semantic.hybrid_search(
            root, query, repo=repo_id_ctx, limit=5, include_private=allow_priv,
        )
    else:
        hits = ctx_search.fts_search(root, query, repo=repo_id_ctx, limit=5)
    lines_out: list[str] = []
    hit_ids: list[str] = []
    for h in hits:
        vis = str(h.get("visibility") or "private").lower()
        if vis != "public" and not allow_priv:
            continue
        hit_ids.append(str(h.get("id") or ""))
        sec = str(h.get("matched_section") or "").strip()
        sec_suffix = f" [§ {sec}]" if sec else ""
        lines_out.append(f"- [{h['type']}] {h['id']} ({h['path']}): {h['title']}{sec_suffix}")
    record = {"action": "context_search", "query": query, "hits": len(lines_out), "ids": hit_ids}
    return f"context_search {query!r}:\n" + ("\n".join(lines_out) or "no matches"), record


def tool_context_read(root: Path, action: dict,
                      repo_meta: dict) -> tuple[str, dict | None]:
    """Execute a ``context_read`` JIT object-read tool call with visibility enforcement."""
    ag = _agent()
    ref_id = str(action.get("id") or "").strip()
    ref_path = str(action.get("path") or "").strip().replace("\\", "/").lstrip("/")
    if not ref_id and not ref_path:
        return "context_read: id or path is required", None
    allow_priv = str(repo_meta.get("kind") or "oss").lower() == "own"
    found_ctx = None
    found_type = ""
    if ref_path:
        ctx_root = (root / "context").resolve()
        cand = (root / ref_path).resolve() if ref_path.startswith("context/") else (ctx_root / ref_path).resolve()
        if cand.is_relative_to(ctx_root) and cand.is_file() and cand.suffix.lower() == ".md":
            try:
                from ctx import frontmatter as ctx_frontmatter
                cmeta, cbody = ctx_frontmatter.parse(cand.read_text(encoding="utf-8"))
                found_ctx = (cand, cmeta, cbody)
                found_type = str(cmeta.get("type") or cand.parent.name.rstrip("s"))
            except (OSError, ValueError):
                found_ctx = None
    if found_ctx is None and ref_id:
        for otype in objects.TYPE_DIRS:
            hit_obj = objects.find(root, otype, ref_id)
            if hit_obj is not None:
                found_ctx = hit_obj
                found_type = otype
                break
    if found_ctx is None:
        return f"context_read: object not found ({ref_id or ref_path})", None
    cpath, cmeta, cbody = found_ctx
    default_vis = "public" if found_type in ("repo", "contribution") else "private"
    vis = str(cmeta.get("visibility") or default_vis).lower()
    if vis != "public" and not allow_priv:
        return "context_read: object is private and unavailable for an OSS repo", None
    obj_id = str(cmeta.get("id") or cpath.stem)
    rel_ctx = cpath.relative_to(root).as_posix()
    content_view = ag._read_view(rel_ctx, cbody, action.get("start"), action.get("end"))
    if len(content_view) > 4000:
        content_view = content_view[:4000] + "\n[... truncated]"
    record = {"action": "context_read", "id": obj_id, "type": found_type, "path": rel_ctx}
    return (
        f"context_read [{found_type}] {obj_id} ({rel_ctx}) — {cmeta.get('title') or obj_id}:\n"
        + content_view
    ), record


def tool_context_timeline(root: Path, action: dict, repo_meta: dict,
                          spec: dict) -> tuple[str, dict]:
    """Execute a ``context_timeline`` JIT timeline retrieval call."""
    since = str(action.get("since") or "").strip()
    from ctx import stead_publish
    repo_id_ctx = str(repo_meta.get("id") or spec.get("repo") or "").strip()
    allow_priv = str(repo_meta.get("kind") or "oss").lower() == "own"
    rows = stead_publish.timeline(
        root, since=since, repo=repo_id_ctx, limit=10,
        include_private=allow_priv,
    )
    lines_out: list[str] = []
    row_ids: list[str] = []
    for r in rows:
        rtype = str(r.get("type") or "")
        rid = str(r.get("id") or "")
        row_ids.append(rid)
        lines_out.append(f"- {r.get('when', '')} [{rtype}] {rid}: {r.get('title', '')}")
    record = {"action": "context_timeline", "since": since, "hits": len(lines_out), "ids": row_ids}
    return f"context_timeline since={since!r}:\n" + ("\n".join(lines_out) or "no entries"), record
