"""Run-log retention and pruning (`stead gc`).

Removes old ``factories/<name>/runs/`` artifacts while preserving:
- every ``context/`` markdown file (including ``build-record`` documents),
- eval cases and results,
- ``state.db`` ``runs`` ledger rows and ``stead metrics`` history,
- the newest ``keep_last`` runs per factory, and ``.gitkeep`` placeholders.

Dry-run by default: pass ``dry_run=False`` (CLI ``--apply``) to delete.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

DEFAULT_OLDER_THAN_DAYS = 30
DEFAULT_KEEP_LAST = 20


class GcError(Exception):
    pass


def _dir_size(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for child in path.rglob("*"):
        if child.is_file() and not child.is_symlink():
            try:
                total += child.stat().st_size
            except OSError:
                continue
    return total


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def collect_runs(root: Path, *, older_than_days: int = DEFAULT_OLDER_THAN_DAYS,
                 keep_last: int = DEFAULT_KEEP_LAST, factory: str = "",
                 dry_run: bool = True, now: float | None = None) -> dict:
    """Scan (and, when ``dry_run=False``, prune) old factory run artifacts."""
    if older_than_days < 0:
        raise GcError("older_than_days must be >= 0")
    if keep_last < 0:
        raise GcError("keep_last must be >= 0")

    factories_dir = root / "factories"
    if not factories_dir.is_dir():
        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "older_than_days": older_than_days,
            "keep_last": keep_last,
            "factory": factory,
            "candidates": [],
            "pruned_count": 0,
            "kept_count": 0,
            "bytes_reclaimed": 0,
        }

    cutoff = (time.time() if now is None else float(now)) - (older_than_days * 86400.0)
    target_factory = (factory or "").strip()

    candidates: list[dict] = []
    kept_count = 0
    bytes_reclaimed = 0

    for fac_dir in sorted(factories_dir.iterdir()):
        if not fac_dir.is_dir() or fac_dir.is_symlink():
            continue
        if target_factory and fac_dir.name != target_factory:
            continue
        runs_dir = fac_dir / "runs"
        if not runs_dir.is_dir() or runs_dir.is_symlink():
            continue

        entries: list[tuple[float, Path]] = []
        for entry in runs_dir.iterdir():
            if entry.name == ".gitkeep" or entry.is_symlink():
                continue
            if not _is_within(entry, runs_dir):
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            entries.append((mtime, entry))

        # Newest first so keep_last always retains the most recent runs.
        entries.sort(key=lambda item: (item[0], item[1].name), reverse=True)
        for idx, (mtime, entry) in enumerate(entries):
            if idx < keep_last or mtime >= cutoff:
                kept_count += 1
                continue
            size = _dir_size(entry)
            rel = entry.relative_to(root).as_posix()
            if not dry_run:
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
            bytes_reclaimed += size
            candidates.append({
                "factory": fac_dir.name,
                "name": entry.name,
                "path": rel,
                "bytes": size,
                "age_days": round(max(0.0, ((time.time() if now is None else float(now)) - mtime) / 86400.0), 1),
            })

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "older_than_days": older_than_days,
        "keep_last": keep_last,
        "factory": target_factory,
        "candidates": candidates,
        "pruned_count": len(candidates),
        "kept_count": kept_count,
        "bytes_reclaimed": bytes_reclaimed,
    }
