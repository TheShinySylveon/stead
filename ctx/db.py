"""SQLite operational state. state.db is rebuildable; markdown is truth.

Stdlib sqlite3 only. `init_db` drops/recreates tables from schema.sql, seeds
the production prompt version, re-indexes task files, and loads eval JSON.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from ctx import objects

PKG_DIR = Path(__file__).resolve().parent
FIRST_FACTORY = "weekly-contribution-digest"
LEGACY_FACTORY = "weekly-project-status"


def db_path(root: Path) -> Path:
    return root / "state.db"


def connect(root: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(root), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass  # read-only or unsupported filesystem: fall back to default journal mode
    return conn


def require_db(root: Path) -> None:
    if not db_path(root).exists():
        raise SystemExit("state.db not found — run `python -m stead init` first.")


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_body_fallback(path: Path) -> str:
    try:
        from ctx import frontmatter
        _, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        return body
    except (OSError, ValueError):
        return ""


def index_repo(conn: sqlite3.Connection, root: Path, path: Path, meta: dict,
               today: str, body: str | None = None) -> None:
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
    resolved_body = _read_body_fallback(path) if body is None else body
    _upsert_object_conn(conn, root, "repo", path, meta, resolved_body, today)


def index_contribution(conn: sqlite3.Connection, root: Path, path: Path, meta: dict,
                       today: str, body: str | None = None) -> None:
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
    resolved_body = _read_body_fallback(path) if body is None else body
    _upsert_object_conn(conn, root, "contribution", path, meta, resolved_body, today)


def reindex_github(conn: sqlite3.Connection, root: Path) -> dict[str, int]:
    """Re-index repos + contributions from markdown (source of truth)."""
    today = date.today().isoformat()
    n_repos = n_contribs = 0
    for path, meta, body in objects.iter_objects(root, "repo"):
        index_repo(conn, root, path, meta, today, body)
        n_repos += 1
    for path, meta, body in objects.iter_objects(root, "contribution"):
        index_contribution(conn, root, path, meta, today, body)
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
            # Ensure unified objects + FTS5 tables exist when preserving an older state.db.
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
            conn.execute("DELETE FROM objects")
            conn.execute("DELETE FROM objects_fts")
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
        gh_counts = reindex_github(conn, root)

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


def _upsert_object_conn(conn: sqlite3.Connection, root: Path, otype: str,
                        path: Path, meta: dict, body: str, today: str) -> None:
    """Upsert one object row into ``objects`` and ``objects_fts`` on an open connection."""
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
    except sqlite3.Error:
        pass  # older state.db without objects_fts; rebuilt on next `stead init`


def upsert_object(root: Path, otype: str, path: Path, meta: dict, body: str) -> None:
    """Incrementally update ``objects`` and ``objects_fts`` for one markdown file."""
    if not db_path(root).is_file():
        return
    today = date.today().isoformat()
    try:
        conn = connect(root)
        try:
            _upsert_object_conn(conn, root, otype, path, meta, body, today)
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass  # older state.db without objects_fts; rebuilt on next `stead init`


def delete_object_index(root: Path, rel_path: str) -> None:
    """Remove a deleted markdown file from ``objects`` and ``objects_fts``."""
    if not db_path(root).is_file():
        return
    try:
        conn = connect(root)
        try:
            conn.execute("DELETE FROM objects WHERE path = ?", (rel_path,))
            conn.execute("DELETE FROM objects_fts WHERE path = ?", (rel_path,))
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass  # best-effort removal on older state.db without objects_fts


def reindex_objects(conn, root: Path, today: str | None = None) -> int:
    """Populate the unified ``objects`` and ``objects_fts`` tables from markdown."""
    today = today or date.today().isoformat()
    conn.execute("DELETE FROM objects")
    conn.execute("DELETE FROM objects_fts")
    count = 0
    for otype in objects.TYPE_DIRS:
        default_vis = "public" if otype in ("repo", "contribution") else "private"
        for path, meta, body in objects.iter_objects(root, otype):
            oid = str(meta.get("id") or path.stem)
            title = str(meta.get("title") or oid)
            repo_str = _repo_refs_str(meta)
            proj_str = str(meta.get("project") or "").strip()
            vis = str(meta.get("visibility") or default_vis).strip().lower()
            status = str(meta.get("status") or meta.get("state") or "").strip()
            updated = str(meta.get("updated") or today).strip()
            rel = path.relative_to(root).as_posix()
            conn.execute(
                "INSERT OR REPLACE INTO objects "
                "(id, type, title, repo, project, visibility, status, updated, path, body) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (oid, otype, title, repo_str, proj_str, vis, status, updated, rel, body),
            )
            conn.execute(
                "INSERT INTO objects_fts (id, type, title, body, repo, project, path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (oid, otype, title, body, repo_str, proj_str, rel),
            )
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
