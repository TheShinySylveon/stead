"""Append-only mutation audit log for shared-server deployments.

Writes one JSON record per authenticated POST (never storing passwords, tokens,
or raw request bodies) to gitignored ``private/audit.jsonl`` under a file lock.
"""

from __future__ import annotations

import json
from datetime import datetime, UTC
from pathlib import Path

from ctx.util import locked_append_jsonl

AUDIT_REL = Path("private") / "audit.jsonl"


def audit_path(root: Path) -> Path:
    return root / AUDIT_REL


def _extract_target(payload: dict | None) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("id", "name", "contribution", "repo", "project", "profile", "title"):
        val = payload.get(key)
        if val not in (None, ""):
            return str(val)[:160]
    return ""


def record_audit(
    root: Path,
    *,
    account: str = "",
    actor: str = "",
    role: str = "",
    client_ip: str = "",
    method: str = "POST",
    path: str = "",
    status: int = 200,
    target: str = "",
    payload: dict | None = None,
) -> dict:
    """Append one sanitized mutation record to ``private/audit.jsonl``."""
    entry = {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "account": (account or "").strip(),
        "actor": (actor or "").strip(),
        "role": (role or "").strip(),
        "client_ip": (client_ip or "").strip(),
        "method": (method or "POST").upper(),
        "path": (path or "").strip(),
        "status": int(status),
        "target": (target or _extract_target(payload))[:160],
    }
    locked_append_jsonl(audit_path(root), entry, mode=0o600)
    return entry


def read_audit(
    root: Path,
    *,
    limit: int = 100,
    account: str = "",
    path_prefix: str = "",
) -> list[dict]:
    """Return up to ``limit`` audit records, newest first."""
    p = audit_path(root)
    if not p.is_file():
        return []
    acct_filter = (account or "").strip().lower()
    pref = (path_prefix or "").strip()
    lim = max(1, min(int(limit or 100), 1000))
    rows: list[dict] = []
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        if acct_filter and str(item.get("account") or "").lower() != acct_filter:
            continue
        if pref and not str(item.get("path") or "").startswith(pref):
            continue
        rows.append(item)
        if len(rows) >= lim:
            break
    return rows
