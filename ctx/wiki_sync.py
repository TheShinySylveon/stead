"""Auto-updating materialized Markdown wiki and Obsidian vault integration.

Generates and maintains Obsidian-native Markdown wiki spaces under
``context/wiki/<slug>/`` (plus a top-level ``context/wiki/Home.md`` vault hub)
automatically as projects are created and as specs, decisions, glossary terms,
tasks, documents, meetings, repo code maps, and build records become relevant.

Design invariants:
- Deterministic, offline, stdlib-only on normal writes (no LLM calls, no network).
- Relevant-only pages: ``Home.md`` and ``Overview.md`` are created as soon as a
  project or repo is added; section pages (``Architecture.md``, ``Specs.md``,
  ``Decisions.md``, ``Glossary.md``, ``Tasks.md``, ``Documents.md``,
  ``History.md``) appear automatically once relevant items exist and are pruned
  only if untouched by a human.
- Human-edit safe: generated sections live inside ``<!-- stead:wiki:start -->``
  and ``<!-- stead:wiki:end -->`` markers. Notes written above or below those
  markers in Obsidian (or custom sibling ``.md`` files) are preserved intact.
- Zero churn: files are only written when generated content actually changes.
- Optional external Obsidian vault mirror: safely copies ``context/wiki/**/*.md``
  into ``<vault>/Stead Wiki/`` with symlink guards and manifest-tracked pruning.
- Optional model-assisted enrichment: ``enrich_space()`` drafts ``Narrative.md``
  using the configured ``draft`` model only when explicitly invoked.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import date
from pathlib import Path

from ctx import config, frontmatter, objects, wiki

WIKI_DIR = ("context", "wiki")
START_MARKER = "<!-- stead:wiki:start -->"
END_MARKER = "<!-- stead:wiki:end -->"
GENERATED_BY = "stead-wiki"
ENRICHED_BY = "stead-wiki-enrich"
VAULT_SUBDIR = "Stead Wiki"
VAULT_MANIFEST_NAME = ".stead-wiki-manifest.json"

_BUILD_RECORD_TAGS = {"build-record", "build-failure", "delivery"}
_SYNC_LOCAL = threading.local()


class WikiSyncError(Exception):
    """Raised when wiki synchronization, mirroring, or enrichment fails."""


def wiki_root(root: Path) -> Path:
    return root.joinpath(*WIKI_DIR)


def _safe_slug(raw: str, fallback: str = "space") -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", str(raw or "").lower()).strip("-")
    return slug or fallback


def _wikilink(target: str, label: str = "") -> str:
    clean_target = str(target or "").strip().replace("]", "").replace("[", "")
    clean_label = str(label or "").strip().replace("]", "").replace("[", "").replace("|", "-")
    if not clean_target:
        return clean_label or ""
    if clean_label and clean_label != clean_target:
        return f"[[{clean_target}|{clean_label}]]"
    return f"[[{clean_target}]]"


def _obj_wikilink(path: Path, meta: dict) -> str:
    stem = path.stem
    title = str(meta.get("title") or stem).strip()
    return _wikilink(stem, title)


def _tags_lower(meta: dict) -> set[str]:
    raw = meta.get("tags") or []
    vals = raw if isinstance(raw, list) else [str(raw)]
    return {str(v).strip().lower() for v in vals if str(v).strip()}


def _is_build_record(meta: dict) -> bool:
    return bool(_tags_lower(meta) & _BUILD_RECORD_TAGS)


def _is_decision(meta: dict) -> bool:
    return bool(_tags_lower(meta) & wiki.DECISION_TAGS)


def _is_glossary(meta: dict) -> bool:
    return bool(_tags_lower(meta) & wiki.GLOSSARY_TAGS)


def _is_wiki_request(meta: dict) -> bool:
    return "wiki-request" in _tags_lower(meta)


def _normalize_block(text: str) -> str:
    return "\n".join(line.rstrip() for line in (text or "").replace("\r\n", "\n").splitlines()).strip()


def _extract_existing_generated(text: str) -> tuple[str, str, str] | None:
    """Return ``(prefix_before_start, inner, suffix_after_end)`` if both markers exist."""
    start_idx = text.find(START_MARKER)
    if start_idx == -1:
        return None
    end_idx = text.find(END_MARKER, start_idx + len(START_MARKER))
    if end_idx == -1:
        return None
    prefix = text[:start_idx]
    inner = text[start_idx + len(START_MARKER):end_idx]
    suffix = text[end_idx + len(END_MARKER):]
    return prefix, inner, suffix


def _write_managed_page(
    path: Path,
    *,
    meta: dict,
    generated_body: str,
    dry_run: bool = False,
) -> str:
    """Write or update a marker-fenced wiki Markdown page without clobbering user prose.

    Returns ``"created"``, ``"updated"``, ``"unchanged"``, or ``"skipped-user-file"``.
    """
    clean_generated = _normalize_block(generated_body)
    fenced = f"{START_MARKER}\n{clean_generated}\n{END_MARKER}\n"

    if path.is_symlink():
        raise WikiSyncError(f"refusing to write through symbolic link: {path}")

    if path.is_file():
        existing_raw = path.read_text(encoding="utf-8")
        try:
            existing_meta, existing_body = frontmatter.parse(existing_raw)
        except ValueError:
            existing_meta, existing_body = {}, existing_raw

        gen_marker = str(existing_meta.get("generated_by") or "").strip()
        split = _extract_existing_generated(existing_body)
        if split is None and gen_marker not in (GENERATED_BY, ENRICHED_BY):
            return "skipped-user-file"

        if split is not None:
            prefix, old_inner, suffix = split
            if _normalize_block(old_inner) == clean_generated:
                return "unchanged"
            new_body = f"{prefix}{START_MARKER}\n{clean_generated}\n{END_MARKER}{suffix}"
            if not new_body.endswith("\n"):
                new_body += "\n"
        else:
            if _normalize_block(existing_body) == clean_generated:
                return "unchanged"
            new_body = fenced

        merged_meta = dict(existing_meta)
        merged_meta.update(meta)
        if "created" in existing_meta and existing_meta["created"]:
            merged_meta["created"] = existing_meta["created"]
        if not dry_run:
            objects.atomic_write_text(path, frontmatter.dumps(merged_meta, new_body))
        return "updated"

    if not dry_run:
        objects.atomic_write_text(path, frontmatter.dumps(meta, fenced))
    return "created"


def _prune_managed_page(path: Path, *, dry_run: bool = False) -> bool:
    """Delete an obsolete auto-generated wiki page ONLY if the user added no prose outside markers."""
    if not path.is_file() or path.is_symlink():
        return False
    try:
        raw = path.read_text(encoding="utf-8")
        meta, body = frontmatter.parse(raw)
    except (OSError, ValueError):
        return False
    if str(meta.get("generated_by") or "").strip() != GENERATED_BY:
        return False
    split = _extract_existing_generated(body)
    if split is not None:
        prefix, _inner, suffix = split
        if prefix.strip() or suffix.strip():
            # Preserve user-written notes outside the generated block.
            return False
    if not dry_run:
        path.unlink(missing_ok=True)
    return True


def _collect_spaces(root: Path) -> list[dict]:
    """Build canonical space descriptors for all projects plus any standalone repos."""
    projects = list(objects.iter_objects(root, "project"))
    repos = list(objects.iter_objects(root, "repo"))
    repos_by_project: dict[str, list[tuple[Path, dict, str]]] = {}
    standalone_repos: list[tuple[Path, dict, str]] = []

    project_ids = {str(m.get("id") or p.stem) for p, m, _b in projects}
    for item in repos:
        _rp, rm, _rb = item
        pid = str(rm.get("project") or "").strip()
        if pid and pid in project_ids:
            repos_by_project.setdefault(pid, []).append(item)
        else:
            standalone_repos.append(item)

    used_slugs: set[str] = set()
    spaces: list[dict] = []

    def _alloc_slug(preferred: str) -> str:
        base = _safe_slug(preferred)
        cand = base
        idx = 2
        while cand in used_slugs:
            cand = f"{base}-{idx}"
            idx += 1
        used_slugs.add(cand)
        return cand

    for ppath, pmeta, pbody in projects:
        pid = str(pmeta.get("id") or ppath.stem)
        title = str(pmeta.get("title") or ppath.stem).strip()
        slug = _alloc_slug(ppath.stem or pid.removeprefix("project-"))
        linked_repos = repos_by_project.get(pid, [])
        spaces.append({
            "kind": "project",
            "id": pid,
            "slug": slug,
            "title": title,
            "project": (ppath, pmeta, pbody),
            "repos": linked_repos,
            "project_id": pid,
            "repo_ids": [str(rm.get("id") or rp.stem) for rp, rm, _rb in linked_repos],
        })

    for rpath, rmeta, rbody in standalone_repos:
        rid = str(rmeta.get("id") or rpath.stem)
        title = str(rmeta.get("title") or rpath.stem).strip()
        slug = _alloc_slug(rpath.stem or rid.removeprefix("repo-"))
        spaces.append({
            "kind": "repo",
            "id": rid,
            "slug": slug,
            "title": title,
            "project": None,
            "repos": [(rpath, rmeta, rbody)],
            "project_id": "",
            "repo_ids": [rid],
        })

    return spaces


def _gather_space_data(root: Path, space: dict) -> dict:
    """Collect all context objects belonging to one wiki space."""
    project_id = space["project_id"]
    repo_ids = set(space["repo_ids"])

    docs: list[tuple[Path, dict, str]] = []
    for item in objects.iter_objects(root, "document"):
        _p, m, _b = item
        doc_proj = str(m.get("project") or "").strip()
        doc_repo = str(m.get("repo") or "").strip()
        related = m.get("related") or []
        rel_set = {str(r).strip() for r in (related if isinstance(related, list) else [related])}
        tags = _tags_lower(m)
        repo_tag_match = any(f"repo:{rid.lower()}" in tags or f"wiki:{rid.lower()}" in tags for rid in repo_ids)
        if (
            (project_id and doc_proj == project_id)
            or (doc_repo and doc_repo in repo_ids)
            or bool(rel_set & repo_ids)
            or repo_tag_match
        ):
            docs.append(item)

    tasks = [
        item for item in objects.iter_objects(root, "task")
        if project_id and str(item[1].get("project") or "").strip() == project_id
    ]
    meetings = [
        item for item in objects.iter_objects(root, "meeting")
        if project_id and str(item[1].get("project") or "").strip() == project_id
    ]
    contributions = [
        item for item in objects.iter_objects(root, "contribution")
        if str(item[1].get("repo") or "").strip() in repo_ids
    ]

    decisions = [item for item in docs if _is_decision(item[1])]
    glossary = [item for item in docs if _is_glossary(item[1])]
    build_records = [item for item in docs if _is_build_record(item[1])]
    general_docs = [
        item for item in docs
        if not _is_decision(item[1]) and not _is_glossary(item[1])
        and not _is_build_record(item[1]) and not _is_wiki_request(item[1])
    ]
    specs = [item for item in contributions if str(item[1].get("kind") or "") == "issue"]
    prs = [item for item in contributions if str(item[1].get("kind") or "") == "pr"]
    merged = [item for item in contributions if str(item[1].get("state") or "") == "merged"]

    return {
        "docs": docs,
        "decisions": decisions,
        "glossary": glossary,
        "build_records": build_records,
        "general_docs": general_docs,
        "tasks": tasks,
        "meetings": meetings,
        "contributions": contributions,
        "specs": specs,
        "prs": prs,
        "merged": merged,
    }


def _render_overview(space: dict, data: dict) -> str:
    title = space["title"]
    lines = [f"# {title} — Overview", ""]

    if space["project"] is not None:
        ppath, pmeta, pbody = space["project"]
        summary = wiki._first_paragraph(pbody)
        lines.append(f"Source project: {_obj_wikilink(ppath, pmeta)} (`{pmeta.get('status') or 'active'}`)")
        if summary:
            lines.extend(["", summary])
    elif space["repos"]:
        rpath, rmeta, rbody = space["repos"][0]
        summary = wiki._first_paragraph(rbody)
        lines.append(f"Source repo: {_obj_wikilink(rpath, rmeta)} (`{rmeta.get('status') or 'active'}`)")
        if summary:
            lines.extend(["", summary])

    if space["repos"]:
        lines.extend(["", "## Linked repositories", ""])
        for rpath, rmeta, _rbody in space["repos"]:
            lines.append(f"### {_obj_wikilink(rpath, rmeta)}")
            lines.append("")
            lines.append(f"- **Kind:** `{rmeta.get('kind') or 'oss'}` · **Status:** `{rmeta.get('status') or 'active'}`")
            lines.append(f"- **Autonomy:** trigger `{rmeta.get('trigger') or 'on-demand'}`, ceiling `{rmeta.get('reach') or 'observe'}`")
            if rmeta.get("url"):
                lines.append(f"- **Remote:** {rmeta['url']}")
            if rmeta.get("default_branch"):
                lines.append(f"- **Default branch:** `{rmeta['default_branch']}`")
            if rmeta.get("code_path"):
                lines.append(f"- **Local checkout:** `{rmeta['code_path']}`")
            if rmeta.get("checks"):
                lines.append(f"- **Checks:** `{rmeta['checks']}`")
            lines.append("")

    constitutions = [
        item for item in data["general_docs"]
        if "constitution" in _tags_lower(item[1])
    ]
    if constitutions:
        lines.extend(["## Constitution & baseline", ""])
        for dpath, dmeta, dbody in constitutions:
            blurb = wiki._blurb(dbody)
            lines.append(f"- {_obj_wikilink(dpath, dmeta)}" + (f" — {blurb}" if blurb else ""))

    return "\n".join(lines).strip()


def _render_architecture(space: dict, data: dict) -> str | None:
    """Build deterministic Architecture.md from linked local repo checkouts via ``ctx.repo_map``."""
    code_repos: list[tuple[Path, dict, Path]] = []
    for rpath, rmeta, _rbody in space["repos"]:
        raw = str(rmeta.get("code_path") or "").strip()
        if not raw:
            continue
        cdir = Path(raw).expanduser()
        if cdir.is_dir():
            code_repos.append((rpath, rmeta, cdir))
    if not code_repos:
        return None

    from ctx import repo_map

    lines = [f"# {space['title']} — Architecture", ""]
    for rpath, rmeta, cdir in code_repos:
        rmap = repo_map.build_repo_map(cdir, max_chars=3000)
        lines.append(f"## {_obj_wikilink(rpath, rmeta)}")
        lines.append("")
        lines.append(
            f"- **Checkout:** `{cdir}`"
            f" · **Files scanned:** {rmap.get('files_scanned', 0)}"
            f" · **Engine:** `{rmap.get('engine', 'stdlib')}`"
        )
        if rmeta.get("checks"):
            lines.append(f"- **Test / check command:** `{rmeta['checks']}`")
        if rmeta.get("checks_isolation"):
            lines.append(f"- **Check isolation:** `{rmeta['checks_isolation']}`")
        if rmeta.get("executor") and str(rmeta.get("executor")) != "builtin":
            lines.append(f"- **CLI executor:** `{rmeta['executor']}`")
        md = str(rmap.get("markdown") or "").strip()
        if md:
            lines.extend(["", "### Key modules & symbols", "", md])
        lines.append("")

    if data["decisions"]:
        lines.extend(["## Architecture decisions", ""])
        for dpath, dmeta, _dbody in data["decisions"][:20]:
            lines.append(f"- {_obj_wikilink(dpath, dmeta)} ({dmeta.get('updated') or ''})")

    return "\n".join(lines).strip()


def _render_specs(space: dict, data: dict) -> str | None:
    contribs = data["contributions"]
    if not contribs:
        return None
    lines = [f"# {space['title']} — Specs & Contributions", ""]
    open_items = [c for c in contribs if str(c[1].get("state") or "open") == "open"]
    closed_items = [c for c in contribs if str(c[1].get("state") or "open") != "open"]

    if open_items:
        lines.extend(["## Active", ""])
        for cpath, cmeta, cbody in open_items:
            kind = cmeta.get("kind") or "issue"
            ci = cmeta.get("ci") or "none"
            blurb = wiki._blurb(cbody)
            badge = f"`{kind}` · ci `{ci}`"
            lines.append(f"- {_obj_wikilink(cpath, cmeta)} ({badge})" + (f" — {blurb}" if blurb else ""))
        lines.append("")

    if closed_items:
        lines.extend(["## Merged & Closed", ""])
        for cpath, cmeta, _cbody in closed_items:
            kind = cmeta.get("kind") or "issue"
            state = cmeta.get("state") or "closed"
            lines.append(f"- {_obj_wikilink(cpath, cmeta)} (`{kind}` · `{state}` · {cmeta.get('updated') or ''})")

    return "\n".join(lines).strip()


def _render_decisions(space: dict, data: dict) -> str | None:
    if not data["decisions"]:
        return None
    lines = [f"# {space['title']} — Decisions & ADRs", ""]
    ordered = sorted(data["decisions"], key=lambda item: str(item[1].get("updated") or ""), reverse=True)
    for dpath, dmeta, dbody in ordered:
        blurb = wiki._blurb(dbody)
        lines.append(f"- {_obj_wikilink(dpath, dmeta)} ({dmeta.get('updated') or ''})" + (f" — {blurb}" if blurb else ""))
    return "\n".join(lines).strip()


def _render_glossary(space: dict, data: dict) -> str | None:
    if not data["glossary"]:
        return None
    lines = [f"# {space['title']} — Glossary", ""]
    for dpath, dmeta, dbody in data["glossary"]:
        lines.append(f"## {_obj_wikilink(dpath, dmeta)}")
        lines.append("")
        trimmed = wiki._without_title(dbody, str(dmeta.get("title") or "")).strip()
        if trimmed:
            lines.append(trimmed)
        lines.append("")
    return "\n".join(lines).strip()


def _render_tasks(space: dict, data: dict) -> str | None:
    if not data["tasks"]:
        return None
    lines = [f"# {space['title']} — Tasks", ""]
    groups = [
        ("In progress", "doing"),
        ("To do", "to-do"),
        ("Blocked", "blocked"),
        ("Done", "done"),
    ]
    for label, status in groups:
        items = [t for t in data["tasks"] if str(t[1].get("status") or "to-do") == status]
        if not items:
            continue
        lines.extend([f"## {label}", ""])
        box = "x" if status == "done" else " "
        for tpath, tmeta, _tbody in items:
            lines.append(f"- [{box}] {_obj_wikilink(tpath, tmeta)}")
        lines.append("")
    return "\n".join(lines).strip()


def _render_documents(space: dict, data: dict) -> str | None:
    if not data["general_docs"] and not data["meetings"]:
        return None
    lines = [f"# {space['title']} — Documents & Meetings", ""]
    if data["general_docs"]:
        lines.extend(["## Documents", ""])
        for dpath, dmeta, dbody in data["general_docs"]:
            blurb = wiki._blurb(dbody)
            lines.append(f"- {_obj_wikilink(dpath, dmeta)} ({dmeta.get('updated') or ''})" + (f" — {blurb}" if blurb else ""))
        lines.append("")
    if data["meetings"]:
        lines.extend(["## Meetings", ""])
        ordered = sorted(data["meetings"], key=lambda item: str(item[1].get("updated") or ""), reverse=True)
        for mpath, mmeta, mbody in ordered:
            blurb = wiki._blurb(mbody)
            lines.append(f"- {_obj_wikilink(mpath, mmeta)} ({mmeta.get('updated') or ''})" + (f" — {blurb}" if blurb else ""))
    return "\n".join(lines).strip()


def _render_history(space: dict, data: dict) -> str | None:
    if not data["build_records"] and not data["merged"]:
        return None
    lines = [f"# {space['title']} — Delivery & Build History", ""]
    if data["build_records"]:
        lines.extend(["## Build records", ""])
        ordered = sorted(data["build_records"], key=lambda item: str(item[1].get("updated") or ""), reverse=True)
        for bpath, bmeta, bbody in ordered[:40]:
            blurb = wiki._blurb(bbody)
            lines.append(f"- {_obj_wikilink(bpath, bmeta)} ({bmeta.get('updated') or ''})" + (f" — {blurb}" if blurb else ""))
        lines.append("")
    if data["merged"]:
        lines.extend(["## Merged contributions", ""])
        ordered_m = sorted(data["merged"], key=lambda item: str(item[1].get("updated") or ""), reverse=True)
        for cpath, cmeta, _cbody in ordered_m[:40]:
            lines.append(f"- {_obj_wikilink(cpath, cmeta)} ({cmeta.get('updated') or ''})")
    return "\n".join(lines).strip()


def _custom_pages(sdir: Path, managed_names: set[str]) -> list[Path]:
    if not sdir.is_dir():
        return []
    found: list[Path] = []
    for child in sorted(sdir.glob("*.md")):
        if child.name in managed_names or child.name in ("Home.md", "Narrative.md"):
            continue
        found.append(child)
    return found


def _render_space_home(
    space: dict,
    data: dict,
    active_pages: list[tuple[str, str]],
    *,
    has_narrative: bool,
    custom_pages: list[Path],
) -> str:
    slug = space["slug"]
    title = space["title"]
    open_specs = sum(1 for _p, m, _b in data["specs"] if str(m.get("state") or "open") == "open")
    open_tasks = sum(1 for _p, m, _b in data["tasks"] if str(m.get("status") or "to-do") != "done")

    lines = [f"# {title} Wiki", ""]
    lines.append(f"Back to {_wikilink('Home', 'Workspace Wiki Home')}.")
    lines.append("")
    lines.append("| Metric | Count |")
    lines.append("|---|---|")
    lines.append(f"| Open specs | {open_specs} |")
    lines.append(f"| Decisions / ADRs | {len(data['decisions'])} |")
    lines.append(f"| Open tasks | {open_tasks} |")
    lines.append(f"| Documents & meetings | {len(data['general_docs']) + len(data['meetings'])} |")
    lines.append(f"| Build records & merged | {len(data['build_records']) + len(data['merged'])} |")
    lines.append("")

    lines.extend(["## Pages", ""])
    for stem, label in active_pages:
        lines.append(f"- {_wikilink(f'{slug}/{stem}', label)}")
    if has_narrative:
        lines.append(f"- {_wikilink(f'{slug}/Narrative', 'Architecture & Onboarding Narrative (model-enriched)')}")

    if custom_pages:
        lines.extend(["", "## Custom notes", ""])
        for cp in custom_pages:
            lines.append(f"- {_wikilink(f'{slug}/{cp.stem}', cp.stem)}")

    lines.extend(["", "## Source records", ""])
    if space["project"] is not None:
        ppath, pmeta, _pb = space["project"]
        lines.append(f"- Project: {_obj_wikilink(ppath, pmeta)}")
    for rpath, rmeta, _rb in space["repos"]:
        lines.append(f"- Repo: {_obj_wikilink(rpath, rmeta)}")

    return "\n".join(lines).strip()


def _render_workspace_home(root: Path, spaces: list[dict]) -> str:
    lines = ["# Stead Workspace Wiki", ""]
    lines.append(
        "Auto-maintained Markdown wiki over `context/`. Every link uses Obsidian-compatible "
        "`[[wikilinks]]`; notes you write outside the `stead:wiki` comment markers are preserved."
    )
    lines.append("")
    if not spaces:
        lines.append("_No projects or repositories yet. Add a project to generate its wiki automatically._")
        return "\n".join(lines)

    lines.extend(["## Spaces", ""])
    for sp in spaces:
        slug = sp["slug"]
        kind = sp["kind"]
        repo_note = f" · {len(sp['repo_ids'])} repo(s)" if kind == "project" and sp["repo_ids"] else ""
        lines.append(f"- {_wikilink(f'{slug}/Home', sp['title'])} (`{kind}`{repo_note})")

    return "\n".join(lines).strip()


def _sync_one_space(
    root: Path,
    space: dict,
    *,
    include_architecture: bool,
    refresh_architecture: bool,
    dry_run: bool,
) -> dict:
    today = date.today().isoformat()
    slug = space["slug"]
    sdir = wiki_root(root) / slug
    data = _gather_space_data(root, space)

    base_meta: dict = {
        "generated_by": GENERATED_BY,
        "updated": today,
        "tags": ["wiki", "stead-wiki", slug],
    }
    if space["project_id"]:
        base_meta["project"] = space["project_id"]
    if space["repo_ids"]:
        base_meta["repo"] = space["repo_ids"][0] if len(space["repo_ids"]) == 1 else list(space["repo_ids"])

    section_builders: list[tuple[str, str, str | None]] = [
        ("Overview", "Overview", _render_overview(space, data)),
        ("Specs", "Specs & Contributions", _render_specs(space, data)),
        ("Decisions", "Decisions & ADRs", _render_decisions(space, data)),
        ("Glossary", "Glossary", _render_glossary(space, data)),
        ("Tasks", "Tasks", _render_tasks(space, data)),
        ("Documents", "Documents & Meetings", _render_documents(space, data)),
        ("History", "Delivery & Build History", _render_history(space, data)),
    ]

    arch_path = sdir / "Architecture.md"
    has_code_repo = any(
        str(rm.get("code_path") or "").strip() and Path(str(rm.get("code_path"))).expanduser().is_dir()
        for _rp, rm, _rb in space["repos"]
    )
    if include_architecture and has_code_repo:
        if refresh_architecture or not arch_path.is_file():
            arch_md = _render_architecture(space, data)
            section_builders.insert(1, ("Architecture", "Architecture", arch_md))
        else:
            section_builders.insert(1, ("Architecture", "Architecture", "__KEEP__"))
    else:
        section_builders.insert(1, ("Architecture", "Architecture", None))

    created: list[str] = []
    updated: list[str] = []
    pruned: list[str] = []
    active_pages: list[tuple[str, str]] = []
    managed_names: set[str] = {"Home.md"}

    for stem, label, content in section_builders:
        fname = f"{stem}.md"
        managed_names.add(fname)
        target = sdir / fname
        if content == "__KEEP__":
            active_pages.append((stem, label))
            continue
        if content is None:
            if _prune_managed_page(target, dry_run=dry_run):
                pruned.append(target.relative_to(root).as_posix())
            continue
        active_pages.append((stem, label))
        page_meta = {
            **base_meta,
            "title": f"{space['title']} — {label}",
        }
        outcome = _write_managed_page(target, meta=page_meta, generated_body=content, dry_run=dry_run)
        rel = target.relative_to(root).as_posix()
        if outcome == "created":
            created.append(rel)
        elif outcome == "updated":
            updated.append(rel)

    narrative_path = sdir / "Narrative.md"
    has_narrative = narrative_path.is_file()
    custom_pages = _custom_pages(sdir, managed_names)

    home_path = sdir / "Home.md"
    home_meta = {
        **base_meta,
        "title": f"{space['title']} Wiki",
        "aliases": [f"{space['title']} Wiki"],
    }
    home_md = _render_space_home(
        space, data, active_pages, has_narrative=has_narrative, custom_pages=custom_pages,
    )
    home_outcome = _write_managed_page(home_path, meta=home_meta, generated_body=home_md, dry_run=dry_run)
    rel_home = home_path.relative_to(root).as_posix()
    if home_outcome == "created":
        created.append(rel_home)
    elif home_outcome == "updated":
        updated.append(rel_home)

    return {
        "slug": slug,
        "id": space["id"],
        "kind": space["kind"],
        "title": space["title"],
        "home": rel_home,
        "pages": [f"{slug}/{stem}.md" for stem, _label in active_pages]
        + ([f"{slug}/Narrative.md"] if has_narrative else []),
        "created": created,
        "updated": updated,
        "pruned": pruned,
    }


def _ensure_safe_vault_dir(path: Path, anchor: Path) -> None:
    if path.is_symlink():
        raise WikiSyncError(f"refusing to write through symbolic link: {path}")
    path.mkdir(parents=True, exist_ok=True)
    resolved = path.resolve()
    if not resolved.is_relative_to(anchor):
        raise WikiSyncError(f"vault output directory escapes vault root: {path}")


def mirror_to_obsidian_vault(
    root: Path,
    vault_path: str | Path,
    *,
    dry_run: bool = False,
) -> dict:
    """Safely mirror ``context/wiki/**/*.md`` into ``<vault_path>/Stead Wiki/``.

    Uses ``.stead-wiki-manifest.json`` so only Stead-mirrored files are updated
    or pruned and unrelated Obsidian notes are never modified.
    """
    raw = str(vault_path or "").strip()
    if not raw:
        return {"mirrored": False, "copied": 0, "pruned": 0, "dest": ""}
    vault = Path(raw).expanduser()
    if vault.is_symlink():
        raise WikiSyncError(f"refusing to mirror into symbolic link: {vault}")
    if not vault.is_dir():
        raise WikiSyncError(f"Obsidian vault path is not a directory: {vault}")
    vault_resolved = vault.resolve()
    dest = vault_resolved / VAULT_SUBDIR
    if dest.is_symlink():
        raise WikiSyncError(f"refusing to mirror through symbolic link: {dest}")
    if not dry_run:
        _ensure_safe_vault_dir(dest, vault_resolved)

    manifest_path = dest / VAULT_MANIFEST_NAME
    prior_files: set[str] = set()
    if manifest_path.is_file() and not manifest_path.is_symlink():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("files"), list):
                prior_files = {str(p) for p in loaded["files"] if isinstance(p, str)}
        except (OSError, json.JSONDecodeError):
            prior_files = set()

    src_root = wiki_root(root)
    current_files: set[str] = set()
    copied = 0
    if src_root.is_dir():
        for src in sorted(src_root.rglob("*.md")):
            if src.is_symlink():
                continue
            rel = src.relative_to(src_root).as_posix()
            current_files.add(rel)
            target = dest / rel
            if target.is_symlink() or target.parent.is_symlink():
                raise WikiSyncError(f"refusing to overwrite symbolic link in vault: {target}")
            if not dry_run:
                _ensure_safe_vault_dir(target.parent, dest.resolve())
                text = src.read_text(encoding="utf-8")
                if not target.is_file() or target.read_text(encoding="utf-8") != text:
                    objects.atomic_write_text(target, text)
                    copied += 1
            else:
                copied += 1

    pruned = 0
    stale = sorted(prior_files - current_files)
    for rel in stale:
        candidate = (dest / rel).resolve()
        if not candidate.is_relative_to(dest.resolve()):
            continue
        if candidate.is_file() and not candidate.is_symlink():
            if not dry_run:
                candidate.unlink(missing_ok=True)
            pruned += 1

    if not dry_run:
        manifest_data = {
            "generated_by": GENERATED_BY,
            "source_root": str(root.resolve()),
            "files": sorted(current_files),
        }
        objects.atomic_write_text(manifest_path, json.dumps(manifest_data, indent=2) + "\n")

    return {
        "mirrored": True,
        "dest": str(dest),
        "files": len(current_files),
        "copied": copied,
        "pruned": pruned,
    }


def _find_space(spaces: list[dict], *, project_ref: str = "", repo_ref: str = "") -> dict | None:
    p_ref = (project_ref or "").strip()
    r_ref = (repo_ref or "").strip()
    for sp in spaces:
        if p_ref:
            if sp["project_id"] in (p_ref, f"project-{p_ref}") or sp["slug"] == p_ref:
                return sp
        if r_ref:
            if any(rid in (r_ref, f"repo-{r_ref}") for rid in sp["repo_ids"]) or sp["slug"] == r_ref:
                return sp
    return None


def sync_space(
    root: Path,
    *,
    project_ref: str = "",
    repo_ref: str = "",
    include_architecture: bool | None = None,
    refresh_architecture: bool = True,
    dry_run: bool = False,
    mirror: bool = True,
) -> dict:
    """Sync one project or repo wiki space (and workspace Home.md + optional Obsidian mirror)."""
    cfg = config.wiki_config(root)
    inc_arch = cfg["architecture_map"] if include_architecture is None else bool(include_architecture)
    spaces = _collect_spaces(root)
    target = _find_space(spaces, project_ref=project_ref, repo_ref=repo_ref)
    if target is None:
        raise WikiSyncError(f"wiki space not found for project={project_ref!r} repo={repo_ref!r}")

    res_space = _sync_one_space(
        root,
        target,
        include_architecture=inc_arch,
        refresh_architecture=refresh_architecture,
        dry_run=dry_run,
    )
    home_res = _write_workspace_home(root, spaces, dry_run=dry_run)
    mirror_res = _maybe_mirror(root, cfg, dry_run=dry_run, mirror=mirror)
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "spaces": [res_space],
        "workspace_home": home_res,
        "created_count": len(res_space["created"]) + (1 if home_res["status"] == "created" else 0),
        "updated_count": len(res_space["updated"]) + (1 if home_res["status"] == "updated" else 0),
        "pruned_count": len(res_space["pruned"]),
        "obsidian_mirror": mirror_res,
    }


def _write_workspace_home(root: Path, spaces: list[dict], *, dry_run: bool) -> dict:
    today = date.today().isoformat()
    home_path = wiki_root(root) / "Home.md"
    meta = {
        "title": "Stead Workspace Wiki",
        "aliases": ["Stead Wiki"],
        "generated_by": GENERATED_BY,
        "updated": today,
        "tags": ["wiki", "stead-wiki", "moc"],
    }
    status = _write_managed_page(
        home_path, meta=meta, generated_body=_render_workspace_home(root, spaces), dry_run=dry_run,
    )
    return {"path": home_path.relative_to(root).as_posix(), "status": status}


def _maybe_mirror(root: Path, cfg: dict, *, dry_run: bool, mirror: bool) -> dict:
    vault = str(cfg.get("obsidian_vault") or "").strip()
    if not mirror or not vault:
        return {"mirrored": False, "copied": 0, "pruned": 0, "dest": ""}
    try:
        return mirror_to_obsidian_vault(root, vault, dry_run=dry_run)
    except WikiSyncError as exc:
        return {"mirrored": False, "error": str(exc), "copied": 0, "pruned": 0, "dest": vault}


def _prune_orphaned_spaces(root: Path, active_slugs: set[str], *, dry_run: bool) -> list[str]:
    """Prune generated-only wiki pages for deleted projects/repos without touching user prose."""
    wroot = wiki_root(root)
    if not wroot.is_dir():
        return []
    pruned: list[str] = []
    for child in sorted(wroot.iterdir()):
        if not child.is_dir() or child.is_symlink() or child.name in active_slugs:
            continue
        for md in sorted(child.glob("*.md")):
            if _prune_managed_page(md, dry_run=dry_run):
                pruned.append(md.relative_to(root).as_posix())
        if not dry_run:
            try:
                if not any(child.iterdir()):
                    child.rmdir()
            except OSError:
                pass  # keep directory if non-empty or busy
    return pruned


def sync_all(
    root: Path,
    *,
    include_architecture: bool | None = None,
    refresh_architecture: bool = True,
    dry_run: bool = False,
    mirror: bool = True,
) -> dict:
    """Sync all project & repo wiki spaces plus the top-level workspace Home.md."""
    cfg = config.wiki_config(root)
    inc_arch = cfg["architecture_map"] if include_architecture is None else bool(include_architecture)
    spaces = _collect_spaces(root)
    results = [
        _sync_one_space(
            root,
            sp,
            include_architecture=inc_arch,
            refresh_architecture=refresh_architecture,
            dry_run=dry_run,
        )
        for sp in spaces
    ]
    orphan_pruned = _prune_orphaned_spaces(root, {sp["slug"] for sp in spaces}, dry_run=dry_run)
    home_res = _write_workspace_home(root, spaces, dry_run=dry_run)
    mirror_res = _maybe_mirror(root, cfg, dry_run=dry_run, mirror=mirror)
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "spaces": results,
        "workspace_home": home_res,
        "created_count": sum(len(r["created"]) for r in results) + (1 if home_res["status"] == "created" else 0),
        "updated_count": sum(len(r["updated"]) for r in results) + (1 if home_res["status"] == "updated" else 0),
        "pruned_count": sum(len(r["pruned"]) for r in results) + len(orphan_pruned),
        "obsidian_mirror": mirror_res,
    }


def sync_for_object(
    root: Path,
    otype: str,
    meta: dict | None = None,
    *,
    deleted: bool = False,
) -> dict | None:
    """Automatic post-write/post-delete hook invoked during normal Stead operations.

    No-ops cleanly when ``wiki.auto_sync`` is disabled, when ``otype`` is not
    wiki-relevant (e.g. ``actor``), or when already inside a sync call.
    """
    if otype not in ("project", "repo", "document", "task", "meeting", "contribution"):
        return None
    if getattr(_SYNC_LOCAL, "active", False):
        return None
    try:
        cfg = config.wiki_config(root)
    except config.ConfigError:
        return None
    if not cfg.get("auto_sync", True):
        return None

    _SYNC_LOCAL.active = True
    try:
        spaces = _collect_spaces(root)
        meta = meta or {}
        if deleted or not meta:
            return sync_all(root, refresh_architecture=(otype == "repo"))

        matched: list[dict] = []
        if otype == "project":
            sp = _find_space(spaces, project_ref=str(meta.get("id") or ""))
            if sp:
                matched.append(sp)
        elif otype == "repo":
            sp = _find_space(
                spaces,
                project_ref=str(meta.get("project") or ""),
                repo_ref=str(meta.get("id") or ""),
            )
            if sp:
                matched.append(sp)
        else:
            proj = str(meta.get("project") or "").strip()
            repo = str(meta.get("repo") or "").strip()
            related = meta.get("related") or []
            rel_list = related if isinstance(related, list) else [related]
            seen_slugs: set[str] = set()
            for candidate_proj, candidate_repo in [
                (proj, repo),
                *[("", str(r).strip()) for r in rel_list if str(r).strip().startswith("repo-")],
            ]:
                sp = _find_space(spaces, project_ref=candidate_proj, repo_ref=candidate_repo)
                if sp and sp["slug"] not in seen_slugs:
                    seen_slugs.add(sp["slug"])
                    matched.append(sp)

        if not matched:
            return None

        inc_arch = bool(cfg.get("architecture_map", True))
        refresh_arch = otype == "repo"
        results = [
            _sync_one_space(
                root,
                sp,
                include_architecture=inc_arch,
                refresh_architecture=refresh_arch,
                dry_run=False,
            )
            for sp in matched
        ]
        home_res = _write_workspace_home(root, spaces, dry_run=False)
        mirror_res = _maybe_mirror(root, cfg, dry_run=False, mirror=True)
        return {
            "ok": True,
            "spaces": results,
            "workspace_home": home_res,
            "obsidian_mirror": mirror_res,
        }
    except (OSError, ValueError, WikiSyncError, config.ConfigError):
        return None
    finally:
        _SYNC_LOCAL.active = False


def list_spaces(root: Path) -> list[dict]:
    """Return every project/repo wiki space with on-disk page status and Obsidian URI."""
    cfg = config.wiki_config(root)
    vault_name = str(cfg.get("obsidian_vault_name") or "").strip()
    spaces = _collect_spaces(root)
    out: list[dict] = []
    for sp in spaces:
        slug = sp["slug"]
        sdir = wiki_root(root) / slug
        home = sdir / "Home.md"
        pages = sorted(p.name for p in sdir.glob("*.md")) if sdir.is_dir() else []
        out.append({
            "kind": sp["kind"],
            "id": sp["id"],
            "slug": slug,
            "title": sp["title"],
            "project_id": sp["project_id"],
            "repo_ids": sp["repo_ids"],
            "home_path": home.relative_to(root).as_posix(),
            "abs_home_path": str(home.resolve()),
            "exists": home.is_file(),
            "page_count": len(pages),
            "pages": pages,
            "obsidian_vault_name": vault_name,
        })
    return out


def wiki_sync_status(root: Path) -> dict:
    """Return full status of auto-wiki configuration, materialized spaces, and Obsidian mirror."""
    cfg = config.wiki_config(root)
    spaces = list_spaces(root)
    home = wiki_root(root) / "Home.md"
    return {
        "ok": True,
        "config": cfg,
        "wiki_dir": wiki_root(root).relative_to(root).as_posix(),
        "abs_wiki_dir": str(wiki_root(root).resolve()),
        "workspace_home": home.relative_to(root).as_posix(),
        "workspace_home_exists": home.is_file(),
        "space_count": len(spaces),
        "total_pages": sum(s["page_count"] for s in spaces) + (1 if home.is_file() else 0),
        "spaces": spaces,
    }


def enrich_space(
    root: Path,
    *,
    project_ref: str = "",
    repo_ref: str = "",
) -> dict:
    """Opt-in model-assisted wiki enrichment: draft ``Narrative.md`` using Stead's ``draft`` model.

    Never called automatically during normal writes; only runs when explicitly
    requested via ``stead wiki enrich`` or the Cockpit **Enrich with model** button.
    """
    from ctx import models

    spaces = _collect_spaces(root)
    target = _find_space(spaces, project_ref=project_ref, repo_ref=repo_ref)
    if target is None:
        raise WikiSyncError(f"wiki space not found for project={project_ref!r} repo={repo_ref!r}")

    # Ensure deterministic wiki pages are up to date first so Narrative links cleanly.
    sync_space(root, project_ref=target["project_id"], repo_ref=target["repo_ids"][0] if target["repo_ids"] else "")

    data = _gather_space_data(root, target)
    sections: list[str] = [
        f"Project/Space: {target['title']} (slug: {target['slug']}, kind: {target['kind']})",
    ]
    if target["project"] is not None:
        sections.append("## Project description\n" + target["project"][2][:2500])
    for rpath, rmeta, rbody in target["repos"]:
        sections.append(
            f"## Repo: {rmeta.get('title') or rpath.stem} (stem: {rpath.stem})\n"
            f"kind={rmeta.get('kind')} reach={rmeta.get('reach')} url={rmeta.get('url') or ''}\n"
            + rbody[:1500]
        )
    if data["decisions"]:
        sections.append(
            "## Decisions (use [[stem|Title]] links)\n"
            + "\n".join(f"- {_obj_wikilink(p, m)}: {wiki._blurb(b)}" for p, m, b in data["decisions"][:15])
        )
    if data["glossary"]:
        sections.append(
            "## Glossary\n"
            + "\n".join(f"- {_obj_wikilink(p, m)}: {wiki._blurb(b)}" for p, m, b in data["glossary"][:10])
        )
    if data["specs"]:
        sections.append(
            "## Specs\n"
            + "\n".join(
                f"- {_obj_wikilink(p, m)} ({m.get('state') or 'open'}): {wiki._blurb(b)}"
                for p, m, b in data["specs"][:15]
            )
        )
    arch_file = wiki_root(root) / target["slug"] / "Architecture.md"
    if arch_file.is_file():
        sections.append("## Architecture map\n" + arch_file.read_text(encoding="utf-8")[:3000])

    prompt = (
        "You are writing a concise, high-signal engineering onboarding and architecture narrative "
        "for a Stead Markdown wiki (Obsidian-compatible).\n"
        "Rules:\n"
        "- Use ONLY facts present in the context below. Do not invent files, APIs, or decisions.\n"
        "- Cite source records with Obsidian [[wikilinks]] exactly as provided.\n"
        "- Output clean Markdown starting with `# <Title> — Narrative`, covering: "
        "Purpose, Architecture & Key Modules, Key Decisions, Active Work, and Where to Start.\n\n"
        + "\n\n".join(sections)
    )
    try:
        drafted = models.draft(root, prompt)
    except models.ModelError as exc:
        raise WikiSyncError(str(exc)) from exc

    today = date.today().isoformat()
    slug = target["slug"]
    narrative_path = wiki_root(root) / slug / "Narrative.md"
    meta: dict = {
        "title": f"{target['title']} — Narrative",
        "generated_by": ENRICHED_BY,
        "updated": today,
        "tags": ["wiki", "stead-wiki", "narrative", slug],
    }
    if target["project_id"]:
        meta["project"] = target["project_id"]
    if target["repo_ids"]:
        meta["repo"] = target["repo_ids"][0] if len(target["repo_ids"]) == 1 else list(target["repo_ids"])

    status = _write_managed_page(narrative_path, meta=meta, generated_body=drafted, dry_run=False)
    # Re-sync space Home.md so Narrative.md is linked and mirrored to Obsidian vault if configured.
    sync_res = sync_space(
        root,
        project_ref=target["project_id"],
        repo_ref=target["repo_ids"][0] if target["repo_ids"] else "",
        refresh_architecture=False,
    )
    return {
        "ok": True,
        "slug": slug,
        "title": target["title"],
        "path": narrative_path.relative_to(root).as_posix(),
        "status": status,
        "chars": len(drafted),
        "obsidian_mirror": sync_res.get("obsidian_mirror"),
    }


_IMPORT_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".obsidian", ".trash", ".stead", ".specify",
    ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache",
    ".ruff_cache", "dist", "build", "target", ".next", ".nuxt", "coverage",
    "vendor",
})
_REPO_DOC_SUBDIRS = ("wiki", "docs", "documentation", ".github/wiki")
_REPO_ROOT_DOCS = ("ARCHITECTURE.md", "GLOSSARY.md", "CONTRIBUTING.md", "README.md")
_IMPORT_MAX_BYTES = 256 * 1024
_IMPORT_EXTS = frozenset({".md", ".markdown"})


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _humanize_stem(stem: str) -> str:
    clean = re.sub(r"[-_]+", " ", str(stem or "").strip()).strip()
    if not clean:
        return "Untitled"
    return clean[0].upper() + clean[1:]


def _extract_doc_title(meta: dict, body: str, fallback_stem: str) -> str:
    raw_title = str(meta.get("title") or "").strip()
    if raw_title:
        return raw_title[:200]
    for line in (body or "").splitlines():
        m = re.match(r"^#\s+(.+)$", line.strip())
        if m:
            found = m.group(1).strip()
            if found:
                return found[:200]
    return _humanize_stem(fallback_stem)[:200]


def _classify_import_tags(rel_label: str, existing_tags: object, space_slug: str) -> list[str]:
    parts = [p.lower() for p in Path(rel_label).parts]
    stem_l = Path(rel_label).stem.lower()
    tags: list[str] = ["imported-wiki", f"wiki-source:{space_slug}"]

    if (
        any(p in ("adr", "adrs", "decision", "decisions") for p in parts[:-1])
        or stem_l.startswith(("adr-", "adr_", "decision-"))
        or stem_l in ("adr", "decisions")
    ):
        tags.append("decision")
    if (
        any(p in ("glossary", "vocabulary", "terms") for p in parts[:-1])
        or "glossary" in stem_l
        or "vocabulary" in stem_l
    ):
        tags.append("glossary")
    if (
        any(p in ("architecture", "design") for p in parts[:-1])
        or "architecture" in stem_l
    ):
        tags.append("architecture")

    raw_existing = existing_tags if isinstance(existing_tags, list) else ([existing_tags] if existing_tags else [])
    for t in raw_existing:
        s = str(t or "").strip()
        if s and s.lower() not in {x.lower() for x in tags}:
            tags.append(s)
    return tags


def _walk_markdown_dir(base_dir: Path, anchor: Path, *, rel_prefix: str = "", max_files: int = 100) -> list[tuple[Path, str]]:
    """Collect regular, non-symlink Markdown files under ``base_dir`` bounded by ``max_files``."""
    out: list[tuple[Path, str]] = []
    if not base_dir.is_dir() or base_dir.is_symlink():
        return out
    try:
        resolved_base = base_dir.resolve()
        if not resolved_base.is_relative_to(anchor):
            return out
    except OSError:
        return out

    stack = [resolved_base]
    while stack and len(out) < max_files:
        cur = stack.pop(0)
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        subdirs: list[Path] = []
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name.lower() in _IMPORT_SKIP_DIRS or entry.name.startswith("."):
                    continue
                subdirs.append(entry)
            elif entry.is_file() and entry.suffix.lower() in _IMPORT_EXTS:
                try:
                    if not entry.resolve().is_relative_to(anchor):
                        continue
                    size = entry.stat().st_size
                except OSError:
                    continue
                if size == 0 or size > _IMPORT_MAX_BYTES:
                    continue
                rel_inner = entry.relative_to(resolved_base).as_posix()
                rel_label = f"{rel_prefix}/{rel_inner}" if rel_prefix else rel_inner
                out.append((entry, rel_label))
                if len(out) >= max_files:
                    break
        stack.extend(subdirs)
    return out


def discover_repo_docs(code_dir: Path, *, max_files: int = 100) -> list[tuple[Path, str]]:
    """Discover existing wiki/docs Markdown files inside a linked repository checkout."""
    if not code_dir.is_dir() or code_dir.is_symlink():
        return []
    anchor = code_dir.resolve()
    found: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    for sub in _REPO_DOC_SUBDIRS:
        if len(found) >= max_files:
            break
        sub_dir = anchor / sub
        if sub_dir.is_dir() and not sub_dir.is_symlink():
            for fp, rel in _walk_markdown_dir(sub_dir, anchor, rel_prefix=sub, max_files=max_files - len(found)):
                if fp not in seen:
                    seen.add(fp)
                    found.append((fp, rel))

    for root_name in _REPO_ROOT_DOCS:
        if len(found) >= max_files:
            break
        candidate = anchor / root_name
        if not candidate.is_file() or candidate.is_symlink():
            continue
        try:
            if not candidate.resolve().is_relative_to(anchor):
                continue
            size = candidate.stat().st_size
        except OSError:
            continue
        if 0 < size <= _IMPORT_MAX_BYTES and candidate not in seen:
            seen.add(candidate)
            found.append((candidate, root_name))

    return found


def discover_source_docs(source_path: Path, *, max_files: int = 100) -> list[tuple[Path, str]]:
    """Discover Markdown files from an explicit local wiki directory or single ``.md`` file."""
    src = Path(source_path).expanduser()
    if src.is_symlink():
        raise WikiSyncError(f"refusing to import from symbolic link: {src}")
    if src.is_file():
        if src.suffix.lower() not in _IMPORT_EXTS:
            raise WikiSyncError(f"wiki import source must be a directory or Markdown file: {src}")
        size = src.stat().st_size
        if size == 0:
            return []
        if size > _IMPORT_MAX_BYTES:
            raise WikiSyncError(f"Markdown file exceeds {_IMPORT_MAX_BYTES // 1024} KB import limit: {src.name}")
        return [(src.resolve(), src.name)]
    if not src.is_dir():
        raise WikiSyncError(f"wiki import source not found: {src}")
    anchor = src.resolve()
    return _walk_markdown_dir(anchor, anchor, rel_prefix="", max_files=max_files)


def _find_existing_imported_doc(
    root: Path,
    *,
    source_path: str,
    project_id: str,
    repo_ids: set[str],
) -> tuple[Path, dict, str] | None:
    for path, meta, body in objects.iter_objects(root, "document"):
        if str(meta.get("source_path") or "").strip() != source_path:
            continue
        doc_proj = str(meta.get("project") or "").strip()
        doc_repo = str(meta.get("repo") or "").strip()
        if (project_id and doc_proj == project_id) or (doc_repo and doc_repo in repo_ids):
            return path, meta, body
    return None


def _alloc_doc_path(root: Path, space_slug: str, rel_label: str) -> tuple[str, Path]:
    stem_part = re.sub(r"\.(?:md|markdown)$", "", rel_label, flags=re.IGNORECASE)
    base = _safe_slug(f"{space_slug}-{stem_part}", fallback=f"{space_slug}-doc")[:80]
    folder = root / "context" / "documents"
    folder.mkdir(parents=True, exist_ok=True)
    cand = base
    idx = 2
    while (folder / f"{cand}.md").exists():
        cand = f"{base[:74]}-{idx}"
        idx += 1
    return f"document-{cand}", folder / f"{cand}.md"


def import_wiki(
    root: Path,
    *,
    project_ref: str = "",
    repo_ref: str = "",
    source: str | Path | None = None,
    overwrite: bool = False,
    max_files: int = 100,
    dry_run: bool = False,
    mirror: bool = True,
) -> dict:
    """Import an existing Markdown wiki or repository docs folder into Stead and sync its wiki space.

    Accepts either an explicit local folder/file via ``source`` (for example a
    cloned GitHub ``.wiki`` repo, an existing Obsidian project folder, or a
    ``docs/`` export) OR, when ``source`` is omitted, auto-discovers existing
    ``wiki/``, ``docs/``, and root docs from a linked repo's ``code_path``.
    """
    spaces = _collect_spaces(root)
    target = _find_space(spaces, project_ref=project_ref, repo_ref=repo_ref)
    if target is None:
        raise WikiSyncError(f"wiki space not found for project={project_ref!r} repo={repo_ref!r}")

    limit = max(1, min(int(max_files or 100), 500))
    source_label = ""
    candidates: list[tuple[Path, str]] = []
    if source is not None and str(source).strip():
        src_path = Path(str(source).strip()).expanduser()
        resolved_root = root.resolve()
        try:
            src_resolved = src_path.resolve()
        except OSError as exc:
            raise WikiSyncError(f"invalid import source path: {exc}") from exc
        if src_resolved == resolved_root or (resolved_root / "context") in (src_resolved, *src_resolved.parents):
            raise WikiSyncError("refusing to import Stead's own context/ directory into itself")
        candidates = discover_source_docs(src_path, max_files=limit)
        source_label = str(src_resolved)
    else:
        for _rp, rm, _rb in target["repos"]:
            raw_code = str(rm.get("code_path") or "").strip()
            if not raw_code:
                continue
            cdir = Path(raw_code).expanduser()
            if cdir.is_dir():
                candidates = discover_repo_docs(cdir, max_files=limit)
                source_label = str(cdir.resolve())
                break
        if not source_label:
            raise WikiSyncError(
                "pass --source PATH (or link a local repo code_path first) to import an existing wiki"
            )

    today = date.today().isoformat()
    slug = target["slug"]
    project_id = target["project_id"]
    repo_ids = set(target["repo_ids"])
    primary_repo = target["repo_ids"][0] if target["repo_ids"] else ""

    imported: list[dict] = []
    updated: list[dict] = []
    skipped_unchanged: list[str] = []
    conflicts: list[dict] = []

    prev_active = getattr(_SYNC_LOCAL, "active", False)
    _SYNC_LOCAL.active = True
    try:
        from ctx.actors import stamp

        for file_path, rel_label in candidates:
            try:
                raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not raw_text.strip():
                continue
            try:
                src_meta, src_body = frontmatter.parse(raw_text)
            except ValueError:
                src_meta, src_body = {}, raw_text
            if str(src_meta.get("generated_by") or "").strip() in (GENERATED_BY, ENRICHED_BY):
                continue

            clean_body = (src_body or "").strip()
            if not clean_body:
                continue
            body_text = clean_body + "\n"
            src_sha = _sha256_text(raw_text)
            body_sha = _sha256_text(body_text)
            title = _extract_doc_title(src_meta, clean_body, Path(rel_label).stem)
            tags = _classify_import_tags(rel_label, src_meta.get("tags"), slug)

            existing = _find_existing_imported_doc(
                root, source_path=rel_label, project_id=project_id, repo_ids=repo_ids,
            )
            if existing is not None:
                ex_path, ex_meta, ex_body = existing
                if str(ex_meta.get("source_sha") or "") == src_sha:
                    skipped_unchanged.append(rel_label)
                    continue
                prior_body_sha = str(ex_meta.get("imported_body_sha") or "")
                current_body_sha = _sha256_text((ex_body or "").strip() + "\n")
                if not overwrite and prior_body_sha and current_body_sha != prior_body_sha:
                    conflicts.append({
                        "source": rel_label,
                        "id": str(ex_meta.get("id") or ex_path.stem),
                        "reason": "local Stead document was edited; pass --overwrite to replace",
                    })
                    continue
                new_meta = dict(ex_meta)
                new_meta["title"] = title
                new_meta["updated"] = today
                new_meta["tags"] = tags
                new_meta["source_sha"] = src_sha
                new_meta["imported_body_sha"] = body_sha
                stamp(root, new_meta)
                if not dry_run:
                    objects.write_object(root, "document", ex_path, new_meta, body_text)
                updated.append({
                    "id": str(new_meta.get("id") or ex_path.stem),
                    "title": title,
                    "source": rel_label,
                    "path": ex_path.relative_to(root).as_posix(),
                })
                continue

            doc_id, doc_path = _alloc_doc_path(root, slug, rel_label)
            doc_meta: dict = {
                "id": doc_id,
                "type": "document",
                "title": title,
                "created": today,
                "updated": today,
                "tags": tags,
                "source_path": rel_label,
                "source_sha": src_sha,
                "imported_body_sha": body_sha,
            }
            if project_id:
                doc_meta["project"] = project_id
            if primary_repo:
                doc_meta["repo"] = primary_repo
                doc_meta["related"] = [primary_repo]
            stamp(root, doc_meta)
            if not dry_run:
                objects.write_object(root, "document", doc_path, doc_meta, body_text)
            imported.append({
                "id": doc_id,
                "title": title,
                "source": rel_label,
                "path": doc_path.relative_to(root).as_posix(),
            })
    finally:
        _SYNC_LOCAL.active = prev_active

    sync_res = None
    if not dry_run and (imported or updated or not (wiki_root(root) / slug / "Home.md").is_file()):
        sync_res = sync_space(
            root,
            project_ref=project_id,
            repo_ref=primary_repo,
            dry_run=False,
            mirror=mirror,
        )

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "slug": slug,
        "title": target["title"],
        "source": source_label,
        "discovered_count": len(candidates),
        "imported_count": len(imported),
        "updated_count": len(updated),
        "unchanged_count": len(skipped_unchanged),
        "conflict_count": len(conflicts),
        "imported": imported,
        "updated": updated,
        "conflicts": conflicts,
        "sync": sync_res,
    }


def create_or_import_wiki(
    root: Path,
    *,
    title: str = "",
    project_ref: str = "",
    repo_ref: str = "",
    source: str | Path | None = None,
    overwrite: bool = False,
    max_files: int = 100,
    dry_run: bool = False,
    mirror: bool = True,
) -> dict:
    """Create a new wiki space (and project if ``title`` is given) or import an existing wiki folder."""
    created_project = ""
    proj_ref = (project_ref or "").strip()
    r_ref = (repo_ref or "").strip()
    clean_title = (title or "").strip()

    if not proj_ref and not r_ref:
        if not clean_title:
            raise WikiSyncError("provide --title to create a new project wiki, or --project / --repo for an existing one")
        if len(clean_title) > 200:
            raise WikiSyncError("title must be at most 200 characters")
        today = date.today().isoformat()
        slug = _safe_slug(clean_title, fallback="project")
        folder = root / "context" / "projects"
        folder.mkdir(parents=True, exist_ok=True)
        cand = slug
        idx = 2
        while (folder / f"{cand}.md").exists():
            cand = f"{slug}-{idx}"
            idx += 1
        proj_id = f"project-{cand}"
        proj_path = folder / f"{cand}.md"
        meta = {
            "id": proj_id,
            "type": "project",
            "title": clean_title,
            "created": today,
            "updated": today,
            "status": "active",
        }
        from ctx.actors import stamp
        stamp(root, meta)
        if not dry_run:
            objects.write_object(root, "project", proj_path, meta, f"# {clean_title}\n")
        else:
            discovered = []
            if source is not None and str(source).strip():
                discovered = discover_source_docs(Path(str(source).strip()).expanduser(), max_files=max_files)
            return {
                "ok": True,
                "mode": "import" if source else "create",
                "dry_run": True,
                "created_project": proj_id,
                "slug": cand,
                "title": clean_title,
                "home": f"context/wiki/{cand}/Home.md",
                "discovered_count": len(discovered),
                "imported_count": len(discovered),
                "updated_count": 0,
                "unchanged_count": 0,
                "conflict_count": 0,
            }
        proj_ref = proj_id
        created_project = proj_id

    if source is not None and str(source).strip():
        imp = import_wiki(
            root,
            project_ref=proj_ref,
            repo_ref=r_ref,
            source=source,
            overwrite=overwrite,
            max_files=max_files,
            dry_run=dry_run,
            mirror=mirror,
        )
        imp["created_project"] = created_project
        imp["mode"] = "import"
        return imp

    sync_res = sync_space(
        root,
        project_ref=proj_ref,
        repo_ref=r_ref,
        dry_run=dry_run,
        mirror=mirror,
    )
    sp = sync_res["spaces"][0] if sync_res.get("spaces") else {}
    return {
        "ok": True,
        "mode": "create",
        "dry_run": bool(dry_run),
        "created_project": created_project,
        "slug": sp.get("slug", ""),
        "title": sp.get("title", clean_title),
        "home": sp.get("home", ""),
        "sync": sync_res,
    }
