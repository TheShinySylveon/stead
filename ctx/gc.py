"""Run-log retention and orphaned sidecar pruning (`stead gc`).

Removes old ``factories/<name>/runs/`` (and eval history) artifacts plus, by
default when not scoped to a single factory, orphaned JSON sidecars under
``private/{local_reviews,proofs,steer}/`` whose parent contribution markdown
file no longer exists in ``context/contributions/``, while preserving:
- every ``context/`` markdown file (including ``build-record`` documents),
- active contribution sidecars in ``private/{local_reviews,proofs,steer}/``,
- eval cases and active results,
- ``state.db`` ``runs`` ledger rows and ``stead metrics`` history,
- the newest ``keep_last`` runs per factory, and ``.gitkeep`` placeholders.

Dry-run by default: pass ``dry_run=False`` (CLI ``--apply``) to delete.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from ctx import frontmatter

DEFAULT_OLDER_THAN_DAYS = 30
DEFAULT_KEEP_LAST = 20
PRIVATE_SIDECAR_STORES = ("local_reviews", "proofs", "steer")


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


def _active_contribution_sidecars(root: Path) -> tuple[set[str], dict[str, set[str]]]:
    """Return ``(active_ids, expected_filenames_by_store)`` for live contributions."""
    active_ids: set[str] = set()
    by_store: dict[str, set[str]] = {name: set() for name in PRIVATE_SIDECAR_STORES}
    contrib_dir = root / "context" / "contributions"
    if contrib_dir.is_dir() and not contrib_dir.is_symlink():
        for md_path in contrib_dir.glob("*.md"):
            if md_path.is_symlink():
                continue
            raw_ids = {md_path.stem, f"contribution-{md_path.stem}"}
            try:
                meta, _body = frontmatter.parse(md_path.read_text(encoding="utf-8"))
                cid = str(meta.get("id") or "").strip()
                if cid:
                    raw_ids.add(cid)
            except (OSError, UnicodeDecodeError, ValueError):
                pass  # preserve stem fallbacks even if frontmatter is malformed
            for cid in raw_ids:
                if not cid:
                    continue
                active_ids.add(cid)
                lr_safe = re.sub(r"[^A-Za-z0-9._-]+", "_", cid).strip("._")
                if lr_safe:
                    by_store["local_reviews"].add(f"{lr_safe}.json")
                pr_safe = re.sub(r"[^A-Za-z0-9._-]+", "-", cid).strip("-")
                if pr_safe and pr_safe not in {".", ".."}:
                    by_store["proofs"].add(f"{pr_safe}.json")
                st_safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", cid).strip("._") or "spec"
                by_store["steer"].add(f"{st_safe}.json")
    return active_ids, by_store


def _sidecar_matches_active_id(entry: Path, active_ids: set[str]) -> bool:
    """Fallback check inspecting embedded ``contribution`` field inside a JSON sidecar."""
    if not active_ids:
        return False
    try:
        data = json.loads(entry.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if isinstance(data, dict):
        cid = str(data.get("contribution") or "").strip()
        return bool(cid and cid in active_ids)
    return False


def collect_runs(
    root: Path,
    *,
    older_than_days: int = DEFAULT_OLDER_THAN_DAYS,
    keep_last: int = DEFAULT_KEEP_LAST,
    factory: str = "",
    prune_orphans: bool = True,
    dry_run: bool = True,
    now: float | None = None,
) -> dict:
    """Scan (and, when ``dry_run=False``, prune) old factory run artifacts and orphaned sidecars."""
    if older_than_days < 0:
        raise GcError("older_than_days must be >= 0")
    if keep_last < 0:
        raise GcError("keep_last must be >= 0")

    now_ts = time.time() if now is None else float(now)
    cutoff = now_ts - (older_than_days * 86400.0)
    target_factory = (factory or "").strip()

    candidates: list[dict] = []
    kept_count = 0
    orphans_pruned = 0
    bytes_reclaimed = 0

    factories_dir = root / "factories"
    if factories_dir.is_dir() and not factories_dir.is_symlink():
        for fac_dir in sorted(factories_dir.iterdir()):
            if not fac_dir.is_dir() or fac_dir.is_symlink():
                continue
            if target_factory and fac_dir.name != target_factory:
                continue
            runs_dir = fac_dir / "runs"
            if runs_dir.is_dir() and not runs_dir.is_symlink():
                entries: list[tuple[float, Path]] = []
                for entry in runs_dir.iterdir():
                    if entry.name == ".gitkeep" or entry.name.startswith(".build-started-") or entry.is_symlink():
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
                        "kind": "run",
                        "name": entry.name,
                        "path": rel,
                        "bytes": size,
                        "age_days": round(max(0.0, (now_ts - mtime) / 86400.0), 1),
                    })

            # Also prune old eval run/history artifacts under factories/<name>/evals/{pipeline-runs,results/history}.
            for eval_sub in (fac_dir / "evals" / "pipeline-runs", fac_dir / "evals" / "results" / "history"):
                if not eval_sub.is_dir() or eval_sub.is_symlink():
                    continue
                eval_entries: list[tuple[float, Path]] = []
                for entry in eval_sub.iterdir():
                    if entry.name == ".gitkeep" or entry.is_symlink() or not _is_within(entry, eval_sub):
                        continue
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        continue
                    eval_entries.append((mtime, entry))
                eval_entries.sort(key=lambda item: (item[0], item[1].name), reverse=True)
                for idx, (mtime, entry) in enumerate(eval_entries):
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
                        "kind": "eval",
                        "name": entry.name,
                        "path": rel,
                        "bytes": size,
                        "age_days": round(max(0.0, (now_ts - mtime) / 86400.0), 1),
                    })

    if prune_orphans and not target_factory:
        priv_root = root / "private"
        if priv_root.is_dir() and not priv_root.is_symlink():
            active_ids, active_by_store = _active_contribution_sidecars(root)
            for store_name in PRIVATE_SIDECAR_STORES:
                store_dir = priv_root / store_name
                if not store_dir.is_dir() or store_dir.is_symlink():
                    continue
                known_files = active_by_store[store_name]
                for entry in sorted(store_dir.iterdir(), key=lambda p: p.name):
                    if (
                        entry.is_symlink()
                        or not entry.is_file()
                        or entry.name.startswith(".")
                        or entry.suffix.lower() != ".json"
                        or not _is_within(entry, store_dir)
                    ):
                        continue
                    if entry.name in known_files or _sidecar_matches_active_id(entry, active_ids):
                        kept_count += 1
                        continue
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    size = st.st_size
                    rel = entry.relative_to(root).as_posix()
                    if not dry_run:
                        entry.unlink()
                    bytes_reclaimed += size
                    orphans_pruned += 1
                    candidates.append({
                        "factory": f"private/{store_name}",
                        "kind": "orphan",
                        "name": entry.name,
                        "path": rel,
                        "bytes": size,
                        "age_days": round(max(0.0, (now_ts - st.st_mtime) / 86400.0), 1),
                    })

    if not dry_run:
        from ctx import db
        if db.db_path(root).is_file():
            try:
                conn = db.connect(root)
                try:
                    conn.execute("PRAGMA optimize")
                finally:
                    conn.close()
            except Exception:
                pass  # best-effort SQLite planner maintenance

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "older_than_days": older_than_days,
        "keep_last": keep_last,
        "factory": target_factory,
        "prune_orphans": bool(prune_orphans),
        "candidates": candidates,
        "pruned_count": len(candidates),
        "orphans_pruned": orphans_pruned,
        "kept_count": kept_count,
        "bytes_reclaimed": bytes_reclaimed,
    }
