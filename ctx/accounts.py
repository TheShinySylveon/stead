"""Per-person sign-in for a shared server. Not a login on this computer.

Passwords are scrypt hashes in gitignored private/accounts.json. They are
never written into context markdown, and they are never returned by a list.
A session is a random cookie, not the password.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from pathlib import Path

from ctx import objects

_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
ROLES = ("viewer", "editor", "admin")
DEFAULT_ROLE = "admin"


def _role(role: str | None) -> str:
    value = (role or DEFAULT_ROLE).strip().lower()
    if value not in ROLES:
        raise AccountError(f"role must be one of: {', '.join(ROLES)}")
    return value


class AccountError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def accounts_path(root: Path) -> Path:
    return root / "private" / "accounts.json"


def load(root: Path) -> list[dict]:
    path = accounts_path(root)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AccountError(f"could not read accounts: {exc}") from exc
    accounts = data.get("accounts") if isinstance(data, dict) else None
    if not isinstance(accounts, list):
        raise AccountError("accounts file is not valid")
    return accounts


def count(root: Path) -> int:
    return len(load(root))


def _acct_lock(root: Path):
    from ctx.util import file_lock
    return file_lock(accounts_path(root).parent / ".accounts.lock")


def public_list(root: Path) -> list[dict]:
    """Names, actors, and roles only. Never salts or hashes."""
    out: list[dict] = []
    for item in load(root):
        entry: dict = {
            "name": item.get("name") or "",
            "actor": item.get("actor") or "",
            "role": (item.get("role") or DEFAULT_ROLE).strip().lower(),
        }
        if item.get("disabled"):
            entry["disabled"] = True
        repos = item.get("allowed_repos")
        if isinstance(repos, list) and repos:
            entry["allowed_repos"] = [str(r) for r in repos if str(r).strip()]
        out.append(entry)
    return out


def _normalize_repos(repos: list[str] | str | None) -> list[str]:
    if repos is None:
        return []
    raw_items = repos.split(",") if isinstance(repos, str) else list(repos)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        val = str(item or "").strip()
        if not val:
            continue
        if not val.startswith("repo-"):
            val = f"repo-{val}"
        if val not in seen:
            seen.add(val)
            out.append(val)
    return out


def allowed_repos_for(root: Path, name: str) -> set[str] | None:
    """Return restricted repo IDs for ``name``, or ``None`` if unrestricted."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return None
    for item in load(root):
        if item.get("name") == wanted:
            repos = item.get("allowed_repos")
            if isinstance(repos, list) and repos:
                cleaned = {str(r).strip() for r in repos if str(r).strip()}
                return cleaned or None
            return None
    return None


def set_allowed_repos(root: Path, name: str, repos: list[str] | str | None) -> dict:
    """Set (or with empty list, clear) per-repo ACL scoping for an account."""
    name = _name(name)
    cleaned = _normalize_repos(repos)
    with _acct_lock(root):
        accounts = load(root)
        found = next((item for item in accounts if item.get("name") == name), None)
        if found is None:
            raise AccountError(f"account not found: {name}")
        if cleaned:
            found["allowed_repos"] = cleaned
        else:
            found.pop("allowed_repos", None)
        _save(root, accounts)
    return {"name": name, "allowed_repos": cleaned}


def _active_admin_count(accounts: list[dict]) -> int:
    return sum(
        1 for item in accounts
        if not item.get("disabled")
        and (item.get("role") or DEFAULT_ROLE).strip().lower() == "admin"
    )


def find_active(root: Path, name: str) -> dict | None:
    """Return ``{name, actor, role}`` for an active (non-disabled) account, or None."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return None
    for item in load(root):
        if item.get("name") != wanted:
            continue
        if item.get("disabled"):
            return None
        return {
            "name": wanted,
            "actor": item.get("actor") or "",
            "role": (item.get("role") or DEFAULT_ROLE).strip().lower(),
        }
    return None


def is_disabled(root: Path, name: str) -> bool:
    """Return True if ``name`` is disabled or no longer exists."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return True
    for item in load(root):
        if item.get("name") == wanted:
            return bool(item.get("disabled"))
    return True


def add(root: Path, name: str, actor_id: str, password: str | None = None,
        role: str = DEFAULT_ROLE) -> str:
    """Create an account. Returns the password once. Stores only the hash."""
    name = _name(name)
    chosen_role = _role(role)
    actor_id = (actor_id or "").strip()
    if objects.find(root, "actor", actor_id) is None:
        raise AccountError(f"actor not found: {actor_id}")
    shown = password if password else secrets.token_urlsafe(18)
    if len(shown) < 12:
        raise AccountError("password must be at least 12 characters")
    salt, digest = _hash(shown)
    with _acct_lock(root):
        accounts = load(root)
        if any(item.get("name") == name for item in accounts):
            raise AccountError(f"account already exists: {name}")
        accounts.append({
            "name": name, "actor": actor_id, "role": chosen_role,
            "salt": salt, "hash": digest,
        })
        _save(root, accounts)
    return shown


def set_role(root: Path, name: str, role: str) -> dict:
    """Change an existing account's role (viewer, editor, admin)."""
    name = _name(name)
    chosen_role = _role(role)
    with _acct_lock(root):
        accounts = load(root)
        found = next((item for item in accounts if item.get("name") == name), None)
        if found is None:
            raise AccountError(f"account not found: {name}")
        current_role = (found.get("role") or DEFAULT_ROLE).strip().lower()
        if current_role == "admin" and chosen_role != "admin" and not found.get("disabled"):
            if _active_admin_count(accounts) <= 1:
                raise AccountError("cannot demote the last active admin account")
        found["role"] = chosen_role
        _save(root, accounts)
    return {"name": name, "actor": found.get("actor") or "", "role": chosen_role}


def set_disabled(root: Path, name: str, disabled: bool) -> dict:
    """Disable or re-enable an existing shared-server account."""
    name = _name(name)
    with _acct_lock(root):
        accounts = load(root)
        found = next((item for item in accounts if item.get("name") == name), None)
        if found is None:
            raise AccountError(f"account not found: {name}")
        if disabled and not found.get("disabled"):
            cur_role = (found.get("role") or DEFAULT_ROLE).strip().lower()
            if cur_role == "admin" and _active_admin_count(accounts) <= 1:
                raise AccountError("cannot disable the last active admin account")
        if disabled:
            found["disabled"] = True
        else:
            found.pop("disabled", None)
        _save(root, accounts)
    return {
        "name": name,
        "actor": found.get("actor") or "",
        "role": (found.get("role") or DEFAULT_ROLE).strip().lower(),
        "disabled": bool(disabled),
    }


def delete(root: Path, name: str) -> dict:
    """Remove a shared-server account."""
    name = _name(name)
    with _acct_lock(root):
        accounts = load(root)
        found = next((item for item in accounts if item.get("name") == name), None)
        if found is None:
            raise AccountError(f"account not found: {name}")
        cur_role = (found.get("role") or DEFAULT_ROLE).strip().lower()
        if (cur_role == "admin" and not found.get("disabled")
                and len(accounts) > 1 and _active_admin_count(accounts) <= 1):
            raise AccountError("cannot delete the last active admin account while other accounts exist")
        remaining = [item for item in accounts if item.get("name") != name]
        _save(root, remaining)
    return {"name": name, "actor": found.get("actor") or "", "deleted": True}


def change_password(root: Path, name: str, current_password: str, new_password: str) -> dict:
    """Self-service password change: verifies ``current_password`` before replacing."""
    name = _name(name)
    if not current_password or not new_password:
        raise AccountError("current password and new password are required")
    if len(new_password) < 12:
        raise AccountError("new password must be at least 12 characters")
    verified = verify(root, name, current_password)
    if verified is None:
        raise AccountError("current password is incorrect")
    salt, digest = _hash(new_password)
    with _acct_lock(root):
        accounts = load(root)
        found = next((item for item in accounts if item.get("name") == name), None)
        if found is None:
            raise AccountError(f"account not found: {name}")
        found["salt"] = salt
        found["hash"] = digest
        _save(root, accounts)
    return {"name": name, "actor": found.get("actor") or "", "changed": True}


def role_for(root: Path, name: str) -> str:
    """Return the current stored role for ``name``, or ``'viewer'`` if missing."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return "viewer"
    for item in load(root):
        if item.get("name") == wanted:
            return (item.get("role") or DEFAULT_ROLE).strip().lower()
    return "viewer"


def reset(root: Path, name: str) -> str:
    """Replace the password. Returns the new one once."""
    name = _name(name)
    shown = secrets.token_urlsafe(18)
    salt, digest = _hash(shown)
    with _acct_lock(root):
        accounts = load(root)
        found = next((item for item in accounts if item.get("name") == name), None)
        if found is None:
            raise AccountError(f"account not found: {name}")
        found["salt"] = salt
        found["hash"] = digest
        _save(root, accounts)
    return shown


_DUMMY_SALT = b"stead-dummy-salt"


def verify(root: Path, name: str, password: str) -> dict | None:
    """Return {name, actor} or None. Does not say which part was wrong."""
    wanted = (name or "").strip().lower()
    if not wanted or not password:
        return None
    for item in load(root):
        if item.get("name") != wanted:
            continue
        if item.get("disabled"):
            _hash(password, _DUMMY_SALT)
            return None
        salt = item.get("salt") or ""
        expected = item.get("hash") or ""
        if not salt or not expected:
            return None
        try:
            _salt, digest = _hash(password, bytes.fromhex(salt))
        except ValueError:
            return None
        if secrets.compare_digest(digest, expected):
            return {
                "name": wanted,
                "actor": item.get("actor") or "",
                "role": (item.get("role") or DEFAULT_ROLE).strip().lower(),
            }
        return None
    # Equalize timing when the username does not exist.
    _hash(password, _DUMMY_SALT)
    return None


def _name(name: str) -> str:
    name = (name or "").strip().lower()
    if not _NAME.match(name):
        raise AccountError("name must be letters, numbers, and hyphens")
    return name


def _hash(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)
    return salt.hex(), digest.hex()


def _save(root: Path, accounts: list[dict]) -> None:
    from ctx.util import atomic_write_json
    atomic_write_json(accounts_path(root), {"accounts": accounts}, mode=0o600, prefix=".accounts-")
