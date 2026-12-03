"""Cross-repo relation graph traversal and repo-federated context queries.

Reads from SQLite ``relations`` + ``objects`` tables when ``state.db`` exists,
with an automatic markdown fallback so queries work even before ``stead init``.
Strictly read-only and stdlib-only.
"""

from __future__ import annotations

import re
import sqlite3
from collections import deque
from pathlib import Path

from ctx import db, objects, search as search_mod, stead_publish

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")


def extract_wikilinks(body: str) -> list[str]:
    """Extract Obsidian-style [[target]] or [[target|Label]] references from markdown."""
    out: list[str] = []
    seen: set[str] = set()
    for m in _WIKILINK_RE.finditer(body or ""):
        target = m.group(1).strip()
        if target and target not in seen:
            seen.add(target)
            out.append(target)
    return out


def _repo_refs_from_meta(meta: dict) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    raw = meta.get("repo")
    vals = raw if isinstance(raw, list) else ([raw] if raw else [])
    for v in vals:
        s = str(v or "").strip()
        if s and s not in seen:
            seen.add(s)
            refs.append(s)
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    for tag in tags:
        t = str(tag or "").strip()
        if t.lower().startswith("repo:") and len(t) > 5:
            rid = t[5:].strip()
            if rid and rid not in seen:
                seen.add(rid)
                refs.append(rid)
    return refs


def _normalize_repo_ids(root: Path, repos: list[str] | str | None) -> list[str]:
    if not repos:
        return []
    raw_items = repos.split(",") if isinstance(repos, str) else list(repos)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        val = str(item or "").strip()
        if not val:
            continue
        found = objects.find(root, "repo", val)
        rid = str(found[1].get("id") or val) if found else val
        if rid not in seen:
            seen.add(rid)
            out.append(rid)
    return out


def _load_markdown_graph(root: Path) -> tuple[dict[str, dict], list[tuple[str, str, str]]]:
    nodes: dict[str, dict] = {}
    edges: list[tuple[str, str, str]] = []
    raw_wikilinks: list[tuple[str, str]] = []
    lookup: dict[str, str] = {}
    for otype in objects.TYPE_DIRS:
        for path, meta, body in objects.iter_objects(root, otype):
            oid = str(meta.get("id") or path.stem).strip()
            if not oid:
                continue
            rel = path.relative_to(root).as_posix()
            repo_refs = _repo_refs_from_meta(meta)
            title = str(meta.get("title") or path.stem)
            nodes[oid] = {
                "id": oid,
                "type": otype,
                "title": title,
                "repo": oid if otype == "repo" else (repo_refs[0] if repo_refs else ""),
                "repos": [oid] if otype == "repo" else repo_refs,
                "project": str(meta.get("project") or ""),
                "visibility": str(meta.get("visibility") or ("public" if otype in ("repo", "contribution") else "private")),
                "path": rel,
            }
            lookup[oid.lower()] = oid
            lookup[path.stem.lower()] = oid
            lookup[title.lower()] = oid
            for rel_type in ("project", "repo", "contribution", "related", "drafted_from", "superseded_by", "depends_on", "parent_spec"):
                val = meta.get(rel_type)
                targets = val if isinstance(val, list) else ([val] if val else [])
                for dst in targets:
                    dst_id = str(dst or "").strip()
                    if dst_id:
                        edges.append((oid, dst_id, rel_type))
            for r in repo_refs:
                if (oid, r, "repo") not in edges:
                    edges.append((oid, r, "repo"))
            for wl in extract_wikilinks(body):
                raw_wikilinks.append((oid, wl))
    for src, target in raw_wikilinks:
        resolved = lookup.get(target.lower()) or target
        if resolved != src and (src, resolved, "wikilink") not in edges:
            edges.append((src, resolved, "wikilink"))
    return nodes, edges


def _load_db_graph(root: Path) -> tuple[dict[str, dict], list[tuple[str, str, str]]] | None:
    if not db.db_path(root).is_file():
        return None
    conn = db.connect(root)
    try:
        db.ensure_migrations(conn)
        obj_rows = conn.execute(
            "SELECT id, type, title, repo, project, visibility, path, body FROM objects"
        ).fetchall()
        rel_rows = conn.execute(
            "SELECT src_id, dst_id, rel_type FROM relations"
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not obj_rows:
        return None
    nodes: dict[str, dict] = {}
    lookup: dict[str, str] = {}
    raw_wikilinks: list[tuple[str, str]] = []
    for row in obj_rows:
        oid = str(row["id"] or "")
        otype = str(row["type"] or "")
        title = str(row["title"] or oid)
        rel_path = str(row["path"] or "")
        repo_csv = str(row["repo"] or "")
        repo_list = [r.strip() for r in repo_csv.split(",") if r.strip()]
        if otype == "repo" and oid not in repo_list:
            repo_list = [oid]
        nodes[oid] = {
            "id": oid,
            "type": otype,
            "title": title,
            "repo": repo_list[0] if repo_list else "",
            "repos": repo_list,
            "project": str(row["project"] or ""),
            "visibility": str(row["visibility"] or "private"),
            "path": rel_path,
        }
        if oid:
            lookup[oid.lower()] = oid
        if rel_path:
            lookup[Path(rel_path).stem.lower()] = oid
        if title:
            lookup[title.lower()] = oid
        for wl in extract_wikilinks(str(row["body"] or "")):
            raw_wikilinks.append((oid, wl))
    edges = [
        (str(r["src_id"]), str(r["dst_id"]), str(r["rel_type"]))
        for r in rel_rows
    ]
    edge_set = set(edges)
    for src, target in raw_wikilinks:
        resolved = lookup.get(target.lower()) or target
        edge = (src, resolved, "wikilink")
        if resolved != src and edge not in edge_set:
            edge_set.add(edge)
            edges.append(edge)
    return nodes, edges


def _node_allowed(node: dict | None, *, allowed_repos: set[str] | None, public_only: bool) -> bool:
    if node is None:
        return True
    if public_only and str(node.get("visibility") or "private").lower() != "public":
        return False
    if allowed_repos is None:
        return True
    if node.get("type") == "repo":
        return str(node.get("id") or "") in allowed_repos
    if node.get("type") == "actor":
        return True
    repos = set(node.get("repos") or ())
    if repos:
        return bool(repos & allowed_repos)
    return str(node.get("visibility") or "private").lower() == "public"


def traverse_relations(
    root: Path,
    object_id: str,
    *,
    depth: int = 2,
    allowed_repos: set[str] | None = None,
    public_only: bool = False,
) -> dict:
    """Traverse incoming and outgoing relations up to ``depth`` hops from ``object_id``."""
    ref = (object_id or "").strip()
    if not ref:
        raise ValueError("object id is required")
    max_depth = max(1, min(int(depth or 2), 5))
    loaded = _load_db_graph(root)
    if loaded is None:
        nodes_map, all_edges = _load_markdown_graph(root)
    else:
        nodes_map, all_edges = loaded

    # Allow resolving by slug/stem if exact ID is not present.
    start_id = ref
    if start_id not in nodes_map:
        for otype in objects.TYPE_DIRS:
            found = objects.find(root, otype, ref)
            if found is not None:
                start_id = str(found[1].get("id") or found[0].stem)
                break
    if start_id not in nodes_map:
        raise ValueError(f"object not found: {object_id}")

    if not _node_allowed(nodes_map.get(start_id), allowed_repos=allowed_repos, public_only=public_only):
        raise PermissionError("access denied for this object")

    adj: dict[str, list[tuple[str, str, str]]] = {}
    for src, dst, rtype in all_edges:
        adj.setdefault(src, []).append((src, dst, rtype))
        adj.setdefault(dst, []).append((src, dst, rtype))

    visited: dict[str, int] = {start_id: 0}
    queue: deque[tuple[str, int]] = deque([(start_id, 0)])
    kept_edges: list[dict] = []
    seen_edges: set[tuple[str, str, str]] = set()

    while queue:
        cur, dist = queue.popleft()
        if dist >= max_depth:
            continue
        for src, dst, rtype in adj.get(cur, ()):
            nxt = dst if src == cur else src
            nxt_node = nodes_map.get(nxt)
            if not _node_allowed(nxt_node, allowed_repos=allowed_repos, public_only=public_only):
                continue
            key = (src, dst, rtype)
            if key not in seen_edges:
                seen_edges.add(key)
                kept_edges.append({"src": src, "dst": dst, "rel_type": rtype})
            if nxt not in visited:
                visited[nxt] = dist + 1
                queue.append((nxt, dist + 1))

    out_nodes: list[dict] = []
    repos_spanned: set[str] = set()
    for nid, dist in sorted(visited.items(), key=lambda kv: (kv[1], kv[0])):
        meta = nodes_map.get(nid)
        if meta:
            entry = {
                "id": meta["id"],
                "type": meta["type"],
                "title": meta["title"],
                "repo": meta["repo"],
                "project": meta["project"],
                "path": meta["path"],
                "depth": dist,
            }
            for r in meta.get("repos") or ():
                repos_spanned.add(r)
        else:
            entry = {
                "id": nid,
                "type": "unknown",
                "title": nid,
                "repo": "",
                "project": "",
                "path": "",
                "depth": dist,
            }
        out_nodes.append(entry)

    sorted_repos = sorted(repos_spanned)
    return {
        "ok": True,
        "root_id": start_id,
        "depth": max_depth,
        "nodes": out_nodes,
        "edges": kept_edges,
        "repos_spanned": sorted_repos,
        "cross_repo": len(sorted_repos) > 1,
    }


def federated_search(
    root: Path,
    query: str,
    repos: list[str] | str | None = None,
    *,
    limit: int = 50,
    public_only: bool = False,
    include_mounts: bool = False,
) -> list[dict]:
    """Search across one or multiple repositories, deduplicated by path."""
    from ctx import semantic

    repo_ids = _normalize_repo_ids(root, repos)
    lim = max(1, int(limit or 50))
    hits: list[dict] = []
    seen: set[str] = set()
    use_hybrid = bool(semantic.load_embeddings_config(root).get("enabled"))
    if use_hybrid:
        if not repo_ids:
            raw_hits = semantic.hybrid_search(
                root, query, repo=None, limit=lim * 2 if public_only else lim,
                include_private=not public_only,
            )
        else:
            merged_by_path: dict[str, dict] = {}
            for rid in repo_ids:
                try:
                    part = semantic.hybrid_search(
                        root, query, repo=rid, limit=lim * 2 if public_only else lim,
                        include_private=not public_only,
                    )
                except ValueError:
                    continue
                for item in part:
                    p = str(item.get("path") or "")
                    if not p:
                        continue
                    prev = merged_by_path.get(p)
                    if prev is None or float(item.get("hybrid_score") or 0.0) > float(prev.get("hybrid_score") or 0.0):
                        merged_by_path[p] = item
            raw_hits = sorted(
                merged_by_path.values(),
                key=lambda r: (float(r.get("hybrid_score") or 0.0), float(r.get("semantic_score") or 0.0)),
                reverse=True,
            )
    elif not repo_ids:
        raw_hits = search_mod.search(root, query, repo=None)
    else:
        raw_hits = []
        for rid in repo_ids:
            try:
                raw_hits.extend(search_mod.search(root, query, repo=rid))
            except ValueError:
                continue
    for h in raw_hits:
        p = str(h.get("path") or "")
        if p in seen:
            continue
        if public_only:
            otype = str(h.get("type") or "")
            oid = str(h.get("id") or "")
            found = objects.find(root, otype, oid) if otype in objects.TYPE_DIRS else None
            vis = str((found[1].get("visibility") if found else "") or (
                "public" if otype in ("repo", "contribution") else "private"
            )).lower()
            if vis != "public":
                continue
        seen.add(p)
        hits.append(h)
        if len(hits) >= lim:
            return hits
    if include_mounts:
        from ctx import federation
        for mh in federation.search_mounts(root, query, repos=repo_ids or None, limit=lim):
            p = str(mh.get("path") or "")
            if p in seen:
                continue
            seen.add(p)
            hits.append(mh)
            if len(hits) >= lim:
                break
    return hits


def federated_timeline(
    root: Path,
    *,
    since: str = "",
    repos: list[str] | str | None = None,
    kind: str = "",
    limit: int = 50,
    public_only: bool = False,
    include_mounts: bool = False,
) -> list[dict]:
    """Chronological timeline across one or multiple repositories, newest first."""
    repo_ids = _normalize_repo_ids(root, repos)
    lim = max(1, int(limit or 50))
    if not repo_ids:
        entries = stead_publish.timeline(root, since=since, repo="", kind=kind, limit=lim * 2 if public_only else lim)
    else:
        merged: list[dict] = []
        seen: set[tuple[str, str, str]] = set()
        for rid in repo_ids:
            part = stead_publish.timeline(root, since=since, repo=rid, kind=kind, limit=lim)
            for item in part:
                when = str(item.get("when") or item.get("ts") or "")
                kind_key = str(item.get("type") or item.get("kind") or "")
                key = (when, kind_key, str(item.get("id") or item.get("path") or ""))
                if key not in seen:
                    seen.add(key)
                    merged.append(item)
        merged.sort(key=lambda e: str(e.get("when") or e.get("ts") or ""), reverse=True)
        entries = merged
    if public_only:
        entries = [
            e for e in entries
            if str(e.get("visibility") or (
                "public" if (e.get("type") or e.get("kind")) in ("repo", "contribution") else "private"
            )).lower() == "public"
        ]
    if include_mounts:
        from ctx import federation
        mount_entries = federation.timeline_mounts(
            root, since=since, repos=repo_ids or None, kind=kind, limit=lim,
        )
        seen_all: set[tuple[str, str, str]] = set()
        combined: list[dict] = []
        for item in entries + mount_entries:
            when = str(item.get("when") or item.get("ts") or "")
            kind_key = str(item.get("type") or item.get("kind") or "")
            key = (when, kind_key, str(item.get("id") or item.get("path") or ""))
            if key in seen_all:
                continue
            seen_all.add(key)
            combined.append(item)
        combined.sort(key=lambda e: str(e.get("when") or e.get("ts") or ""), reverse=True)
        entries = combined
    return entries[:lim]
