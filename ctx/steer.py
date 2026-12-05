"""Mid-build operator steering queue stored in gitignored ``private/steer/``.

Each contribution has an append-only JSON queue at
``private/steer/<safe_contribution_id>.json``. Running builds poll
``consume_pending_steers`` between steps so an operator can inject a trusted
human amendment without aborting the worktree.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path

from ctx import actors, db, objects

MAX_STEER_NOTE_CHARS = 2000
_STEER_LOCK = threading.Lock()


class SteerError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _resolve_contribution_id(root: Path, contribution_ref: str, *, required: bool = True) -> str:
    ref = str(contribution_ref or "").strip()
    if not ref:
        if required:
            raise SteerError("contribution is required")
        return ""
    found = objects.find(root, "contribution", ref)
    if found is None:
        if required:
            raise SteerError(f"contribution not found: {contribution_ref}")
        return ref
    return str(found[1].get("id") or ref)


def _steer_path(root: Path, cid: str) -> Path:
    steer_dir = (root / "private" / "steer").resolve()
    safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(cid or "").strip()).strip("._") or "spec"
    target = (steer_dir / f"{safe_id}.json").resolve()
    try:
        target.relative_to(steer_dir)
    except ValueError as exc:
        raise SteerError(f"invalid contribution id: {cid}") from exc
    return target


def _read_queue(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SteerError(f"could not read steer queue {path.name}: {exc}") from exc
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def _write_queue_atomic(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(items, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def queue_steer(root: Path, contribution_ref: str, note: str) -> dict:
    """Validate and queue a trusted operator steering note for a contribution."""
    cid = _resolve_contribution_id(root, contribution_ref, required=True)
    cleaned = (note or "").strip()
    if not cleaned:
        raise SteerError("steer note cannot be empty")
    if len(cleaned) > MAX_STEER_NOTE_CHARS:
        raise SteerError(f"steer note exceeds {MAX_STEER_NOTE_CHARS} characters")
    note_sha = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    steer_id = f"steer-{uuid.uuid4().hex[:12]}"
    actor = actors.current(root)
    created = db.utcnow()
    entry = {
        "id": steer_id,
        "note": cleaned,
        "note_sha": note_sha,
        "actor": actor,
        "created": created,
        "consumed": False,
    }
    path = _steer_path(root, cid)
    with _STEER_LOCK:
        items = _read_queue(path)
        items.append(entry)
        _write_queue_atomic(path, items)
        pending_count = sum(1 for item in items if not item.get("consumed"))
    return {
        "ok": True,
        "contribution": cid,
        "steer_id": steer_id,
        "note_sha": note_sha,
        "pending_count": pending_count,
    }


def list_steers(root: Path, contribution_ref: str, *, pending_only: bool = False) -> list[dict]:
    """List queued steering notes for a contribution."""
    cid = _resolve_contribution_id(root, contribution_ref, required=False)
    if not cid:
        return []
    path = _steer_path(root, cid)
    with _STEER_LOCK:
        items = _read_queue(path)
    if pending_only:
        return [item for item in items if not item.get("consumed")]
    return items


def consume_pending_steers(root: Path, contribution_ref: str, *, step: int | None = None) -> list[dict]:
    """Atomically mark all unconsumed steer notes consumed and return them."""
    cid = _resolve_contribution_id(root, contribution_ref, required=False)
    if not cid:
        return []
    path = _steer_path(root, cid)
    with _STEER_LOCK:
        if not path.is_file():
            return []
        items = _read_queue(path)
        pending: list[dict] = []
        changed = False
        now = db.utcnow()
        for item in items:
            if not item.get("consumed"):
                item["consumed"] = True
                item["consumed_at"] = now
                if step is not None:
                    item["consumed_step"] = int(step)
                pending.append(dict(item))
                changed = True
        if changed:
            _write_queue_atomic(path, items)
        return pending


def steer_summary(root: Path, contribution_ref: str) -> dict | None:
    """Return a compact queued/applied steering receipt summary, or None if empty."""
    cid = _resolve_contribution_id(root, contribution_ref, required=False)
    if not cid:
        return None
    path = _steer_path(root, cid)
    if not path.is_file():
        return None
    with _STEER_LOCK:
        items = _read_queue(path)
    if not items:
        return None
    pending = [i for i in items if not i.get("consumed")]
    consumed = [i for i in items if i.get("consumed")]
    latest = pending[-1] if pending else items[-1]
    return {
        "contribution": cid,
        "total": len(items),
        "pending_count": len(pending),
        "consumed_count": len(consumed),
        "latest": {
            "id": str(latest.get("id") or ""),
            "note": str(latest.get("note") or ""),
            "consumed": bool(latest.get("consumed")),
            "created": str(latest.get("created") or ""),
            "consumed_at": str(latest.get("consumed_at") or ""),
            "consumed_step": latest.get("consumed_step"),
        },
    }
