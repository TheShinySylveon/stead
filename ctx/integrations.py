"""Desktop quick-capture integrations (Raycast, Web Clipper bookmarklet) & live watcher.

All generators produce deterministic, shell-safe / JS-safe snippets with zero
hardcoded credentials. ``WorkspaceWatcher`` watches ``context/`` and ``inbox/``
for external Markdown edits (Obsidian, VS Code, Claude Code), using
``watchfiles.watch`` when ``stead[live]`` is installed and falling back
seamlessly to a stdlib ``(rel_path, mtime_ns, size)`` snapshot diff.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import urlparse


def render_raycast_capture_script(root: Path) -> str:
    """Return a ready-to-save POSIX Raycast script for ``stead capture``."""
    quoted_root = shlex.quote(str(Path(root).resolve()))
    return (
        "#!/bin/sh\n"
        "# Required parameters:\n"
        "# @raycast.schemaVersion 1\n"
        "# @raycast.title Stead Quick Capture\n"
        "# @raycast.mode compact\n"
        "#\n"
        "# Optional parameters:\n"
        "# @raycast.packageName Stead\n"
        '# @raycast.argument1 { "type": "text", "placeholder": "Note text" }\n'
        '# @raycast.argument2 { "type": "text", "placeholder": "Title (optional)", "optional": true }\n'
        "\n"
        "set -eu\n"
        f"ROOT={quoted_root}\n"
        'if [ -n "${2:-}" ]; then\n'
        '  exec stead --root "$ROOT" capture "$1" --title "$2"\n'
        "else\n"
        '  exec stead --root "$ROOT" capture "$1"\n'
        "fi\n"
    )


def render_raycast_search_script(root: Path) -> str:
    """Return a ready-to-save POSIX Raycast script for ``stead context search --json``."""
    quoted_root = shlex.quote(str(Path(root).resolve()))
    return (
        "#!/bin/sh\n"
        "# Required parameters:\n"
        "# @raycast.schemaVersion 1\n"
        "# @raycast.title Stead Context Search\n"
        "# @raycast.mode fullOutput\n"
        "#\n"
        "# Optional parameters:\n"
        "# @raycast.packageName Stead\n"
        '# @raycast.argument1 { "type": "text", "placeholder": "Search query" }\n'
        "\n"
        "set -eu\n"
        f"ROOT={quoted_root}\n"
        'exec stead --root "$ROOT" context search "$1" --json\n'
    )


def render_web_clipper_bookmarklet(origin: str = "http://127.0.0.1:8765") -> str:
    """Return a ``javascript:`` bookmarklet opening Stead Quick-Capture prefilled."""
    cleaned = str(origin or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"bookmarklet origin must be an http:// or https:// URL (got {origin!r})")
    origin_js = json.dumps(cleaned)
    return (
        "javascript:(()=>{const o="
        f"{origin_js}"
        ';const t=document.title||"";'
        'const u=location.href||"";'
        'const s=window.getSelection?String(window.getSelection()).trim():"";'
        'const b=s?(s+"\\n\\nSource: "+u):("Source: "+u);'
        'const q="?capture=1&title="+encodeURIComponent(t)+"&url="+encodeURIComponent(u)+"&body="+encodeURIComponent(b);'
        'window.open(o+"/"+q,"_blank","noopener,noreferrer");})();'
    )


def watchfiles_available() -> bool:
    """Return True when the optional ``watchfiles`` package (``stead[live]``) is installed."""
    return importlib.util.find_spec("watchfiles") is not None


class WorkspaceWatcher:
    """Watches ``context/`` and ``inbox/`` for external Markdown edits.

    Uses ``watchfiles.watch`` when ``stead[live]`` is installed and falls back
    seamlessly to a lightweight stdlib ``(rel_path, mtime_ns, size)`` snapshot diff.
    """

    def __init__(
        self,
        root: Path,
        *,
        dirs: tuple[str, ...] = ("context", "inbox"),
        extensions: tuple[str, ...] = (".md",),
    ) -> None:
        self.root = Path(root).resolve()
        self.dirs = tuple(dirs)
        self.extensions = tuple(ext.lower() for ext in extensions)
        self._snapshot: dict[str, tuple[int, int]] = self._scan()

    @staticmethod
    def uses_watchfiles() -> bool:
        return watchfiles_available()

    def _is_within_root(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.root)
            return True
        except (OSError, ValueError):
            return False

    def _matches(self, path: Path) -> bool:
        if path.name.startswith("."):
            return False
        if not self.extensions:
            return True
        return path.suffix.lower() in self.extensions

    def _scan(self) -> dict[str, tuple[int, int]]:
        snap: dict[str, tuple[int, int]] = {}
        for rel_dir in self.dirs:
            base = self.root / rel_dir
            if not base.is_dir() or base.is_symlink():
                continue
            for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                dp = Path(dirpath)
                for fname in sorted(filenames):
                    if fname.startswith("."):
                        continue
                    fpath = dp / fname
                    if fpath.is_symlink() or not self._matches(fpath):
                        continue
                    if not self._is_within_root(fpath):
                        continue
                    try:
                        st = fpath.stat()
                    except OSError:
                        continue
                    rel = fpath.relative_to(self.root).as_posix()
                    snap[rel] = (st.st_mtime_ns, st.st_size)
        return snap

    def snapshot(self) -> dict[str, tuple[int, int]]:
        """Return a shallow copy of the current ``rel_path -> (mtime_ns, size)`` map."""
        return dict(self._snapshot)

    def poll_once(self) -> list[str]:
        """Diff current filesystem state against the previous snapshot and return changed paths."""
        current = self._scan()
        changed: set[str] = set()
        for rel, sig in current.items():
            if self._snapshot.get(rel) != sig:
                changed.add(rel)
        for rel in self._snapshot:
            if rel not in current:
                changed.add(rel)
        self._snapshot = current
        return sorted(changed)

    def watch(
        self,
        *,
        stop_event: threading.Event | None = None,
        poll_interval: float = 1.0,
        on_change: Callable[[list[str]], None] | None = None,
    ) -> Iterator[list[str]]:
        """Yield sorted lists of changed relative paths using ``watchfiles`` or stdlib polling."""
        if watchfiles_available():
            import watchfiles  # type: ignore[import-not-found]

            targets = [self.root / d for d in self.dirs if (self.root / d).is_dir()]
            if targets:
                for changes in watchfiles.watch(*targets, stop_event=stop_event):
                    paths: set[str] = set()
                    for _change_kind, raw_path in changes:
                        p = Path(raw_path)
                        if not self._matches(p):
                            continue
                        try:
                            rel = p.resolve().relative_to(self.root).as_posix()
                        except (OSError, ValueError):
                            continue
                        paths.add(rel)
                    if paths:
                        self._snapshot = self._scan()
                        ordered = sorted(paths)
                        if on_change is not None:
                            on_change(ordered)
                        yield ordered
                return

        interval = max(0.05, float(poll_interval))
        while True:
            if stop_event is not None:
                if stop_event.wait(interval):
                    break
            else:
                time.sleep(interval)
            changed = self.poll_once()
            if changed:
                if on_change is not None:
                    on_change(changed)
                yield changed
