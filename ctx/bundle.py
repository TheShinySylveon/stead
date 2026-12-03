"""Budgeted two-tier context bundle builder (`stead context bundle`).

Assembles a bounded, provenance-tagged context slice for one contribution:
- Tier 1 (mandatory): the target spec, its repo conventions/notes, and any
  glossary document. Fails loudly with ``BundleOverflowError`` if mandatory
  material does not fit ``budget`` (never silently truncates mandatory context).
- Tier 2 (relevant): FTS5 + recency ranked related documents, decisions, and
  prior build records, filtered by visibility so private notes never leak into
  public/OSS bundles unless ``include_private=True``.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from ctx import graph, objects, search, semantic

DEFAULT_BUDGET = 12000
STALE_DAYS = 30

_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "where",
    "what", "which", "should", "must", "will", "have", "has", "had", "been",
    "were", "are", "was", "not", "but", "all", "any", "can", "could", "would",
    "also", "only", "more", "most", "some", "such", "than", "then", "them",
    "they", "their", "there", "these", "those", "your", "ours", "about", "after",
    "before", "between", "through", "during", "without", "within", "under",
    "over", "each", "other", "using", "used", "make", "made", "need", "needs",
    "spec", "plan", "acceptance", "criteria", "feature", "issue", "file", "files",
    "update", "add", "change", "changes", "test", "tests", "code", "repo",
})
_QUERY_TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]{2,}")


def _extract_query_terms(text: str, *, max_terms: int = 16) -> str:
    """Strip markdown punctuation and common stop words so FTS5 focuses on domain terms."""
    seen: set[str] = set()
    terms: list[str] = []
    for raw in _QUERY_TOKEN_RE.findall(text or ""):
        tok = raw.strip("._-").lower()
        if len(tok) < 2 or tok in _STOP_WORDS or tok.isdigit() or tok in seen:
            continue
        seen.add(tok)
        terms.append(tok)
        if len(terms) >= max_terms:
            break
    return " ".join(terms) if terms else (text or "")[:120]


def _recency_weight(updated_raw: object, *, today: date | None = None) -> float:
    """Return a [0.4, 1.3] recency multiplier favoring fresh objects over stale ones."""
    raw = str(updated_raw or "").strip()[:10]
    if not raw:
        return 0.85
    try:
        dt = date.fromisoformat(raw)
    except ValueError:
        return 0.85
    ref = today or date.today()
    age = max(0, (ref - dt).days)
    if age <= 7:
        return 1.3
    if age <= STALE_DAYS:
        return 1.0
    if age <= STALE_DAYS * 3:
        return 0.7
    return 0.45


def _is_stale(updated_raw: object, *, today: date | None = None) -> bool:
    raw = str(updated_raw or "").strip()[:10]
    if not raw:
        return False
    try:
        dt = date.fromisoformat(raw)
    except ValueError:
        return False
    ref = today or date.today()
    return (ref - dt).days > STALE_DAYS


class BundleError(Exception):
    pass


class BundleOverflowError(BundleError):
    pass


def _render_item(item: dict) -> str:
    stale_tag = " · **STALE**" if item.get("stale") else ""
    upd_tag = f" · updated: `{item['updated']}`" if item.get("updated") else ""
    return (
        f"## [{item['tier'].upper()}] {item['title']} ({item['type']})\n"
        f"- id: `{item['id']}` · path: `{item['path']}` · visibility: `{item['visibility']}`{upd_tag}{stale_tag} · why: {item['why']}\n\n"
        f"{item['text'].strip()}\n"
    )


_GRAPH_OBJECT_TYPES = ("document", "contribution", "meeting", "task", "project")


def _is_excluded_document(ometa: dict) -> bool:
    raw_tags = ometa.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    tag_set = {str(t).strip().lower() for t in raw_tags}
    if "build-record" in tag_set and str(ometa.get("outcome") or "").strip().lower() == "failed":
        return True
    if "rejection-memory" in tag_set or str(ometa.get("status") or "").strip().lower() == "rejected":
        return True
    return False


def _resolve_graph_object(root: Path, ref: str) -> tuple[str, Path, dict, str] | None:
    """Resolve a 1-hop neighbor reference by id, stem, slug, or exact title."""
    target = (ref or "").strip()
    if not target:
        return None
    for otype in _GRAPH_OBJECT_TYPES:
        found = objects.find(root, otype, target)
        if found is not None:
            return otype, found[0], found[1], found[2]
    target_l = target.lower()
    for otype in _GRAPH_OBJECT_TYPES:
        for path, meta, body in objects.iter_objects(root, otype):
            title = str(meta.get("title") or "").strip().lower()
            if title and title == target_l:
                return otype, path, meta, body
    return None


def _gather_one_hop_neighbors(
    root: Path,
    cid: str,
    cmeta: dict,
    cbody: str,
    *,
    allow_private: bool,
) -> set[str]:
    """Collect 1-hop neighbor IDs from frontmatter relations, wikilinks, and the relation graph."""
    raw_refs: list[str] = []
    for key in ("related", "drafted_from", "superseded_by"):
        val = cmeta.get(key)
        vals = val if isinstance(val, list) else ([val] if val else [])
        for item in vals:
            s = str(item or "").strip()
            if s:
                raw_refs.append(s)
    for wl in graph.extract_wikilinks(cbody):
        raw_refs.append(wl)
    try:
        trav = graph.traverse_relations(root, cid, depth=1, public_only=not allow_private)
    except (ValueError, PermissionError):
        trav = None
    if isinstance(trav, dict):
        for node in trav.get("nodes") or ():
            nid = str(node.get("id") or "").strip()
            ntype = str(node.get("type") or "").strip().lower()
            if not nid or nid == cid or int(node.get("depth") or 0) != 1:
                continue
            if ntype in ("repo", "actor"):
                continue
            raw_refs.append(nid)

    resolved_ids: set[str] = set()
    for ref in raw_refs:
        if ref == cid:
            continue
        hit = _resolve_graph_object(root, ref)
        if hit is not None:
            _otype, fpath, fmeta, _fbody = hit
            oid = str(fmeta.get("id") or fpath.stem)
            if oid and oid != cid:
                resolved_ids.add(oid)
        else:
            resolved_ids.add(ref)
    return resolved_ids


def assemble_bundle(root: Path, contribution_ref: str, *,
                    budget: int = DEFAULT_BUDGET,
                    include_private: bool = False,
                    embed_fn: semantic.EmbedFn | None = None) -> dict:
    """Build a budgeted, provenance-tagged context bundle for ``contribution_ref``."""
    if budget < 200:
        raise BundleError("budget must be at least 200 characters")
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise BundleError(f"contribution not found: {contribution_ref}")
    cpath, cmeta, cbody = found
    cid = str(cmeta.get("id") or cpath.stem)
    repo_id = str(cmeta.get("repo") or "").strip()
    repo_found = objects.find(root, "repo", repo_id) if repo_id else None

    mandatory: list[dict] = [{
        "id": cid,
        "type": "contribution",
        "title": str(cmeta.get("title") or cid),
        "path": cpath.relative_to(root).as_posix(),
        "visibility": str(cmeta.get("visibility") or "public"),
        "updated": str(cmeta.get("updated") or ""),
        "stale": _is_stale(cmeta.get("updated")),
        "tier": "mandatory",
        "why": "target contribution spec",
        "text": cbody or str(cmeta.get("title") or ""),
    }]

    repo_kind = "oss"
    if repo_found is not None:
        rpath, rmeta, rbody = repo_found
        repo_kind = str(rmeta.get("kind") or "oss").lower()
        repo_text = "\n".join(p for p in [str(rmeta.get("notes") or "").strip(), rbody.strip()] if p)
        if repo_text:
            mandatory.append({
                "id": str(rmeta.get("id") or rpath.stem),
                "type": "repo",
                "title": str(rmeta.get("title") or repo_id),
                "path": rpath.relative_to(root).as_posix(),
                "visibility": "public",
                "updated": str(rmeta.get("updated") or ""),
                "stale": _is_stale(rmeta.get("updated")),
                "tier": "mandatory",
                "why": "linked repository conventions and notes",
                "text": repo_text,
            })

    allow_private = bool(include_private) or repo_kind == "own"

    # Glossary documents linked to this repo are mandatory when present and visible.
    for dpath, dmeta, dbody in objects.iter_objects(root, "document"):
        tags = [str(t).lower() for t in (dmeta.get("tags") or [])]
        title_l = str(dmeta.get("title") or "").lower()
        if "glossary" not in tags and "glossary" not in title_l:
            continue
        if repo_id and str(dmeta.get("repo") or "").strip() not in ("", repo_id):
            continue
        vis = str(dmeta.get("visibility") or "private").lower()
        if vis != "public" and not allow_private:
            continue
        mandatory.append({
            "id": str(dmeta.get("id") or dpath.stem),
            "type": "document",
            "title": str(dmeta.get("title") or dpath.stem),
            "path": dpath.relative_to(root).as_posix(),
            "visibility": vis,
            "updated": str(dmeta.get("updated") or ""),
            "stale": _is_stale(dmeta.get("updated")),
            "tier": "mandatory",
            "why": "repository glossary",
            "text": dbody,
        })

    sep = "\n---\n\n"
    rendered_mandatory = [_render_item(item) for item in mandatory]
    mandatory_chars = len(sep.join(rendered_mandatory))
    if mandatory_chars > budget:
        raise BundleOverflowError(
            f"mandatory context ({mandatory_chars} chars) exceeds budget ({budget} chars). "
            "Raise --budget or trim the spec."
        )

    used_chars = mandatory_chars
    seen_ids = {item["id"] for item in mandatory}

    from ctx.drift import DEFAULT_DEAD_ENDS_MAX_CHARS, known_dead_ends

    sep_cost = len(sep) if rendered_mandatory else 0
    remaining_for_dead_ends = max(0, budget - used_chars - sep_cost)
    dead_end_info = known_dead_ends(
        root,
        repo_id,
        allow_private=allow_private,
        max_chars=min(DEFAULT_DEAD_ENDS_MAX_CHARS, remaining_for_dead_ends),
    )
    dead_end_block = dead_end_info["markdown"].strip()
    dead_end_items = dead_end_info["items"]
    if dead_end_block:
        used_chars += sep_cost + len(dead_end_block)
        for item in dead_end_items:
            seen_ids.add(item["id"])

    relevant: list[dict] = []
    rendered_relevant: list[str] = []

    graph_ids = _gather_one_hop_neighbors(root, cid, cmeta, cbody, allow_private=allow_private) - seen_ids
    query_text = _extract_query_terms(f"{cmeta.get('title') or ''} {cbody[:600]}")
    use_hybrid = bool(semantic.load_embeddings_config(root).get("enabled")) or embed_fn is not None
    if use_hybrid:
        hits = semantic.hybrid_search(
            root,
            query_text,
            repo=repo_id or None,
            limit=30,
            include_private=allow_private,
            boost_ids=graph_ids,
            embed_fn=embed_fn,
        )
    else:
        hits = search.fts_search(root, query_text, repo=repo_id or None, limit=30)

    today_ref = date.today()
    candidates: list[tuple[float, dict]] = []
    candidate_ids: set[str] = set()

    # High-priority Tier-2 candidates: visible 1-hop relation graph neighbors.
    for gid in sorted(graph_ids):
        if gid in seen_ids or gid in candidate_ids:
            continue
        resolved = _resolve_graph_object(root, gid)
        if resolved is None:
            continue
        otype, opath, ometa, obody = resolved
        oid = str(ometa.get("id") or opath.stem)
        if oid in seen_ids or oid in candidate_ids:
            continue
        default_vis = "public" if otype in ("repo", "contribution") else "private"
        vis = str(ometa.get("visibility") or default_vis).lower()
        if vis != "public" and not allow_private:
            continue
        if otype == "document" and _is_excluded_document(ometa):
            continue
        updated_val = str(ometa.get("updated") or "")
        stale = _is_stale(updated_val, today=today_ref)
        score = 2.0 * _recency_weight(updated_val, today=today_ref)
        item = {
            "id": oid,
            "type": otype,
            "title": str(ometa.get("title") or oid),
            "path": opath.relative_to(root).as_posix(),
            "visibility": vis,
            "updated": updated_val,
            "stale": stale,
            "tier": "relevant",
            "why": "1-hop relation graph link",
            "text": obody[:2000],
        }
        candidates.append((score, item))
        candidate_ids.add(oid)

    for rank_idx, hit in enumerate(hits):
        hid = str(hit.get("id") or "")
        if not hid or hid in seen_ids or hid in candidate_ids:
            continue
        vis = str(hit.get("visibility") or "private").lower()
        if vis != "public" and not allow_private:
            continue
        obj = objects.find(root, hit["type"], hid)
        if obj is None:
            continue
        opath, ometa, obody = obj
        if hit["type"] == "document" and _is_excluded_document(ometa):
            continue
        updated_val = str(ometa.get("updated") or "")
        stale = _is_stale(updated_val, today=today_ref)
        base_score = 1.0 / (1.0 + 0.15 * rank_idx)
        score = base_score * _recency_weight(updated_val, today=today_ref)
        if use_hybrid:
            matched_sec = str(hit.get("matched_section") or "").strip()
            sec_tag = f"§ {matched_sec}, " if matched_sec else ""
            why = f"hybrid+recency match ({sec_tag}updated {updated_val or 'unknown'})"
        else:
            why = f"FTS5+recency match (updated {updated_val or 'unknown'})"
        item = {
            "id": hid,
            "type": hit["type"],
            "title": str(ometa.get("title") or hid),
            "path": opath.relative_to(root).as_posix(),
            "visibility": vis,
            "updated": updated_val,
            "stale": stale,
            "tier": "relevant",
            "why": why,
            "text": obody[:2000],
        }
        candidates.append((score, item))
        candidate_ids.add(hid)

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    for _score, item in candidates:
        hid = item["id"]
        if hid in seen_ids:
            continue
        rendered = _render_item(item)
        added_len = len(rendered) + (len(sep) if (rendered_mandatory or dead_end_block or rendered_relevant) else 0)
        if used_chars + added_len > budget:
            continue
        seen_ids.add(hid)
        relevant.append(item)
        rendered_relevant.append(rendered)
        used_chars += added_len

    all_items = [
        {
            "id": item["id"],
            "type": item["type"],
            "title": item["title"],
            "path": item["path"],
            "visibility": item["visibility"],
            "updated": item.get("updated", ""),
            "stale": bool(item.get("stale", False)),
            "tier": item["tier"],
            "why": item["why"],
            "chars": len(chunk),
        }
        for item, chunk in zip(mandatory + relevant, rendered_mandatory + rendered_relevant, strict=False)
    ]
    dead_end_meta_items = [
        {
            "id": item["id"],
            "type": item["type"],
            "title": item["title"],
            "path": item["path"],
            "visibility": item["visibility"],
            "updated": item.get("updated", ""),
            "stale": False,
            "tier": item["tier"],
            "why": item["why"],
            "chars": len(dead_end_block),
        }
        for item in dead_end_items
    ]
    rendered_parts = list(rendered_mandatory)
    if dead_end_block:
        rendered_parts.append(dead_end_block)
    rendered_parts.extend(rendered_relevant)
    markdown = sep.join(rendered_parts)
    used_chars = len(markdown)
    return {
        "ok": True,
        "contribution": cid,
        "repo": repo_id,
        "budget": budget,
        "used_chars": used_chars,
        "mandatory_count": len(mandatory),
        "relevant_count": len(relevant),
        "dead_ends": len(dead_end_items),
        "items": all_items + dead_end_meta_items,
        "markdown": markdown,
    }
