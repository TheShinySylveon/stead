"""Read-only search over markdown context objects.

`stead context search` scans the files under `context/` and reports matches in
titles or bodies. It never writes to the store, calls a model, or touches the
network.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from ctx import db, frontmatter, objects

SNIPPET_RADIUS = 40
SNIPPET_MAX = 100


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _snippet(text: str, query: str) -> str:
    """A one-line snippet centered on the first case-insensitive match."""
    q = query.lower()
    idx = text.lower().find(q)
    if idx < 0:
        return ""
    line_start = text.rfind("\n", 0, idx) + 1
    line_end = text.find("\n", idx)
    if line_end == -1:
        line_end = len(text)
    line = _one_line(text[line_start:line_end])
    if len(line) <= SNIPPET_MAX:
        return line
    cidx = line.lower().find(q)
    start = max(0, cidx - SNIPPET_RADIUS)
    end = min(len(line), cidx + len(query) + SNIPPET_RADIUS)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(line) else ""
    return prefix + line[start:end] + suffix


def _repo_refs(meta: dict, body: str) -> set[str]:
    """Repo references: the `repo` frontmatter field and `repo:` tags.

    Only those two. A body line or another field that merely mentions
    `repo:` is prose, not a relation, and does not put an object in a repo."""
    refs: set[str] = set()
    value = meta.get("repo")
    if isinstance(value, list):
        refs.update(str(v).strip() for v in value if v is not None)
    elif value is not None:
        refs.add(str(value).strip())
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    for tag in tags:
        text = str(tag).strip()
        if text.lower().startswith("repo:"):
            refs.add(text[len("repo:"):].strip())
    return {r for r in refs if r}


def search(root: Path, query: str, repo: str | None = None) -> list[dict]:
    """Case-insensitive search across all context objects.

    With `repo`, only the named repository object and objects that reference it
    via a `repo` field or `repo:` tag are considered.
    """
    if not query.strip():
        raise ValueError("query must not be empty")
    repo_id: str | None = None
    if repo:
        found = objects.find(root, "repo", repo)
        if found is None:
            raise ValueError(f"repo not found: {repo!r}")
        repo_id = found[1]["id"]

    results: list[dict] = []
    seen_paths: set[str] = set()
    # Prefer BM25-ranked FTS5 results when state.db is initialized, then merge any
    # exact-substring matches missed by FTS5 tokenization (e.g. URLs, punctuation).
    if db.db_path(root).is_file():
        fts_hits = fts_search(root, query, repo=repo_id, limit=50)
        q_lower = query.lower()
        for hit in fts_hits:
            rel_p = str(hit.get("path") or "")
            full = root / rel_p
            if not rel_p or not full.is_file():
                continue
            try:
                meta, body = frontmatter.parse(full.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            title = str(meta.get("title", ""))
            if q_lower in title.lower():
                snippet = _snippet(title, query)
            elif q_lower in body.lower():
                snippet = _snippet(body, query)
            else:
                # FTS5 matched individual tokens across title/body; show a clean excerpt.
                snippet = (title or body.strip().splitlines()[0] if body.strip() else title)[:160]
            if snippet:
                seen_paths.add(rel_p)
                results.append({
                    "id": str(meta.get("id", full.stem)),
                    "type": str(hit.get("type") or ""),
                    "path": rel_p,
                    "snippet": snippet,
                })

    extra: list[dict] = []
    for otype in objects.TYPE_DIRS:
        for path, meta, body in objects.iter_objects(root, otype):
            rel_p = path.relative_to(root).as_posix()
            if rel_p in seen_paths:
                continue
            if repo:
                if otype == "repo":
                    if meta.get("id") != repo_id:
                        continue
                else:
                    refs = _repo_refs(meta, body)
                    if repo_id not in refs and repo not in refs:
                        continue
            title = str(meta.get("title", ""))
            snippet = ""
            if query.lower() in title.lower():
                snippet = _snippet(title, query)
            elif query.lower() in body.lower():
                snippet = _snippet(body, query)
            if snippet:
                extra.append({
                    "id": str(meta.get("id", path.stem)),
                    "type": otype,
                    "path": rel_p,
                    "snippet": snippet,
                })
    extra.sort(key=lambda r: r["path"])
    return results + extra


_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _fallback_token_search(root: Path, tokens: list[str], *,
                           repo: str | None = None, limit: int = 20) -> list[dict]:
    """Token-based markdown scan preserving visibility when FTS5 is unavailable."""
    lowered = [t.lower() for t in tokens[:12]]
    scored: list[tuple[int, str, dict]] = []
    for otype in objects.TYPE_DIRS:
        default_vis = "public" if otype in ("repo", "contribution") else "private"
        for path, meta, body in objects.iter_objects(root, otype):
            if repo:
                if otype == "repo":
                    if meta.get("id") != repo:
                        continue
                else:
                    if repo not in _repo_refs(meta, body):
                        continue
            hay = f"{meta.get('title') or ''}\n{body}".lower()
            hits = sum(1 for tok in lowered if tok in hay)
            if not hits:
                continue
            oid = str(meta.get("id") or path.stem)
            vis = str(meta.get("visibility") or default_vis).strip().lower()
            updated = str(meta.get("updated") or "")
            scored.append((hits, updated, {
                "id": oid,
                "type": otype,
                "title": str(meta.get("title") or oid),
                "path": path.relative_to(root).as_posix(),
                "visibility": vis,
                "updated": updated,
                "rank": float(-hits),
            }))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:max(1, int(limit))]]


def fts_search(root: Path, query: str, *, repo: str | None = None,
               limit: int = 20) -> list[dict]:
    """BM25-ranked FTS5 search over ``state.db`` ``objects_fts``.

    Applies the ``repo`` filter inside SQL before ``LIMIT`` so other repos
    cannot crowd out matches. Falls back to token scanning (preserving
    visibility) if ``state.db`` or ``objects_fts`` is unavailable.
    """
    tokens = _FTS_TOKEN_RE.findall(query or "")
    if not tokens:
        return []
    if not db.db_path(root).is_file():
        return _fallback_token_search(root, tokens, repo=repo, limit=limit)
    match_expr = " OR ".join(f'"{tok}"' for tok in tokens[:12])
    lim = max(1, int(limit))
    conn = db.connect(root)
    try:
        if repo:
            escaped_repo = repo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = conn.execute(
                "SELECT f.id, f.type, f.title, f.path, f.repo, o.visibility, o.updated, "
                "bm25(objects_fts) AS rank "
                "FROM objects_fts f "
                "LEFT JOIN objects o ON o.path = f.path "
                "WHERE objects_fts MATCH ? "
                "AND ((f.type = 'repo' AND f.id = ?) "
                "     OR (f.type != 'repo' AND (',' || f.repo || ',') LIKE ? ESCAPE '\\')) "
                "ORDER BY rank ASC LIMIT ?",
                (match_expr, repo, f"%,{escaped_repo},%", lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT f.id, f.type, f.title, f.path, f.repo, o.visibility, o.updated, "
                "bm25(objects_fts) AS rank "
                "FROM objects_fts f "
                "LEFT JOIN objects o ON o.path = f.path "
                "WHERE objects_fts MATCH ? "
                "ORDER BY rank ASC LIMIT ?",
                (match_expr, lim),
            ).fetchall()
    except sqlite3.Error:
        return _fallback_token_search(root, tokens, repo=repo, limit=limit)
    finally:
        conn.close()
    return [
        {
            "id": str(row["id"]),
            "type": str(row["type"]),
            "title": str(row["title"]),
            "path": str(row["path"]),
            "visibility": str(row["visibility"] or "private"),
            "updated": str(row["updated"] or ""),
            "rank": float(row["rank"]),
        }
        for row in rows
    ]


def render(results: list[dict], query: str) -> str:
    if not results:
        return f"no matches for {query}"
    lines = [f"matches for {query}:"]
    for r in results:
        lines.append(r["path"])
        lines.append(f"  {r['snippet']}")
    lines.append(f"({len(results)} object{'s' if len(results) != 1 else ''})")
    return "\n".join(lines)
