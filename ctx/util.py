"""Shared pure-stdlib utilities (slugs, git URL parsing, atomic JSON writes)."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str, *, fallback: str = "item", max_len: int = 64) -> str:
    """Turn arbitrary text into a safe lowercase kebab-case slug."""
    slug = _SLUG_RE.sub("-", (text or "").lower()).strip("-")
    if max_len > 0:
        slug = slug[:max_len].strip("-")
    return slug or fallback


def parse_owner_repo(url: str) -> str:
    """Extract ``owner/name`` (or nested ``group/sub/name``) from an HTTPS or SSH repo URL."""
    raw = (url or "").strip().rstrip("/")
    if not raw:
        return ""
    if raw.startswith("git@") and ":" in raw:
        rest = raw.split(":", 1)[1].strip("/")
    elif "://" in raw:
        after_scheme = raw.split("://", 1)[1]
        if "/" not in after_scheme:
            return ""
        rest = after_scheme.split("/", 1)[1].strip("/")
    else:
        for host in ("github.com/", "gitlab.com/"):
            if raw.lower().startswith(host):
                rest = raw[len(host):].strip("/")
                break
        else:
            return ""
    if rest.endswith(".git"):
        rest = rest[:-4]
    parts = [p for p in rest.split("/") if p]
    return "/".join(parts) if len(parts) >= 2 else ""


def atomic_write_json(path: Path, payload: object, *, mode: int = 0o600,
                      prefix: str = ".tmp-") -> None:
    """Atomically write ``payload`` as pretty JSON with optional POSIX mode bits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        if os.name != "nt" and mode:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass  # best-effort cleanup of temp file before re-raising
        raise
