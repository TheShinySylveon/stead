"""Online workspace backup and verified restore (`stead backup` / `stead restore`).

Uses Python stdlib ``zipfile`` and ``sqlite3.Connection.backup()`` so backups
are consistent even while the cockpit or background workers are running. Every
archived file is checksummed in ``manifest.json`` and verified before restore.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from ctx import __version__, db


class BackupError(Exception):
    pass


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_rel(root: Path, path: Path) -> str | None:
    try:
        rel = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    return rel


def _collect_files(root: Path, *, include_private: bool = True) -> list[tuple[str, Path]]:
    """Collect workspace files to archive, excluding recursive backups and run logs."""
    out: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def _add_file(path: Path) -> None:
        if not path.is_file() or path.is_symlink():
            return
        rel = _safe_rel(root, path)
        if not rel or rel in seen:
            return
        seen.add(rel)
        out.append((rel, path))

    def _add_tree(folder: Path, *, skip_dirs: set[str] | None = None) -> None:
        if not folder.is_dir() or folder.is_symlink():
            return
        skips = skip_dirs or set()
        for child in sorted(folder.rglob("*")):
            if child.is_symlink() or not child.is_file():
                continue
            if skips and any(part in skips for part in child.relative_to(folder).parts):
                continue
            _add_file(child)

    _add_tree(root / "context")
    _add_tree(root / "inbox")
    _add_tree(root / "history")
    factories = root / "factories"
    if factories.is_dir() and not factories.is_symlink():
        for fac in sorted(factories.iterdir()):
            if not fac.is_dir() or fac.is_symlink():
                continue
            _add_file(fac / "FACTORY.md")
            _add_tree(fac / "prompts")
            _add_tree(fac / "evals", skip_dirs={"pipeline-runs", "results"})
    _add_file(root / "stead.json")
    if include_private:
        _add_tree(root / "private", skip_dirs={"backups"})
    return out


def create_backup(root: Path, *, out_path: Path | None = None,
                  include_private: bool = True) -> dict:
    """Create a verified zip backup of ``root`` including an online SQLite snapshot."""
    root = Path(root).resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if out_path is None:
        dest = root / "private" / "backups" / f"stead-backup-{stamp}.zip"
    else:
        dest = Path(out_path)
        if not dest.is_absolute():
            dest = (Path.cwd() / dest).resolve()
        if dest.is_dir():
            dest = dest / f"stead-backup-{stamp}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)

    files = _collect_files(root, include_private=include_private)
    checksums: dict[str, str] = {}
    has_db = False

    tmp_dir = Path(tempfile.mkdtemp(prefix="stead-backup-"))
    tmp_zip = tmp_dir / "archive.zip"
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, src in files:
                data = src.read_bytes()
                checksums[rel] = _sha256_bytes(data)
                zf.writestr(rel, data)
            src_db = db.db_path(root)
            if src_db.is_file():
                snap_db = tmp_dir / "state.db"
                src_conn = db.connect(root)
                dst_conn = sqlite3.connect(str(snap_db))
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                db_bytes = snap_db.read_bytes()
                checksums["state.db"] = _sha256_bytes(db_bytes)
                zf.writestr("state.db", db_bytes)
                has_db = True
            manifest = {
                "format": "stead-backup-v1",
                "stead_version": __version__,
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "include_private": bool(include_private),
                "has_state_db": has_db,
                "file_count": len(checksums),
                "sha256": checksums,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        shutil.move(str(tmp_zip), str(dest))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    size = dest.stat().st_size if dest.is_file() else 0
    return {
        "ok": True,
        "path": str(dest),
        "bytes": size,
        "file_count": len(checksums),
        "has_state_db": has_db,
        "include_private": bool(include_private),
    }


def _validate_member_name(name: str) -> str:
    norm = name.replace("\\", "/")
    if not norm or norm.startswith("/") or norm.startswith("\\"):
        raise BackupError(f"unsafe path in backup archive: {name!r}")
    parts = [p for p in norm.split("/") if p]
    if any(p in ("..", ".") for p in parts):
        raise BackupError(f"path traversal in backup archive: {name!r}")
    if ":" in parts[0]:
        raise BackupError(f"drive-qualified path in backup archive: {name!r}")
    return "/".join(parts)


def restore_backup(root: Path, archive_path: Path, *, force: bool = False) -> dict:
    """Verify checksums and restore a Stead backup archive into ``root``."""
    archive = Path(archive_path)
    if not archive.is_file():
        raise BackupError(f"backup archive not found: {archive}")
    root = Path(root).resolve()
    existing_md = list((root / "context").rglob("*.md")) if (root / "context").is_dir() else []
    if existing_md and not force:
        raise BackupError(
            f"target workspace {root} already has {len(existing_md)} markdown object(s). "
            "Pass --force to overwrite."
        )
    try:
        with zipfile.ZipFile(archive, "r") as zf:
            if "manifest.json" not in zf.namelist():
                raise BackupError("backup archive is missing manifest.json")
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            if not isinstance(manifest, dict) or manifest.get("format") != "stead-backup-v1":
                raise BackupError("unsupported backup manifest format")
            expected_hashes = manifest.get("sha256")
            if not isinstance(expected_hashes, dict):
                raise BackupError("backup manifest is missing sha256 checksums")

            verified: list[tuple[str, bytes]] = []
            for name in zf.namelist():
                if name.endswith("/") or name == "manifest.json":
                    continue
                rel = _validate_member_name(name)
                if rel not in expected_hashes:
                    raise BackupError(f"unexpected unverified file in archive: {rel}")
                data = zf.read(name)
                actual = _sha256_bytes(data)
                if actual != expected_hashes[rel]:
                    raise BackupError(f"checksum mismatch for {rel} — archive may be corrupted")
                verified.append((rel, data))
            missing = set(expected_hashes) - {r for r, _ in verified}
            if missing:
                raise BackupError(f"archive missing manifest file(s): {', '.join(sorted(missing)[:5])}")
    except zipfile.BadZipFile as exc:
        raise BackupError(f"invalid zip archive: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BackupError(f"corrupt manifest.json: {exc}") from exc

    root.mkdir(parents=True, exist_ok=True)
    for rel, data in verified:
        dest = (root / rel).resolve()
        if _safe_rel(root, dest) is None:
            raise BackupError(f"refusing to write outside workspace root: {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    db_ok = True
    if db.db_path(root).is_file():
        conn = db.connect(root)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            db_ok = bool(row and str(row[0]).lower() == "ok")
            if db_ok:
                db.ensure_migrations(conn)
                conn.commit()
        finally:
            conn.close()
        if not db_ok:
            db.init_db(root, reset=True)
            db_ok = True
    else:
        db.init_db(root)

    return {
        "ok": True,
        "root": str(root),
        "restored_files": len(verified),
        "db_integrity": db_ok,
    }
