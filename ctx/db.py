"""SQLite operational state. state.db is rebuildable; markdown is truth.

Stdlib sqlite3 only. `init_db` drops/recreates tables from schema.sql, seeds
the production prompt version, re-indexes task files, and loads eval JSON.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import date, datetime, UTC
from pathlib import Path

from ctx import objects

PKG_DIR = Path(__file__).resolve().parent
FIRST_FACTORY = "weekly-contribution-digest"
LEGACY_FACTORY = "weekly-project-status"
SCHEMA_VERSION = 3

_WAL_LOCK = threading.Lock()
_WAL_READY: set[str] = set()


def db_path(root: Path) -> Path:
    return root / "state.db"


def _ensure_wal(conn: sqlite3.Connection, path: Path) -> None:
    key = os.path.normcase(str(path.resolve()))
    with _WAL_LOCK:
        if key in _WAL_READY:
            return
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        with _WAL_LOCK:
            _WAL_READY.add(key)
    except sqlite3.OperationalError:
        pass  # read-only or unsupported filesystem: fall back to default journal mode


def connect(root: Path) -> sqlite3.Connection:
    path = db_path(root)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    _ensure_wal(conn, path)
    return conn


def ensure_migrations(conn: sqlite3.Connection) -> int:
    """Apply idempotent schema upgrades tracked by ``PRAGMA user_version``."""
    ver = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
    if ver >= SCHEMA_VERSION:
        return ver
    conn.execute(
        "CREATE TABLE IF NOT EXISTS objects ("
        "id TEXT NOT NULL, type TEXT NOT NULL, title TEXT NOT NULL, "
        "repo TEXT NOT NULL DEFAULT '', project TEXT NOT NULL DEFAULT '', "
        "visibility TEXT NOT NULL DEFAULT 'private', status TEXT NOT NULL DEFAULT '', "
        "updated TEXT NOT NULL DEFAULT '', path TEXT NOT NULL PRIMARY KEY, "
        "body TEXT NOT NULL DEFAULT '')"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_objects_type ON objects(type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_objects_repo ON objects(repo)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_objects_project ON objects(project)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_objects_updated ON objects(updated)")
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS objects_fts USING fts5("
        "id UNINDEXED, type UNINDEXED, title, body, "
        "repo UNINDEXED, project UNINDEXED, path UNINDEXED)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS relations ("
        "src_id TEXT NOT NULL, dst_id TEXT NOT NULL, rel_type TEXT NOT NULL, "
        "src_path TEXT NOT NULL, PRIMARY KEY (src_id, dst_id, rel_type))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_relations_src ON relations(src_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_relations_dst ON relations(dst_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_relations_path ON relations(src_path)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS background_tasks ("
        "id TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, "
        "status TEXT NOT NULL, started REAL NOT NULL, finished REAL, "
        "error TEXT NOT NULL DEFAULT '', metrics TEXT NOT NULL DEFAULT '{}', "
        "result TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions ("
        "token_hash TEXT PRIMARY KEY, account_name TEXT NOT NULL, "
        "actor TEXT NOT NULL, csrf_token TEXT NOT NULL, "
        "created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires)")
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
        if cols and "note" not in cols:
            conn.execute("ALTER TABLE runs ADD COLUMN note TEXT")
    except sqlite3.OperationalError:
        pass  # runs table may not exist yet during partial migration
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return SCHEMA_VERSION


def require_db(root: Path) -> None:
    if not db_path(root).exists():
        raise SystemExit("state.db not found — run `python -m stead init` first.")


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_body_fallback(path: Path) -> str:
    try:
        from ctx import frontmatter
        _, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        return body
    except (OSError, ValueError):
        return ""


def index_repo(conn: sqlite3.Connection, root: Path, path: Path, meta: dict,
               today: str, body: str | None = None, *,
               update_objects: bool = True) -> None:
    """Upsert one context/repos/ file into the repos and FTS5 indexes."""
    conn.execute(
        "INSERT OR REPLACE INTO repos "
        "(id, title, kind, url, default_branch, status, contributing, notes, path, created, updated) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (meta["id"], meta["title"], meta.get("kind", "oss"), meta.get("url"),
         meta.get("default_branch"), meta.get("status", "active"),
         meta.get("contributing"), meta.get("notes"),
         path.relative_to(root).as_posix(),
         meta.get("created", today), meta.get("updated", today)),
    )
    if update_objects:
        resolved_body = _read_body_fallback(path) if body is None else body
        _upsert_object_conn(conn, root, "repo", path, meta, resolved_body, today)


def index_contribution(conn: sqlite3.Connection, root: Path, path: Path, meta: dict,
                       today: str, body: str | None = None, *,
                       update_objects: bool = True) -> None:
    """Upsert one context/contributions/ file into the contributions and FTS5 indexes."""
    conn.execute(
        "INSERT OR REPLACE INTO contributions "
        "(id, title, repo, kind, number, url, role, state, ci, review, method, visibility, path, created, updated) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (meta["id"], meta["title"], meta.get("repo", ""), meta.get("kind", "issue"),
         int(meta.get("number", 0)), meta.get("url"), meta.get("role", "author"),
         meta.get("state", "open"), meta.get("ci", "none"), meta.get("review", "none"),
         meta.get("method", "spec-kit"), meta.get("visibility", "public"),
         path.relative_to(root).as_posix(),
         meta.get("created", today), meta.get("updated", today)),
    )
    if update_objects:
        resolved_body = _read_body_fallback(path) if body is None else body
        _upsert_object_conn(conn, root, "contribution", path, meta, resolved_body, today)


def reindex_github(conn: sqlite3.Connection, root: Path, *,
                   update_objects: bool = True) -> dict[str, int]:
    """Re-index repos + contributions from markdown (source of truth)."""
    today = date.today().isoformat()
    n_repos = n_contribs = 0
    for path, meta, body in objects.iter_objects(root, "repo"):
        index_repo(conn, root, path, meta, today, body, update_objects=update_objects)
        n_repos += 1
    for path, meta, body in objects.iter_objects(root, "contribution"):
        index_contribution(conn, root, path, meta, today, body, update_objects=update_objects)
        n_contribs += 1
    return {"repos": n_repos, "contributions": n_contribs}


def _prompt_paths(pdir: Path) -> list[Path]:
    return sorted(
        (p for p in pdir.glob("v*.md") if p.stem[1:].isdigit()),
        key=lambda p: int(p.stem[1:]),
    )


def _has_tables(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    names = {row["name"] for row in rows}
    return {"tasks", "repos", "contributions", "prompt_versions", "runs", "evals"} <= names


def init_db(root: Path, *, reset: bool = False) -> dict[str, int]:
    """Idempotent rebuild of the markdown index in state.db.

    When state.db already exists and ``reset`` is False, preserves the append-only
    ``runs`` ledger and existing ``prompt_versions`` promotions while rebuilding
    the index tables (`tasks`, `repos`, `contributions`, `evals`) and seeding any
    newly discovered prompt files. Pass ``reset=True`` to drop and recreate all
    tables from schema.sql."""
    existed = db_path(root).exists()
    # Best-effort offline hydration of any local repo's `.stead/` before rebuilding index.
    try:
        import importlib
        importlib.import_module("ctx.stead_publish").hydrate_stead_dir(root)
    except Exception:
        pass  # hydration must never block rebuilding state.db
    conn = connect(root)
    try:
        preserve = existed and not reset and _has_tables(conn)
        if not preserve:
            conn.executescript((PKG_DIR / "schema.sql").read_text(encoding="utf-8"))
        else:
            conn.execute("DELETE FROM tasks")
            conn.execute("DELETE FROM repos")
            conn.execute("DELETE FROM contributions")
            conn.execute("DELETE FROM evals")
            ensure_migrations(conn)
            conn.execute("DELETE FROM objects")
            conn.execute("DELETE FROM objects_fts")
            conn.execute("DELETE FROM relations")
        today = date.today().isoformat()

        # Seed prompt versions from factories/*/prompts/v*.md. For a fresh
        # factory (no rows yet), the HIGHEST version is production and lower
        # versions are retired. When preserving an existing DB, newly added
        # prompt files for an already-indexed factory are inserted as 'testing'
        # so an explicit promotion or rollback is never clobbered.
        n_prompts = 0
        fdirs = sorted((root / "factories").iterdir()) if (root / "factories").is_dir() else []
        for fdir in fdirs:
            pdir = fdir / "prompts"
            if not (fdir.is_dir() and pdir.is_dir()):
                continue
            paths = _prompt_paths(pdir)
            if not paths:
                continue
            existing_versions = {
                row["version"] for row in conn.execute(
                    "SELECT version FROM prompt_versions WHERE factory = ?",
                    (fdir.name,),
                ).fetchall()
            } if preserve else set()
            latest = paths[-1]
            for prompt_path in paths:
                version = prompt_path.stem
                if version in existing_versions:
                    n_prompts += 1
                    continue
                if existing_versions:
                    status = "testing"
                else:
                    status = "production" if prompt_path == latest else "retired"
                conn.execute(
                    "INSERT INTO prompt_versions (factory, version, status, path, created) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (fdir.name, version, status,
                     prompt_path.relative_to(root).as_posix(), today),
                )
                n_prompts += 1

        # Re-index tasks from markdown (source of truth).
        n_tasks = 0
        for path, meta, _body in objects.iter_objects(root, "task"):
            conn.execute(
                "INSERT OR REPLACE INTO tasks (id, title, project, status, path, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (meta["id"], meta["title"], meta.get("project"),
                 meta.get("status", "to-do"),
                 path.relative_to(root).as_posix(),
                 meta.get("created", today), meta.get("updated", today)),
            )
            n_tasks += 1

        # Re-index repos + contributions from markdown (GitHub cache layer).
        gh_counts = reindex_github(conn, root, update_objects=False)

        # Load eval cases from factories/*/evals/*.json.
        n_evals = 0
        for eval_path in sorted((root / "factories").glob("*/evals/*.json")):
            case = json.loads(eval_path.read_text(encoding="utf-8"))
            factory = eval_path.parent.parent.name
            conn.execute(
                "INSERT OR REPLACE INTO evals (id, factory, title, input, pass_criteria, path) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (case["id"], factory, case["title"], case["input"],
                 case["pass_criteria"], eval_path.relative_to(root).as_posix()),
            )
            n_evals += 1

        # Re-index all context/* markdown objects into unified objects + objects_fts.
        n_objects = reindex_objects(conn, root, today)

        conn.commit()
        return {"tasks": n_tasks, "evals": n_evals, "prompt_versions": n_prompts,
                "repos": gh_counts["repos"], "contributions": gh_counts["contributions"],
                "objects": n_objects}
    finally:
        conn.close()


def _repo_refs_str(meta: dict) -> str:
    """Comma-separated repo ids from `repo:` frontmatter and `repo:<id>` tags."""
    refs: list[str] = []
    seen: set[str] = set()
    repo_val = meta.get("repo")
    values = repo_val if isinstance(repo_val, list) else ([repo_val] if repo_val is not None else [])
    for val in values:
        s = str(val).strip()
        if s and s not in seen:
            seen.add(s)
            refs.append(s)
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    for tag in tags:
        text = str(tag).strip()
        if text.lower().startswith("repo:"):
            s = text[len("repo:"):].strip()
            if s and s not in seen:
                seen.add(s)
                refs.append(s)
    return ",".join(refs)


def _extract_relations(meta: dict) -> list[tuple[str, str]]:
    """Extract directed ``(dst_id, rel_type)`` pairs from frontmatter metadata."""
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(dst: str, rtype: str) -> None:
        d = (dst or "").strip()
        if d and (d, rtype) not in seen:
            seen.add((d, rtype))
            pairs.append((d, rtype))

    for key in ("project", "repo", "contribution", "related", "superseded_by", "depends_on", "parent_spec"):
        val = meta.get(key)
        vals = val if isinstance(val, list) else ([val] if val is not None else [])
        for item in vals:
            _add(str(item), key)
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    for tag in tags:
        text = str(tag).strip()
        if text.lower().startswith("repo:"):
            _add(text[len("repo:"):], "repo")
    return pairs


def _upsert_object_conn(conn: sqlite3.Connection, root: Path, otype: str,
                        path: Path, meta: dict, body: str, today: str) -> None:
    """Upsert one object row into ``objects``, ``objects_fts``, and ``relations``."""
    default_vis = "public" if otype in ("repo", "contribution") else "private"
    oid = str(meta.get("id") or path.stem)
    title = str(meta.get("title") or oid)
    repo_str = _repo_refs_str(meta)
    proj_str = str(meta.get("project") or "").strip()
    vis = str(meta.get("visibility") or default_vis).strip().lower()
    status = str(meta.get("status") or meta.get("state") or "").strip()
    updated = str(meta.get("updated") or today).strip()
    rel = path.relative_to(root).as_posix()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO objects "
            "(id, type, title, repo, project, visibility, status, updated, path, body) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (oid, otype, title, repo_str, proj_str, vis, status, updated, rel, body),
        )
        conn.execute("DELETE FROM objects_fts WHERE path = ?", (rel,))
        conn.execute(
            "INSERT INTO objects_fts (id, type, title, body, repo, project, path) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (oid, otype, title, body, repo_str, proj_str, rel),
        )
        conn.execute("DELETE FROM relations WHERE src_path = ?", (rel,))
        for dst_id, rel_type in _extract_relations(meta):
            if dst_id != oid:
                conn.execute(
                    "INSERT OR REPLACE INTO relations (src_id, dst_id, rel_type, src_path) "
                    "VALUES (?, ?, ?, ?)",
                    (oid, dst_id, rel_type, rel),
                )
    except sqlite3.OperationalError:
        pass  # older state.db missing newer tables; rebuilt on next `stead init`


def upsert_object(root: Path, otype: str, path: Path, meta: dict, body: str) -> None:
    """Incrementally update ``objects``, ``objects_fts``, and ``relations`` for one file."""
    if not db_path(root).is_file():
        return
    today = date.today().isoformat()
    try:
        conn = connect(root)
        try:
            ensure_migrations(conn)
            _upsert_object_conn(conn, root, otype, path, meta, body, today)
            conn.commit()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        pass  # read-only or older state.db; rebuilt on next `stead init`


def delete_object_index(root: Path, rel_path: str) -> None:
    """Remove a deleted markdown file from ``objects``, ``objects_fts``, and ``relations``."""
    if not db_path(root).is_file():
        return
    try:
        conn = connect(root)
        try:
            conn.execute("DELETE FROM objects WHERE path = ?", (rel_path,))
            conn.execute("DELETE FROM objects_fts WHERE path = ?", (rel_path,))
            try:
                conn.execute("DELETE FROM relations WHERE src_path = ?", (rel_path,))
            except sqlite3.OperationalError:
                pass  # relations table may not exist on older state.db schemas
            conn.commit()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        pass  # best-effort removal on older state.db


def query_relations(root: Path, obj_id: str) -> dict[str, list[dict]]:
    """Return outgoing and incoming relations for ``obj_id`` from ``state.db``."""
    if not db_path(root).is_file() or not obj_id:
        return {"outgoing": [], "incoming": []}
    conn = connect(root)
    try:
        ensure_migrations(conn)
        out_rows = conn.execute(
            "SELECT r.dst_id AS id, r.rel_type, o.type, o.title, o.path "
            "FROM relations r LEFT JOIN objects o ON o.id = r.dst_id "
            "WHERE r.src_id = ? ORDER BY r.rel_type, r.dst_id",
            (obj_id,),
        ).fetchall()
        in_rows = conn.execute(
            "SELECT r.src_id AS id, r.rel_type, o.type, o.title, o.path "
            "FROM relations r LEFT JOIN objects o ON o.id = r.src_id "
            "WHERE r.dst_id = ? ORDER BY r.rel_type, r.src_id",
            (obj_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        return {"outgoing": [], "incoming": []}
    finally:
        conn.close()
    return {
        "outgoing": [dict(r) for r in out_rows],
        "incoming": [dict(r) for r in in_rows],
    }


def reindex_objects(conn, root: Path, today: str | None = None) -> int:
    """Populate the unified ``objects``, ``objects_fts``, and ``relations`` tables."""
    today = today or date.today().isoformat()
    conn.execute("DELETE FROM objects")
    conn.execute("DELETE FROM objects_fts")
    conn.execute("DELETE FROM relations")
    count = 0
    for otype in objects.TYPE_DIRS:
        for path, meta, body in objects.iter_objects(root, otype):
            _upsert_object_conn(conn, root, otype, path, meta, body, today)
            count += 1
    return count


def index_new_factory(root: Path, name: str) -> None:
    """Index one newly scaffolded factory's prompts + evals without rebuilding the
    database. A full init_db drops the runs ledger and resets every factory's
    production prompt; this touches only the new factory's rows."""
    if not db_path(root).exists():
        init_db(root)
        return
    conn = connect(root)
    try:
        fdir = root / "factories" / name
        today = date.today().isoformat()
        pdir = fdir / "prompts"
        paths = _prompt_paths(pdir) if pdir.is_dir() else []
        if paths:
            latest = paths[-1]
            for prompt_path in paths:
                status = "production" if prompt_path == latest else "retired"
                conn.execute(
                    "INSERT OR REPLACE INTO prompt_versions (factory, version, status, path, created) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (name, prompt_path.stem, status,
                     prompt_path.relative_to(root).as_posix(), today))
        for eval_path in sorted((fdir / "evals").glob("*.json")):
            case = json.loads(eval_path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT OR REPLACE INTO evals (id, factory, title, input, pass_criteria, path) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (case["id"], name, case["title"], case["input"], case["pass_criteria"],
                 eval_path.relative_to(root).as_posix()))
        conn.commit()
    finally:
        conn.close()


def forget_factory(root: Path, name: str) -> None:
    """Remove one deleted factory's index rows (prompts, evals, runs). Leaves every
    other factory's rows and the rest of the runs ledger intact."""
    if not db_path(root).exists():
        return
    conn = connect(root)
    try:
        conn.execute("DELETE FROM prompt_versions WHERE factory = ?", (name,))
        conn.execute("DELETE FROM evals WHERE factory = ?", (name,))
        conn.execute("DELETE FROM runs WHERE factory = ?", (name,))
        conn.commit()
    finally:
        conn.close()


objects.register_index_hooks(upsert_object, delete_object_index)
