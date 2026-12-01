"""Read/write navigation of context/ markdown objects (files = source of truth)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Iterator

from ctx import frontmatter

TYPE_DIRS = {
    "project": "projects",
    "task": "tasks",
    "document": "documents",
    "meeting": "meetings",
    "repo": "repos",
    "contribution": "contributions",
    "actor": "actors",
}


def iter_objects(root: Path, otype: str) -> Iterator[tuple[Path, dict, str]]:
    """Yield (path, meta, body) for every object of a type, sorted by filename."""
    folder = root / "context" / TYPE_DIRS[otype]
    if not folder.is_dir():
        return
    for path in sorted(folder.glob("*.md")):
        meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        yield path, meta, body


def find(root: Path, otype: str, ref: str) -> tuple[Path, dict, str] | None:
    """Resolve an object by full id, filename stem, or slug (id minus type)."""
    candidates = {ref, f"{otype}-{ref}"}
    for path, meta, body in iter_objects(root, otype):
        if meta.get("id") in candidates or path.stem == ref:
            return path, meta, body
    return None


def linked(root: Path, otype: str, project_id: str) -> list[tuple[Path, dict, str]]:
    """All objects of a type whose frontmatter relates them to project_id."""
    out = []
    for path, meta, body in iter_objects(root, otype):
        proj = meta.get("project")
        projects = proj if isinstance(proj, list) else [proj]
        if project_id in projects:
            out.append((path, meta, body))
    return out


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text via a same-directory temp file + ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_object(root: Path, otype: str, path: Path, meta: dict, body: str) -> None:
    """Atomically write a markdown object and update the incremental SQLite/FTS5 index."""
    atomic_write_text(path, frontmatter.dumps(meta, body))
    from ctx import db
    db.upsert_object(root, otype, path, meta, body)


def remove_object(root: Path, path: Path) -> None:
    """Delete a markdown object and remove its row from the SQLite/FTS5/relations index."""
    rel = path.relative_to(root).as_posix()
    path.unlink(missing_ok=True)
    from ctx import db
    db.delete_object_index(root, rel)
