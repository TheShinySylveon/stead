"""Online workspace backup and verified restore (`stead backup` / `stead restore`).

Uses Python stdlib ``zipfile`` and ``sqlite3.Connection.backup()`` so backups
are consistent even while the cockpit or background workers are running. Every
archived file is checksummed in ``manifest.json`` and verified before restore.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, UTC
from pathlib import Path

from ctx import __version__, db

ENCRYPTED_MAGIC = b"STEADENC1"
_SALT_LEN = 16
_NONCE_LEN = 12
_GCM_TAG_LEN = 16
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LEN = 32
_MISSING_CRYPTO_ERROR = "install stead[security] (cryptography) to use encrypted backups"


class BackupError(Exception):
    pass


def _load_crypto():
    """Import optional ``cryptography`` primitives or raise a clear BackupError."""
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    except ImportError as exc:
        raise BackupError(_MISSING_CRYPTO_ERROR) from exc
    return AESGCM, Scrypt, InvalidTag


def encryption_available() -> bool:
    """Return True when optional ``stead[security]`` (``cryptography``) is installed."""
    try:
        _load_crypto()
        return True
    except BackupError:
        return False


def encrypt_bytes(plaintext: bytes, passphrase: str) -> bytes:
    """Encrypt ``plaintext`` with Scrypt + AES-256-GCM using magic header ``STEADENC1``."""
    if not isinstance(passphrase, str) or not passphrase:
        raise BackupError("a non-empty passphrase is required for encrypted backups")
    AESGCM, Scrypt, _InvalidTag = _load_crypto()
    salt = os.urandom(_SALT_LEN)
    nonce = os.urandom(_NONCE_LEN)
    key = Scrypt(
        salt=salt,
        length=_KEY_LEN,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    ).derive(passphrase.encode("utf-8"))
    aad = ENCRYPTED_MAGIC + salt
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return ENCRYPTED_MAGIC + salt + nonce + ciphertext


def decrypt_bytes(blob: bytes, passphrase: str) -> bytes:
    """Authenticate and decrypt a ``STEADENC1`` encrypted backup payload."""
    if not isinstance(passphrase, str) or not passphrase:
        raise BackupError("a non-empty passphrase is required to decrypt an encrypted backup")
    AESGCM, Scrypt, InvalidTag = _load_crypto()
    if not isinstance(blob, bytes | bytearray) or not bytes(blob).startswith(ENCRYPTED_MAGIC):
        raise BackupError("not a Stead encrypted backup archive (missing STEADENC1 header)")
    raw = bytes(blob)
    min_len = len(ENCRYPTED_MAGIC) + _SALT_LEN + _NONCE_LEN + _GCM_TAG_LEN
    if len(raw) < min_len:
        raise BackupError("encrypted backup archive is truncated or corrupted")
    offset = len(ENCRYPTED_MAGIC)
    salt = raw[offset:offset + _SALT_LEN]
    offset += _SALT_LEN
    nonce = raw[offset:offset + _NONCE_LEN]
    ciphertext = raw[offset + _NONCE_LEN:]
    key = Scrypt(
        salt=salt,
        length=_KEY_LEN,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    ).derive(passphrase.encode("utf-8"))
    aad = ENCRYPTED_MAGIC + salt
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise BackupError(
            "failed to decrypt backup: wrong passphrase or tampered ciphertext"
        ) from exc


def is_encrypted_backup(archive_path: Path) -> bool:
    """Return True if ``archive_path`` begins with the ``STEADENC1`` header."""
    path = Path(archive_path)
    if not path.is_file():
        return False
    try:
        with path.open("rb") as fh:
            return fh.read(len(ENCRYPTED_MAGIC)) == ENCRYPTED_MAGIC
    except OSError:
        return False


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


def create_backup(
    root: Path,
    *,
    out_path: Path | None = None,
    include_private: bool = True,
    passphrase: str = "",
    include_private_config: bool = False,
) -> dict:
    """Create a verified zip backup (optionally AES-256-GCM encrypted) of ``root``."""
    if include_private_config and not passphrase:
        raise BackupError(
            "include_private_config=True requires a non-empty passphrase (use --encrypt)"
        )
    encrypted = bool(passphrase)
    if encrypted:
        _load_crypto()

    root = Path(root).resolve()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    ext = ".zip.enc" if encrypted else ".zip"
    if out_path is None:
        dest = root / "private" / "backups" / f"stead-backup-{stamp}{ext}"
    else:
        dest = Path(out_path)
        if not dest.is_absolute():
            dest = (Path.cwd() / dest).resolve()
        if dest.is_dir():
            dest = dest / f"stead-backup-{stamp}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)

    effective_include_private = bool(include_private or include_private_config)
    files = _collect_files(root, include_private=effective_include_private)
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
                "created": datetime.now(UTC).isoformat(timespec="seconds"),
                "include_private": effective_include_private,
                "include_private_config": bool(include_private_config),
                "encrypted": encrypted,
                "has_state_db": has_db,
                "file_count": len(checksums),
                "sha256": checksums,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        if encrypted:
            enc_bytes = encrypt_bytes(tmp_zip.read_bytes(), passphrase)
            tmp_enc = tmp_dir / "archive.zip.enc"
            tmp_enc.write_bytes(enc_bytes)
            shutil.move(str(tmp_enc), str(dest))
            try:
                os.chmod(dest, 0o600)
            except OSError:
                pass  # best-effort permissions hardening on platforms supporting chmod
        else:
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
        "include_private": effective_include_private,
        "include_private_config": bool(include_private_config),
        "encrypted": encrypted,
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


def restore_backup(
    root: Path,
    archive_path: Path,
    *,
    force: bool = False,
    passphrase: str = "",
    include_private_config: bool = False,
) -> dict:
    """Verify checksums and restore a Stead backup archive (plain or encrypted) into ``root``."""
    if include_private_config and not passphrase:
        raise BackupError(
            "include_private_config=True requires a non-empty passphrase"
        )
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

    was_encrypted = is_encrypted_backup(archive)
    if include_private_config and not was_encrypted:
        raise BackupError(
            "refusing include_private_config=True on an unencrypted backup archive"
        )
    zip_source: Path | io.BytesIO
    if was_encrypted:
        if not passphrase:
            raise BackupError(
                "backup archive is encrypted; provide a passphrase to restore"
            )
        plain_zip = decrypt_bytes(archive.read_bytes(), passphrase)
        zip_source = io.BytesIO(plain_zip)
    else:
        zip_source = archive

    try:
        with zipfile.ZipFile(zip_source, "r") as zf:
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
        "encrypted": was_encrypted,
    }
