"""Local pre-PR inline review notes stored under gitignored ``private/local_reviews/``.

Allows reviewers (human or CLI) to attach line-level notes to a local build
branch diff before any pull request is opened, then feed unresolved notes into
``stead address --local``.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from ctx import actors, objects

LOCAL_REVIEWS_REL = ("private", "local_reviews")
MAX_NOTE_BODY = 4000
_LOCK = threading.Lock()


class LocalReviewError(ValueError):
    """Raised when a local review note operation violates validation or containment."""


def _reviews_dir(root: Path) -> Path:
    return (root / LOCAL_REVIEWS_REL[0] / LOCAL_REVIEWS_REL[1]).resolve()


def _resolve_store(root: Path, contribution_ref: str) -> tuple[str, dict, Path]:
    ref = str(contribution_ref or "").strip()
    if not ref:
        raise LocalReviewError("contribution id is required")
    found = objects.find(root, "contribution", ref)
    if found is None:
        raise LocalReviewError(f"contribution not found: {ref}")
    path, spec, _body = found
    cid = str(spec.get("id") or path.stem).strip()
    if not cid or "/" in cid or "\\" in cid or ".." in cid:
        raise LocalReviewError(f"invalid contribution id: {cid!r}")
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", cid).strip("._")
    if not safe_id:
        raise LocalReviewError(f"invalid contribution id: {cid!r}")
    base = _reviews_dir(root)
    target = (base / f"{safe_id}.json").resolve()
    if not target.is_relative_to(base):
        raise LocalReviewError("review notes path escapes private/local_reviews")
    return cid, spec, target


def _validate_rel_path(raw_path: str) -> str:
    rel = str(raw_path or "").strip().replace("\\", "/")
    if not rel or "\x00" in rel:
        raise LocalReviewError("path is required")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise LocalReviewError(f"path must be repository-relative: {raw_path!r}")
    raw_parts = rel.split("/")
    if any(part == ".." for part in raw_parts):
        raise LocalReviewError(f"path may not contain '..': {raw_path!r}")
    parts = [part for part in raw_parts if part not in {"", "."}]
    if not parts:
        raise LocalReviewError("path is required")
    if any(part.endswith((".", " ")) for part in parts):
        raise LocalReviewError(f"invalid path segment in {raw_path!r}")
    if parts[0].casefold() == ".git":
        raise LocalReviewError("path may not target .git")
    return "/".join(parts)


def _validate_line(line: object) -> int:
    if isinstance(line, bool):
        raise LocalReviewError("line must be an integer >= 1")
    try:
        value = int(line)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise LocalReviewError("line must be an integer >= 1") from exc
    if value < 1:
        raise LocalReviewError("line must be >= 1")
    return value


def _validate_body(body: object) -> str:
    text = str(body or "").strip()
    if not text:
        raise LocalReviewError("review note body is required")
    if len(text) > MAX_NOTE_BODY:
        raise LocalReviewError(f"review note body must be <= {MAX_NOTE_BODY} characters")
    return text


def _read_notes(store_path: Path) -> list[dict]:
    if not store_path.is_file():
        return []
    try:
        raw = json.loads(store_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def _write_notes(store_path: Path, notes: list[dict]) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    objects.atomic_write_text(
        store_path,
        json.dumps(notes, indent=2, ensure_ascii=False) + "\n",
    )


def list_notes(
    root: Path,
    contribution_ref: str,
    *,
    unresolved_only: bool = False,
) -> list[dict]:
    """Return local review notes for ``contribution_ref``."""
    _cid, _spec, store_path = _resolve_store(root, contribution_ref)
    with _LOCK:
        notes = _read_notes(store_path)
    if unresolved_only:
        notes = [n for n in notes if not bool(n.get("resolved"))]
    return [dict(n) for n in notes]


def add_note(
    root: Path,
    contribution_ref: str,
    *,
    path: str,
    line: int,
    body: str,
) -> dict:
    """Validate and append one inline local review note."""
    _cid, _spec, store_path = _resolve_store(root, contribution_ref)
    rel_path = _validate_rel_path(path)
    line_num = _validate_line(line)
    note_body = _validate_body(body)
    note = {
        "id": uuid.uuid4().hex[:8],
        "path": rel_path,
        "line": line_num,
        "body": note_body,
        "resolved": False,
        "resolved_commit": "",
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "actor": actors.current(root),
    }
    with _LOCK:
        notes = _read_notes(store_path)
        notes.append(note)
        _write_notes(store_path, notes)
    return dict(note)


def resolve_notes(
    root: Path,
    contribution_ref: str,
    note_ids: list[str],
    commit: str,
) -> int:
    """Mark matching local review notes as resolved with ``commit`` SHA."""
    _cid, _spec, store_path = _resolve_store(root, contribution_ref)
    wanted = {str(nid).strip() for nid in (note_ids or []) if str(nid).strip()}
    if not wanted:
        return 0
    commit_sha = str(commit or "").strip()
    resolved_count = 0
    with _LOCK:
        notes = _read_notes(store_path)
        for note in notes:
            if str(note.get("id") or "") in wanted and not bool(note.get("resolved")):
                note["resolved"] = True
                note["resolved_commit"] = commit_sha
                resolved_count += 1
        if resolved_count > 0:
            _write_notes(store_path, notes)
    return resolved_count


def clear_notes(
    root: Path,
    contribution_ref: str,
    *,
    note_id: str | None = None,
) -> int:
    """Remove one local review note (when ``note_id`` given) or all notes."""
    _cid, _spec, store_path = _resolve_store(root, contribution_ref)
    target_id = str(note_id).strip() if note_id is not None else ""
    with _LOCK:
        notes = _read_notes(store_path)
        if target_id:
            kept = [n for n in notes if str(n.get("id") or "") != target_id]
            removed = len(notes) - len(kept)
            if removed > 0:
                if kept:
                    _write_notes(store_path, kept)
                else:
                    store_path.unlink(missing_ok=True)
            return removed
        removed = len(notes)
        store_path.unlink(missing_ok=True)
        return removed
