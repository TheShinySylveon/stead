"""Persistent shared-server sessions backed by SQLite (``state.db``).

Only the SHA-256 hex digest of a session cookie is persisted on disk, so a
database snapshot never leaks live session tokens. Each session carries its own
CSRF token and slides its expiry forward on authenticated activity.
"""

from __future__ import annotations

import hashlib
import sqlite3
import secrets
import time
from datetime import datetime, UTC
from pathlib import Path

from ctx import db

SESSION_TTL = 24 * 60 * 60
MAX_SESSIONS = 2048
SLIDING_TOUCH_INTERVAL = 60.0


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions ("
        "token_hash TEXT PRIMARY KEY, account_name TEXT NOT NULL, "
        "actor TEXT NOT NULL, csrf_token TEXT NOT NULL, "
        "created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires)")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def create_session(
    root: Path,
    account_name: str,
    actor: str,
    *,
    ttl: float = SESSION_TTL,
    now: float | None = None,
) -> dict:
    """Create and persist a new session. Returns raw cookie token and CSRF token."""
    ts = time.time() if now is None else float(now)
    expires = ts + float(ttl)
    raw_token = secrets.token_urlsafe(24)
    csrf_token = secrets.token_urlsafe(24)
    digest = _token_hash(raw_token)
    acct = (account_name or "").strip().lower()
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        conn.execute("DELETE FROM sessions WHERE expires <= ?", (ts,))
        count_row = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()
        existing = int(count_row["c"]) if count_row else 0
        if existing >= MAX_SESSIONS:
            excess = existing - MAX_SESSIONS + 1
            conn.execute(
                "DELETE FROM sessions WHERE token_hash IN ("
                "SELECT token_hash FROM sessions ORDER BY last_seen ASC LIMIT ?)",
                (excess,),
            )
        conn.execute(
            "INSERT INTO sessions (token_hash, account_name, actor, csrf_token, "
            "created, last_seen, expires) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (digest, acct, actor, csrf_token, ts, ts, expires),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "token": raw_token,
        "id": digest[:12],
        "account_name": acct,
        "actor": actor,
        "csrf_token": csrf_token,
        "created": ts,
        "last_seen": ts,
        "expires": expires,
    }


def validate_session(
    root: Path,
    raw_token: str,
    *,
    ttl: float = SESSION_TTL,
    touch: bool = True,
    now: float | None = None,
) -> dict | None:
    """Look up a session by cookie token, check expiry and account status, and slide expiry."""
    if not raw_token:
        return None
    ts = time.time() if now is None else float(now)
    digest = _token_hash(raw_token)
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT token_hash, account_name, actor, csrf_token, created, last_seen, expires "
            "FROM sessions WHERE token_hash = ?",
            (digest,),
        ).fetchone()
        if row is None:
            return None
        if float(row["expires"]) <= ts:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            conn.commit()
            return None
        acct = str(row["account_name"] or "")
        if acct:
            from ctx.accounts import AccountError, is_disabled
            try:
                if is_disabled(root, acct):
                    conn.execute("DELETE FROM sessions WHERE account_name = ?", (acct,))
                    conn.commit()
                    return None
            except AccountError:
                pass  # accounts file unreadable; fall back to stored session check
        new_last = float(row["last_seen"])
        new_exp = float(row["expires"])
        if touch and (ts - new_last >= SLIDING_TOUCH_INTERVAL or new_exp < ts + float(ttl) * 0.5):
            new_last = ts
            new_exp = ts + float(ttl)
            conn.execute(
                "UPDATE sessions SET last_seen = ?, expires = ? WHERE token_hash = ?",
                (new_last, new_exp, digest),
            )
            conn.commit()
        return {
            "id": str(row["token_hash"])[:12],
            "account_name": acct,
            "actor": str(row["actor"] or ""),
            "csrf_token": str(row["csrf_token"] or ""),
            "created": float(row["created"]),
            "last_seen": new_last,
            "expires": new_exp,
        }
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def revoke_session(root: Path, raw_token: str) -> bool:
    """Delete one session identified by its raw cookie token."""
    if not raw_token:
        return False
    digest = _token_hash(raw_token)
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        cur = conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def revoke_session_id(root: Path, session_id: str) -> int:
    """Delete session(s) matching a hex ``token_hash`` prefix (minimum 8 chars)."""
    prefix = (session_id or "").strip().lower()
    if len(prefix) < 8 or not all(c in "0123456789abcdef" for c in prefix):
        return 0
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        cur = conn.execute(
            "DELETE FROM sessions WHERE token_hash LIKE ?",
            (f"{prefix}%",),
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def revoke_account_sessions(
    root: Path,
    account_name: str,
    *,
    keep_token: str = "",
) -> int:
    """Revoke all sessions belonging to ``account_name`` (optionally keeping one token)."""
    acct = (account_name or "").strip().lower()
    if not acct:
        return 0
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        if keep_token:
            keep_hash = _token_hash(keep_token)
            cur = conn.execute(
                "DELETE FROM sessions WHERE account_name = ? AND token_hash != ?",
                (acct, keep_hash),
            )
        else:
            cur = conn.execute(
                "DELETE FROM sessions WHERE account_name = ?",
                (acct,),
            )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def revoke_all_sessions(root: Path) -> int:
    """Admin emergency revoke: clear every persisted session."""
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        cur = conn.execute("DELETE FROM sessions")
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def list_sessions(
    root: Path,
    *,
    account_name: str = "",
    now: float | None = None,
) -> list[dict]:
    """List active sessions (sanitized: never returns raw tokens or CSRF tokens)."""
    ts = time.time() if now is None else float(now)
    acct = (account_name or "").strip().lower()
    conn = db.connect(root)
    try:
        _ensure_table(conn)
        conn.execute("DELETE FROM sessions WHERE expires <= ?", (ts,))
        conn.commit()
        if acct:
            rows = conn.execute(
                "SELECT token_hash, account_name, actor, created, last_seen, expires "
                "FROM sessions WHERE account_name = ? ORDER BY last_seen DESC",
                (acct,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT token_hash, account_name, actor, created, last_seen, expires "
                "FROM sessions ORDER BY last_seen DESC",
            ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": str(r["token_hash"])[:12],
            "account_name": str(r["account_name"] or ""),
            "actor": str(r["actor"] or ""),
            "created": _iso(float(r["created"])),
            "last_seen": _iso(float(r["last_seen"])),
            "expires": _iso(float(r["expires"])),
        }
        for r in rows
    ]
