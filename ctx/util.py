"""Shared pure-stdlib utilities (slugs, git URL parsing, atomic JSON writes)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}


def _thread_lock_for(path: Path) -> threading.Lock:
    key = os.path.normcase(str(path.resolve()))
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def file_lock(lock_path: Path) -> Iterator[None]:
    """Cross-platform in-process + advisory OS file lock for safe JSON RMW & appends."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tlock = _thread_lock_for(lock_path)
    with tlock:
        fh = open(lock_path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                if fh.tell() == 0:
                    fh.write(" ")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def locked_append_jsonl(path: Path, entry: dict, *, mode: int = 0o600) -> None:
    """Append one JSON object line safely under a cross-process file lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.parent / f".{path.name}.lock"
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with file_lock(lock_path):
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        fd = os.open(str(path), flags, mode if os.name != "nt" else 0o666)
        try:
            with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(line)
            if os.name != "nt" and mode:
                os.chmod(path, mode)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass  # fd already closed by fdopen
            raise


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
