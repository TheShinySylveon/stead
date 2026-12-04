"""Deterministic context-drift linter and rejection-memory helpers.

Zero-LLM, zero-network checks for:
- Dead repo file citations (``dead-path``)
- Dead Python symbol citations (``dead-symbol``)
- Broken or circular document supersession chains (``supersession``)

Plus private ``rejection-memory`` document creation and retrieval so
rejected specs and factory runs are never silently re-proposed.
"""

from __future__ import annotations

import ast
import importlib
import re
from datetime import date
from pathlib import Path

from ctx import frontmatter, objects, repo_map, safety

_BACKTICK_REL_PATH_RE = re.compile(
    r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]+)`"
)
_FILE_SYMBOL_RE = re.compile(
    r"`?([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.py):([A-Za-z_][A-Za-z0-9_]*)`?"
)
_NON_PY_FILE_SYMBOL_RE = re.compile(
    r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.(?:tsx?|m?js|go|rs)):([A-Za-z_][A-Za-z0-9_]*)`"
)
_DOTTED_SYMBOL_RE = re.compile(
    r"`([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)(?:\(\))?`"
)
_FACTORY_RUNS_RE = re.compile(r"^factories/[^/]+/runs/")
_REASON_HEADING_RE = re.compile(r"^##\s+reason\s*$", re.IGNORECASE | re.MULTILINE)
_NEXT_H2_RE = re.compile(r"^##\s+", re.MULTILINE)

DOCUMENT_STATUSES = {"active", "draft", "superseded", "rejected"}
DEAD_ENDS_HEADER = "## Known Dead Ends (Do Not Re-Propose)"
DEFAULT_DEAD_ENDS_MAX_CHARS = 1500


def _repo_values(meta: dict) -> list[str]:
    vals: list[str] = []
    raw = meta.get("repo")
    items = raw if isinstance(raw, list) else ([raw] if raw is not None else [])
    for item in items:
        s = str(item).strip()
        if s and s not in vals:
            vals.append(s)
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    for tag in tags:
        text = str(tag).strip()
        if text.lower().startswith("repo:"):
            s = text[len("repo:"):].strip()
            if s and s not in vals:
                vals.append(s)
    return vals


def _doc_matches_repo(meta: dict, repo_id: str) -> bool:
    if not repo_id:
        return True
    slug = repo_id.removeprefix("repo-")
    for val in _repo_values(meta):
        if val == repo_id or val == slug or f"repo-{val}" == repo_id:
            return True
    return False


def _should_skip_cited_path(cited: str) -> bool:
    low = cited.lower()
    if "example" in low:
        return True
    if "<" in cited or "*" in cited or "..." in cited or "://" in cited:
        return True
    if cited.startswith("examples/") or "/examples/" in cited:
        return True
    if cited.startswith(".stead/"):
        return True
    if _FACTORY_RUNS_RE.match(cited):
        return True
    return False


def _extract_assign_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Tuple | ast.List):
        names: list[str] = []
        for elt in target.elts:
            names.extend(_extract_assign_names(elt))
        return names
    return []


def _module_symbols(code_dir: Path) -> dict[str, set[str]]:
    """Return top-level functions, classes, and constants per .py path in ``code_dir``."""
    spec = importlib.import_module("ctx.spec")

    out: dict[str, set[str]] = {
        rel: set(names) for rel, names in spec.symbol_map(code_dir).items()
    }
    for py_path in sorted(code_dir.rglob("*.py")):
        try:
            rel = py_path.relative_to(code_dir)
        except ValueError:
            continue
        if any(
            part.startswith(".")
            or part in {"node_modules", "venv", ".venv", "__pycache__", "dist", "build", "target"}
            for part in rel.parts
        ):
            continue
        rel_posix = rel.as_posix()
        syms = out.setdefault(rel_posix, set())
        try:
            tree = ast.parse(py_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                syms.add(node.name)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    syms.update(_extract_assign_names(tgt))
            elif isinstance(node, ast.AnnAssign):
                syms.update(_extract_assign_names(node.target))
    return out


def _scan_repo_citations(
    code_dir: Path,
    repo_id: str,
    sources: list[tuple[str, str]],
) -> list[dict]:
    findings: list[dict] = []
    mod_syms = _module_symbols(code_dir)
    code_root = code_dir.resolve()
    non_py_syms: dict[str, set[str]] = {}
    seen_paths: set[tuple[str, str]] = set()
    seen_syms: set[tuple[str, str, str]] = set()

    for source_rel, body in sources:
        if not body:
            continue
        for m in _BACKTICK_REL_PATH_RE.finditer(body):
            cited = m.group(1)
            if _should_skip_cited_path(cited):
                continue
            key = (source_rel, cited)
            if key in seen_paths:
                continue
            if not (code_dir / cited).exists():
                seen_paths.add(key)
                findings.append({
                    "path": source_rel,
                    "message": f"cited path `{cited}` does not exist in {repo_id}",
                    "kind": "dead-path",
                    "repo": repo_id,
                })

        for m in _FILE_SYMBOL_RE.finditer(body):
            rel_py, sym_name = m.group(1), m.group(2)
            if not (code_dir / rel_py).is_file():
                continue
            key = (source_rel, rel_py, sym_name)
            if key in seen_syms:
                continue
            if sym_name not in mod_syms.get(rel_py, set()):
                seen_syms.add(key)
                findings.append({
                    "path": source_rel,
                    "message": f"cited symbol `{rel_py}:{sym_name}` is not defined in `{rel_py}`",
                    "kind": "dead-symbol",
                    "repo": repo_id,
                })

        for m in _NON_PY_FILE_SYMBOL_RE.finditer(body):
            rel_file, sym_name = m.group(1), m.group(2)
            if _should_skip_cited_path(rel_file):
                continue
            if safety.secret_by(rel_file):
                continue
            target = code_dir / rel_file
            try:
                resolved = target.resolve()
            except OSError:
                continue
            if not resolved.is_relative_to(code_root) or not resolved.is_file():
                continue
            if safety.secret_by(resolved.relative_to(code_root).as_posix()):
                continue
            key = (source_rel, rel_file, sym_name)
            if key in seen_syms:
                continue
            if rel_file not in non_py_syms:
                extracted = repo_map.extract_file_symbols(resolved)
                non_py_syms[rel_file] = {
                    str(item["name"]) for item in extracted if item.get("name")
                }
            if sym_name not in non_py_syms[rel_file]:
                seen_syms.add(key)
                findings.append({
                    "path": source_rel,
                    "message": f"cited symbol `{rel_file}:{sym_name}` is not defined in `{rel_file}`",
                    "kind": "dead-symbol",
                    "repo": repo_id,
                })

        for m in _DOTTED_SYMBOL_RE.finditer(body):
            dotted = m.group(1)
            parts = dotted.split(".")
            rel_py = "/".join(parts[:-1]) + ".py"
            sym_name = parts[-1]
            if not (code_dir / rel_py).is_file():
                continue
            key = (source_rel, rel_py, sym_name)
            if key in seen_syms:
                continue
            if sym_name not in mod_syms.get(rel_py, set()):
                seen_syms.add(key)
                findings.append({
                    "path": source_rel,
                    "message": f"cited symbol `{dotted}` is not defined in `{rel_py}`",
                    "kind": "dead-symbol",
                    "repo": repo_id,
                })

    return findings


def _check_supersession(
    root: Path,
    *,
    target_repo_id: str = "",
) -> list[dict]:
    findings: list[dict] = []
    docs_dir = root / "context" / "documents"
    if not docs_dir.is_dir():
        return findings

    doc_entries: list[tuple[str, str, dict]] = []
    docs_by_id: dict[str, tuple[str, dict]] = {}
    for path in sorted(docs_dir.glob("*.md")):
        rel = path.relative_to(root).as_posix()
        try:
            meta, _body = frontmatter.parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not meta:
            continue
        doc_id = str(meta.get("id") or path.stem).strip()
        doc_entries.append((rel, doc_id, meta))
        if doc_id:
            docs_by_id[doc_id] = (rel, meta)

    for rel, doc_id, meta in doc_entries:
        if target_repo_id and not _doc_matches_repo(meta, target_repo_id):
            continue
        repo_vals = _repo_values(meta)
        repo_tag = repo_vals[0] if repo_vals else ""

        def _emit(message: str, _rel: str = rel, _repo: str = repo_tag) -> None:
            item: dict = {"path": _rel, "message": message, "kind": "supersession"}
            if _repo:
                item["repo"] = _repo
            findings.append(item)

        sup_by = str(meta.get("superseded_by") or "").strip()
        if sup_by:
            if sup_by not in docs_by_id:
                _emit(f"superseded_by points to missing document {sup_by!r}")
            elif doc_id and doc_id in docs_by_id:
                cur = doc_id
                seen = {doc_id}
                chain = [doc_id]
                while True:
                    nxt = str(docs_by_id[cur][1].get("superseded_by") or "").strip()
                    if not nxt or nxt not in docs_by_id:
                        break
                    if nxt in seen:
                        chain.append(nxt)
                        _emit(f"circular superseded_by chain ({' -> '.join(chain)})")
                        break
                    seen.add(nxt)
                    chain.append(nxt)
                    cur = nxt

        status = str(meta.get("status") or "").strip().lower()
        if status == "active":
            raw_related = meta.get("related") or []
            related = [raw_related] if isinstance(raw_related, str) else list(raw_related)
            for rel_ref in related:
                ref_id = str(rel_ref).strip()
                if not ref_id or ref_id not in docs_by_id:
                    continue
                target_meta = docs_by_id[ref_id][1]
                if str(target_meta.get("status") or "").strip().lower() == "superseded":
                    repl = str(target_meta.get("superseded_by") or "").strip()
                    hint = f"replacement {repl!r}" if repl else "its replacement"
                    _emit(
                        f"active document references superseded document {ref_id!r} "
                        f"in related:; update related: to {hint}"
                    )

    return findings


def check_drift(root: Path, *, repo_id: str | None = None) -> list[dict]:
    """Deterministically detect context drift across active repos and documents.

    Returns ``[{"path", "message", "kind", "repo"?}, ...]`` without calling any
    model or network endpoint.
    """
    target_repo_id = ""
    if repo_id:
        found_repo = objects.find(root, "repo", repo_id)
        target_repo_id = str(found_repo[1].get("id") or repo_id) if found_repo else repo_id

    findings: list[dict] = []

    docs_dir = root / "context" / "documents"
    all_docs: list[tuple[str, dict, str]] = []
    if docs_dir.is_dir():
        for dpath in sorted(docs_dir.glob("*.md")):
            try:
                dmeta, dbody = frontmatter.parse(dpath.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            if dmeta:
                all_docs.append((dpath.relative_to(root).as_posix(), dmeta, dbody))

    repos_dir = root / "context" / "repos"
    if repos_dir.is_dir():
        for rpath in sorted(repos_dir.glob("*.md")):
            try:
                rmeta, rbody = frontmatter.parse(rpath.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            if not rmeta:
                continue
            rid = str(rmeta.get("id") or rpath.stem).strip()
            if target_repo_id and rid != target_repo_id:
                continue
            status = str(rmeta.get("status") or "active").strip().lower()
            if status != "active":
                continue
            raw_code = str(rmeta.get("code_path") or "").strip()
            if not raw_code:
                continue
            code_dir = Path(raw_code).expanduser()
            if not code_dir.is_dir():
                continue

            sources: list[tuple[str, str]] = [
                (rpath.relative_to(root).as_posix(), rbody),
            ]
            for drel, dmeta, dbody in all_docs:
                if _doc_matches_repo(dmeta, rid):
                    sources.append((drel, dbody))

            stead_dir = code_dir / ".stead"
            if stead_dir.is_dir():
                for spath in sorted(stead_dir.rglob("*.md")):
                    if not spath.is_file():
                        continue
                    try:
                        s_raw = spath.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        continue
                    try:
                        _smeta, sbody = frontmatter.parse(s_raw)
                    except ValueError:
                        sbody = s_raw
                    sources.append((spath.relative_to(code_dir).as_posix(), sbody))

            findings.extend(_scan_repo_citations(code_dir, rid, sources))

    findings.extend(_check_supersession(root, target_repo_id=target_repo_id))
    return findings


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return (slug[:60].strip("-") or "dead-end")


def record_rejection_memory(
    root: Path,
    *,
    title: str,
    reason: str,
    repo: str = "",
    project: str = "",
    source_ref: str = "",
) -> dict:
    """Create a private ``rejection-memory`` document in ``context/documents/``."""
    clean_title = (title or "").strip()[:200] or "Rejected approach"
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("rejection reason is required")

    slug = _slugify(clean_title)
    docs_dir = root / "context" / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    stem = f"rejected-{slug}"
    path = docs_dir / f"{stem}.md"
    suffix = 2
    while path.exists():
        path = docs_dir / f"{stem}-{suffix}.md"
        suffix += 1

    doc_id = f"document-{path.stem}"
    today = date.today().isoformat()
    meta: dict = {
        "id": doc_id,
        "type": "document",
        "title": clean_title,
        "created": today,
        "updated": today,
        "status": "rejected",
        "visibility": "private",
        "tags": ["rejection-memory"],
    }

    repo_id = (repo or "").strip()
    if repo_id:
        found_r = objects.find(root, "repo", repo_id)
        meta["repo"] = str(found_r[1].get("id") or repo_id) if found_r else repo_id

    proj_id = (project or "").strip()
    if proj_id:
        found_p = objects.find(root, "project", proj_id)
        meta["project"] = str(found_p[1].get("id") or proj_id) if found_p else proj_id

    src = (source_ref or "").strip()
    if src:
        meta["related"] = [src]

    from ctx.actors import stamp
    stamp(root, meta)

    body_lines = [
        f"# {clean_title}",
        "",
        "## Rejected approach",
        clean_title,
        "",
        "## Reason",
        clean_reason,
    ]
    if src:
        body_lines.extend(["", f"- Source: `{src}`"])
    body = "\n".join(body_lines) + "\n"

    objects.write_object(root, "document", path, meta, body)
    return {
        "ok": True,
        "id": doc_id,
        "document_id": doc_id,
        "title": clean_title,
        "path": path.relative_to(root).as_posix(),
        "repo": meta.get("repo", ""),
        "project": meta.get("project", ""),
    }


def _extract_rejection_summary(body: str, limit: int = 360) -> str:
    text = (body or "").strip()
    match = _REASON_HEADING_RE.search(text)
    if match:
        section = text[match.end():]
        nxt = _NEXT_H2_RE.search(section)
        if nxt:
            section = section[:nxt.start()]
        text = section.strip()
    else:
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("# ")]
        text = " ".join(lines).strip()
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= limit:
        return flat
    return flat[: max(1, limit - 1)].rstrip() + "…"


def known_dead_ends(
    root: Path,
    repo_id: str,
    *,
    allow_private: bool,
    max_chars: int = DEFAULT_DEAD_ENDS_MAX_CHARS,
) -> dict:
    """Gather visible rejection-memory / rejected documents for ``repo_id``.

    Respects ``allow_private`` visibility rules and caps the rendered markdown
    block at ``max_chars`` characters.
    """
    if max_chars < 80:
        return {"markdown": "", "count": 0, "items": []}

    candidates: list[tuple[str, str, Path, dict, str, str]] = []
    for dpath, dmeta, dbody in objects.iter_objects(root, "document"):
        raw_tags = dmeta.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = [raw_tags]
        tag_set = {str(t).strip().lower() for t in raw_tags}
        status_l = str(dmeta.get("status") or "").strip().lower()
        if "rejection-memory" not in tag_set and status_l != "rejected":
            continue
        if repo_id and not _doc_matches_repo(dmeta, repo_id):
            continue
        vis = str(dmeta.get("visibility") or "private").strip().lower()
        if vis != "public" and not allow_private:
            continue
        did = str(dmeta.get("id") or dpath.stem)
        upd = str(dmeta.get("updated") or "")
        candidates.append((upd, did, dpath, dmeta, dbody, vis))

    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    if not candidates:
        return {"markdown": "", "count": 0, "items": []}

    lines = [DEAD_ENDS_HEADER]
    used = len(DEAD_ENDS_HEADER)
    included: list[dict] = []

    for upd, did, dpath, dmeta, dbody, vis in candidates:
        title = str(dmeta.get("title") or did)
        summary = _extract_rejection_summary(dbody)
        entry = f"- **{title}** (`{did}`): {summary}" if summary else f"- **{title}** (`{did}`)"
        needed = 1 + len(entry)
        if used + needed > max_chars:
            if not included:
                avail = max_chars - used - 1
                if avail > 20:
                    entry = entry[: avail - 1].rstrip() + "…"
                else:
                    break
            else:
                break
        lines.append(entry)
        used += 1 + len(entry)
        included.append({
            "id": did,
            "type": "document",
            "title": title,
            "path": dpath.relative_to(root).as_posix(),
            "visibility": vis,
            "updated": upd,
            "stale": False,
            "tier": "dead-end",
            "why": "rejection memory (do not re-propose)",
            "text": dbody,
        })

    if not included:
        return {"markdown": "", "count": 0, "items": []}

    return {
        "markdown": "\n".join(lines) + "\n",
        "count": len(included),
        "items": included,
    }
