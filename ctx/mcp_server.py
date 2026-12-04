"""Built-in stdlib-only MCP stdio server (``python -m stead mcp``).

Exposes Stead's markdown context, budgeted bundles, timeline, relation graph,
project status, doctor checks, and MCP resources (``stead://repos``,
``stead://repo/<id>``, ``stead://wiki/<repo>/<page>``) to external coding
agents (Claude Code, Codex, Cursor, Windsurf, Antigravity, Hermes) over
JSON-RPC 2.0 stdio with zero third-party SDK dependencies.

Read-only by default (``allow_writes=False``). Opt-in ``--allow-writes``
unlocks safe governance-preserving write tools (``inbox_capture``,
``propose_decision``, ``task_set_status``) which write only to ``inbox/`` or
update existing task statuses — never modifying canonical docs or running shell
commands.
"""

from __future__ import annotations

import html
import io
import json
import shutil
import sys
from pathlib import Path
from typing import BinaryIO

from ctx import __version__, bundle, doctor, frontmatter, graph, objects, wiki

PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2026-07-28")
SUPPORTED_CLIENTS = ("claude-code", "cursor", "codex", "windsurf", "antigravity")

READ_ONLY_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
SAFE_WRITE_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}
OBJECT_OUTPUT_SCHEMA: dict[str, str] = {"type": "object"}

TOOLS_SPEC: list[dict] = [
    {
        "name": "context_search",
        "description": "Read-only FTS5 BM25 + substring search across Stead markdown context objects. Supports single or multi-repo federation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text."},
                "repo": {"type": "string", "description": "Optional single repo id/slug filter."},
                "repos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of repo ids/slugs for cross-repo federated search.",
                },
                "global": {
                    "type": "boolean",
                    "description": "Include mounted peer .stead/ workspaces (default false).",
                },
                "limit": {"type": "integer", "description": "Max results (default 20)."},
            },
            "required": ["query"],
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "context_bundle",
        "description": "Assemble a budgeted, provenance-tagged two-tier context bundle for a contribution/spec.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contribution": {"type": "string", "description": "Contribution id or slug."},
                "budget": {"type": "integer", "description": "Max characters (default 12000)."},
                "include_private": {"type": "boolean", "description": "Allow private documents (default false for OSS safety)."},
            },
            "required": ["contribution"],
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "context_timeline",
        "description": "Chronological timeline across context objects, runs, and events. Supports cross-repo federation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {"type": "string", "description": "Optional YYYY-MM-DD lower bound."},
                "repo": {"type": "string", "description": "Optional single repo id/slug."},
                "repos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of repo ids/slugs for federated timeline.",
                },
                "global": {
                    "type": "boolean",
                    "description": "Include mounted peer .stead/ workspaces (default false).",
                },
                "kind": {"type": "string", "description": "Optional kind filter (project, task, document, meeting, repo, contribution, run, event)."},
                "limit": {"type": "integer", "description": "Max entries (default 30)."},
            },
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "context_read",
        "description": "Read full frontmatter and markdown body of one context object by id+type or context-relative path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Object id or slug."},
                "type": {"type": "string", "description": "Object type (project, task, document, meeting, repo, contribution, actor)."},
                "path": {"type": "string", "description": "Optional repo-relative path under context/."},
            },
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "context_graph",
        "description": "Traverse incoming and outgoing frontmatter relations (including cross-repo links) up to N hops from an object.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Starting object id or slug."},
                "depth": {"type": "integer", "description": "Traversal hop depth 1..5 (default 2)."},
            },
            "required": ["id"],
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "status",
        "description": "Project rollup: task counts by status, linked documents/meetings count, and recent factory runs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project id or slug."},
            },
            "required": ["project"],
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "doctor",
        "description": "Run read-only frontmatter, relation, date, index, and optional context-drift lint checks across the Stead workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drift": {
                    "type": "boolean",
                    "description": "Include dead path, dead symbol, and supersession drift checks (default false; disabled in --public-only mode).",
                },
                "repo": {
                    "type": "string",
                    "description": "Optional repo id/slug filter when drift=true.",
                },
            },
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
]

VERIFICATION_TOOLS_SPEC: list[dict] = [
    {
        "name": "slop_check",
        "description": "Run deterministic anti-slop checks on a contribution build diff, a workspace/repo-anchored file path, or inline snippet text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contribution": {"type": "string", "description": "Optional contribution id or slug whose build branch diff should be checked."},
                "path": {"type": "string", "description": "Optional file path inside the Stead workspace or a registered repo checkout (disabled in --public-only mode)."},
                "text": {"type": "string", "description": "Optional inline source text snippet to scan without reading disk."},
                "rel_path": {"type": "string", "description": "Optional relative filename hint when scanning inline text (default snippet.py)."},
            },
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "test_quality_check",
        "description": "Run deterministic hollow-test and tautological-assertion checks on a contribution branch diff, a workspace/repo-anchored test file, or a unified diff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contribution": {"type": "string", "description": "Optional contribution id or slug whose build branch diff should be checked."},
                "path": {"type": "string", "description": "Optional test file path inside the Stead workspace or a registered repo checkout (disabled in --public-only mode)."},
                "diff": {"type": "string", "description": "Optional inline unified git diff text to inspect."},
            },
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "spec_validate",
        "description": "Validate a contribution spec's acceptance criteria, deterministic gate flags, and SHA-256 body approval state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contribution": {"type": "string", "description": "Contribution/spec id or slug."},
            },
            "required": ["contribution"],
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "metrics_summary",
        "description": "Collect deterministic dogfood build, review, failure, and spend metrics from durable build records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Optional repo id/slug filter."},
                "since": {"type": "string", "description": "Optional YYYY-MM-DD lower bound."},
            },
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
]

WRITE_TOOLS_SPEC: list[dict] = [
    {
        "name": "inbox_capture",
        "description": "Capture an unsorted note into inbox/ without modifying canonical context/ documents.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short note title."},
                "body": {"type": "string", "description": "Optional note body text."},
                "kind": {"type": "string", "description": "Optional note kind tag (e.g. note, idea, bug)."},
            },
            "required": ["title"],
        },
        "annotations": dict(SAFE_WRITE_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "propose_decision",
        "description": "Write a structured ADR/decision proposal into inbox/ for human triage (never writes directly to context/documents/).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Decision title."},
                "summary": {"type": "string", "description": "Decision summary, context, and rationale."},
                "repo": {"type": "string", "description": "Optional related repo id or slug."},
                "project": {"type": "string", "description": "Optional related project id or slug."},
            },
            "required": ["title", "summary"],
        },
        "annotations": dict(SAFE_WRITE_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
    {
        "name": "task_set_status",
        "description": "Update an existing task's status (to-do, doing, done, blocked) across markdown and SQLite index.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Task id or slug."},
                "status": {
                    "type": "string",
                    "enum": ["to-do", "doing", "done", "blocked"],
                    "description": "New task status.",
                },
            },
            "required": ["id", "status"],
        },
        "annotations": dict(SAFE_WRITE_ANNOTATIONS),
        "outputSchema": dict(OBJECT_OUTPUT_SCHEMA),
    },
]

WRITE_TOOL_NAMES = frozenset(t["name"] for t in WRITE_TOOLS_SPEC)


def list_tools(*, allow_writes: bool = False, include_v2: bool = True) -> list[dict]:
    """Return MCP tool definitions, including write tools only when ``allow_writes=True``."""
    tools = list(TOOLS_SPEC)
    if include_v2:
        tools.extend(VERIFICATION_TOOLS_SPEC)
    if allow_writes:
        tools.extend(WRITE_TOOLS_SPEC)
    return tools


def _object_visibility(otype: str, meta: dict) -> str:
    default_vis = "public" if otype in ("repo", "contribution") else "private"
    return str(meta.get("visibility") or default_vis).strip().lower()


def _visible_repos(root: Path, *, public_only: bool) -> list[tuple[Path, dict, str]]:
    repos: list[tuple[Path, dict, str]] = []
    for path, meta, body in objects.iter_objects(root, "repo"):
        if public_only and _object_visibility("repo", meta) != "public":
            continue
        repos.append((path, meta, body))
    repos.sort(key=lambda item: str(item[1].get("id") or item[0].stem))
    return repos


def _check_contribution_public_only(root: Path, meta: dict, *, label: str = "private contributions") -> None:
    if _object_visibility("contribution", meta) != "public":
        raise PermissionError(f"{label} are hidden in --public-only mode")
    repo_id = str(meta.get("repo") or "").strip()
    if repo_id:
        rfound = objects.find(root, "repo", repo_id)
        if rfound is not None and _object_visibility("repo", rfound[1]) != "public":
            raise PermissionError(f"{label} are hidden in --public-only mode")


def _visible_contributions(root: Path, *, public_only: bool) -> list[tuple[Path, dict, str]]:
    items: list[tuple[Path, dict, str]] = []
    for path, meta, body in objects.iter_objects(root, "contribution"):
        if public_only:
            try:
                _check_contribution_public_only(root, meta)
            except PermissionError:
                continue
        items.append((path, meta, body))
    items.sort(key=lambda item: str(item[1].get("id") or item[0].stem))
    return items


RESOURCE_TEMPLATES: list[dict] = [
    {
        "uriTemplate": "stead://repo/{repo}",
        "name": "Stead Repository",
        "description": "Markdown metadata and notes for a repository by repo ID.",
        "mimeType": "text/markdown",
    },
    {
        "uriTemplate": "stead://wiki/{repo}/{+page}",
        "name": "Stead Wiki Page",
        "description": "Generated repository wiki page (e.g. home, overview, specs/<id>, decisions/<id>).",
        "mimeType": "text/markdown",
    },
    {
        "uriTemplate": "stead://ui/spec/{contribution}",
        "name": "Spec Review Card (MCP App)",
        "description": "Self-contained offline interactive HTML card rendering a contribution spec, criteria checklist, gate flags, and approval state.",
        "mimeType": "text/html",
    },
]


def list_resource_templates() -> list[dict]:
    """Return MCP resource URI template descriptors."""
    return [dict(tpl) for tpl in RESOURCE_TEMPLATES]


def list_resources(root: Path, *, public_only: bool = False) -> list[dict]:
    """Return MCP resource descriptors visible in this mode."""
    resources: list[dict] = [
        {
            "uri": "stead://repos",
            "name": "Stead Repositories",
            "description": "JSON summary of visible repositories in this Stead workspace.",
            "mimeType": "application/json",
        }
    ]
    for path, meta, _body in _visible_repos(root, public_only=public_only):
        repo_id = str(meta.get("id") or path.stem)
        title = str(meta.get("title") or repo_id)
        resources.append({
            "uri": f"stead://repo/{repo_id}",
            "name": f"Repo: {title}",
            "description": f"Markdown metadata and notes for repository {repo_id}.",
            "mimeType": "text/markdown",
        })
        resources.append({
            "uri": f"stead://wiki/{repo_id}/home",
            "name": f"Wiki Home: {title}",
            "description": f"Generated wiki home space summary for repository {repo_id}.",
            "mimeType": "text/markdown",
        })
    return resources


def _public_tree_item_visible(root: Path, slug: str) -> bool:
    group, _, object_id = slug.partition("/")
    if not object_id:
        return group in ("specs",)
    if group == "specs":
        found = objects.find(root, "contribution", object_id)
        return found is not None and _object_visibility("contribution", found[1]) == "public"
    if group in ("decisions", "glossary"):
        found = objects.find(root, "document", object_id)
        return found is not None and _object_visibility("document", found[1]) == "public"
    return False


def _render_wiki_home(root: Path, repo_id: str, rmeta: dict, rbody: str, *, public_only: bool) -> str:
    try:
        idx = wiki.index(root, repo_id)
    except wiki.WikiError as exc:
        raise ValueError(str(exc)) from exc
    repo_info = idx["repo"]
    lines = [f"# {repo_info['title']} — Wiki Home", ""]
    summary = str(idx.get("summary") or "").strip()
    if public_only:
        proj_id = str(rmeta.get("project") or "")
        pfound = objects.find(root, "project", proj_id) if proj_id else None
        if pfound is not None and _object_visibility("project", pfound[1]) != "public":
            summary = wiki._first_paragraph(rbody)
    if summary:
        lines.extend([summary, ""])
    lines.append(f"- Repo ID: `{repo_id}`")
    lines.append(f"- Kind: `{repo_info.get('kind') or 'oss'}` · Status: `{repo_info.get('status') or 'active'}`")
    if repo_info.get("url"):
        lines.append(f"- URL: {repo_info['url']}")
    counts = idx.get("counts") or {}
    if not public_only:
        lines.extend([
            "",
            "## Counts",
            f"- Open specs: {counts.get('specs_open', 0)}",
            f"- Decisions: {counts.get('decisions', 0)}",
            f"- Open tasks: {counts.get('tasks_open', 0)}",
            f"- Merged PRs: {counts.get('merged', 0)}",
            f"- Open change requests: {counts.get('requests_open', 0)}",
        ])
    tree_lines: list[str] = []
    for node in idx.get("tree") or []:
        children = node.get("children") or []
        if public_only:
            children = [ch for ch in children if _public_tree_item_visible(root, ch["slug"])]
            if node["slug"] not in ("specs",) and not children:
                continue
        tree_lines.append(f"- **{node['title']}** (`stead://wiki/{repo_id}/{node['slug']}`)")
        for ch in children:
            tree_lines.append(f"  - [{ch['title']}](stead://wiki/{repo_id}/{ch['slug']})")
    if tree_lines:
        lines.extend(["", "## Pages", *tree_lines])
    return "\n".join(lines).strip() + "\n"


def _enforce_wiki_page_public_only(
    root: Path, rmeta: dict, page_ref: str, pg: dict,
) -> None:
    group = page_ref.split("/", 1)[0]
    has_id = "/" in page_ref
    stype = str(pg.get("source_type") or "")
    sid = str(pg.get("source_id") or "")
    if stype and sid:
        sfound = objects.find(root, stype, sid)
        if sfound is not None and _object_visibility(stype, sfound[1]) != "public":
            raise PermissionError("private wiki pages are hidden in --public-only mode")
        if group == "overview":
            proj_id = str(rmeta.get("project") or "")
            if proj_id:
                pfound = objects.find(root, "project", proj_id)
                if pfound is not None and _object_visibility("project", pfound[1]) != "public":
                    raise PermissionError("private wiki overview is hidden in --public-only mode")
        return
    if has_id:
        return
    if group == "specs":
        kept = []
        for ch in pg.get("children") or []:
            cid = ch["slug"].split("/", 1)[1]
            cf = objects.find(root, "contribution", cid)
            if cf is not None and _object_visibility("contribution", cf[1]) == "public":
                kept.append(ch)
        pg["children"] = kept
        return
    if group in ("decisions", "glossary"):
        kept = []
        for ch in pg.get("children") or []:
            did = ch["slug"].split("/", 1)[1]
            df = objects.find(root, "document", did)
            if df is not None and _object_visibility("document", df[1]) == "public":
                kept.append(ch)
        if not kept and (pg.get("children") or rmeta.get("project")):
            raise PermissionError("private wiki pages are hidden in --public-only mode")
        pg["children"] = kept
        return
    raise PermissionError("private wiki pages are hidden in --public-only mode")


def read_resource(root: Path, uri: str, *, public_only: bool = False) -> dict:
    """Read one ``stead://`` MCP resource, enforcing ``public_only`` visibility."""
    raw_uri = str(uri or "").strip()
    if not raw_uri:
        raise ValueError("resource uri is required")

    if raw_uri == "stead://repos":
        rows = []
        for path, meta, _body in _visible_repos(root, public_only=public_only):
            rows.append({
                "id": str(meta.get("id") or path.stem),
                "title": str(meta.get("title") or path.stem),
                "kind": str(meta.get("kind") or "oss"),
                "status": str(meta.get("status") or "active"),
                "url": str(meta.get("url") or ""),
                "project": str(meta.get("project") or ""),
                "default_branch": str(meta.get("default_branch") or ""),
                "visibility": _object_visibility("repo", meta),
                "updated": str(meta.get("updated") or ""),
            })
        return {
            "uri": "stead://repos",
            "mimeType": "application/json",
            "text": json.dumps({"repos": rows, "count": len(rows)}, indent=2, ensure_ascii=False),
        }

    if raw_uri.startswith("stead://repo/"):
        repo_ref = raw_uri[len("stead://repo/"):].strip("/")
        if not repo_ref or "/" in repo_ref:
            raise ValueError(f"invalid repo resource URI: {raw_uri}")
        found = objects.find(root, "repo", repo_ref)
        if found is None:
            raise ValueError(f"repo not found: {repo_ref}")
        _path, meta, body = found
        if public_only and _object_visibility("repo", meta) != "public":
            raise PermissionError("private repo resources are hidden in --public-only mode")
        return {
            "uri": raw_uri,
            "mimeType": "text/markdown",
            "text": frontmatter.dumps(meta, body),
        }

    if raw_uri.startswith("stead://wiki/"):
        rest = raw_uri[len("stead://wiki/"):].strip("/")
        repo_ref, _, page_ref = rest.partition("/")
        repo_ref = repo_ref.strip()
        page_ref = page_ref.strip() or "home"
        if not repo_ref:
            raise ValueError(f"invalid wiki resource URI: {raw_uri}")
        found_repo = objects.find(root, "repo", repo_ref)
        if found_repo is None:
            raise ValueError(f"repo not found: {repo_ref}")
        rpath, rmeta, rbody = found_repo
        repo_id = str(rmeta.get("id") or rpath.stem)
        if public_only and _object_visibility("repo", rmeta) != "public":
            raise PermissionError("private wiki resources are hidden in --public-only mode")
        if page_ref == "home":
            return {
                "uri": raw_uri,
                "mimeType": "text/markdown",
                "text": _render_wiki_home(root, repo_id, rmeta, rbody, public_only=public_only),
            }
        try:
            data = wiki.page(root, repo_id, page_ref)
        except wiki.WikiError as exc:
            raise ValueError(str(exc)) from exc
        pg = data["page"]
        if public_only:
            _enforce_wiki_page_public_only(root, rmeta, page_ref, pg)
        lines = [f"# {pg['title']}", ""]
        if pg.get("markdown"):
            lines.append(str(pg["markdown"]).strip())
        if pg.get("children"):
            lines.extend(["", "## Pages", ""])
            for ch in pg["children"]:
                meta_txt = f" — {ch['meta']}" if ch.get("meta") else ""
                lines.append(f"- [{ch['title']}](stead://wiki/{repo_id}/{ch['slug']}){meta_txt}")
        return {
            "uri": raw_uri,
            "mimeType": "text/markdown",
            "text": "\n".join(lines).strip() + "\n",
        }

    if raw_uri.startswith("stead://ui/spec/"):
        contrib_ref = raw_uri[len("stead://ui/spec/"):].strip("/")
        if not contrib_ref or "/" in contrib_ref:
            raise ValueError(f"invalid spec UI resource URI: {raw_uri}")
        found_c = objects.find(root, "contribution", contrib_ref)
        if found_c is None:
            raise ValueError(f"contribution not found: {contrib_ref}")
        cpath, cmeta, cbody = found_c
        if public_only:
            _check_contribution_public_only(root, cmeta, label="private spec UI resources")
        return {
            "uri": raw_uri,
            "mimeType": "text/html",
            "text": _render_spec_card_html(cpath, cmeta, cbody),
        }

    raise ValueError(f"unknown resource URI: {raw_uri}")


def _evaluate_spec(path: Path, meta: dict, body: str) -> dict:
    from ctx import factory
    from ctx import spec as spec_mod

    cid = str(meta.get("id") or path.stem)
    profile = str(meta.get("profile") or "standard").strip().lower()
    if profile not in factory.SPEC_PROFILES:
        profile = "standard"
    description, criteria = factory.split_spec(body)
    plan = factory.spec_plan(body)
    flags = factory.spec_flags(description, criteria, plan=plan, profile=profile)
    problems = spec_mod.readiness_problems(body, profile=profile)
    approved = False
    approval_error = ""
    try:
        spec_mod.require_approval(meta, body)
        approved = True
    except spec_mod.SpecError as exc:
        approval_error = str(exc)
    if approved:
        approval_state = "approved"
    elif meta.get(spec_mod.APPROVAL_KEY):
        approval_state = "stale"
    else:
        approval_state = "unapproved"
    stage = str(meta.get("stage") or meta.get("status") or "open")
    return {
        "ok": (not flags) and approved,
        "ready_to_approve": not flags,
        "id": cid,
        "title": str(meta.get("title") or path.stem),
        "repo": str(meta.get("repo") or ""),
        "kind": str(meta.get("kind") or ""),
        "stage": stage,
        "profile": profile,
        "description": description,
        "criteria_count": len(criteria),
        "criteria": [{"done": done, "text": text} for done, text in criteria],
        "flags": flags,
        "problems": problems,
        "approved": approved,
        "approval_state": approval_state,
        "approval_note": spec_mod.approval_note(meta, body),
        "approval_error": approval_error,
        "spec_approved": str(meta.get(spec_mod.APPROVED_KEY) or ""),
    }


def _render_spec_card_html(path: Path, meta: dict, body: str) -> str:
    """Render a self-contained, offline interactive HTML spec review card."""
    info = _evaluate_spec(path, meta, body)
    esc = html.escape
    title = esc(info["title"], quote=True)
    cid = esc(info["id"], quote=True)
    repo = esc(info["repo"] or "unassigned", quote=True)
    stage = esc(info["stage"], quote=True)
    profile = esc(info["profile"], quote=True)
    approval_state = esc(info["approval_state"], quote=True)
    approval_note = esc(info["approval_note"], quote=True)
    desc_preview = esc((info["description"] or "").strip()[:800], quote=True)

    criteria_items = info["criteria"]
    done_count = sum(1 for item in criteria_items if item["done"])
    total_count = len(criteria_items)
    if criteria_items:
        criteria_html = "\n".join(
            f'      <li class="crit-item">'
            f'<label><input type="checkbox" class="crit-box"'
            f'{" checked" if item["done"] else ""}> '
            f'<span>{esc(item["text"], quote=True)}</span></label></li>'
            for item in criteria_items
        )
    else:
        criteria_html = '      <li class="empty">No acceptance criteria defined yet.</li>'

    if info["flags"]:
        flags_html = "\n".join(
            f'      <span class="pill flag">{esc(flag, quote=True)}</span>'
            for flag in info["flags"]
        )
        problems_html = (
            '<ul class="problems">\n'
            + "\n".join(f"      <li>{esc(p, quote=True)}</li>" for p in info["problems"])
            + "\n    </ul>"
        )
    else:
        flags_html = '      <span class="pill ok">all-gates-clear</span>'
        problems_html = '<p class="muted">All deterministic spec readiness gates passed.</p>'

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{title} — Stead Spec Card</title>\n"
        "  <style>\n"
        "    :root { color-scheme: light dark; font-family: system-ui, -apple-system, sans-serif; }\n"
        "    body { margin: 0; padding: 16px; background: Canvas; color: CanvasText; }\n"
        "    .card { max-width: 720px; margin: 0 auto; border: 1px solid color-mix(in srgb, CanvasText 18%, transparent); border-radius: 12px; padding: 20px; }\n"
        "    .meta { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0 14px; font-size: 12px; }\n"
        "    .pill { display: inline-block; padding: 3px 9px; border-radius: 999px; font-weight: 600; border: 1px solid color-mix(in srgb, CanvasText 22%, transparent); }\n"
        "    .pill.approved, .pill.ok { border-color: #1f883d; color: #1f883d; }\n"
        "    .pill.stale, .pill.unapproved, .pill.flag { border-color: #cf222e; color: #cf222e; }\n"
        "    h1 { margin: 0; font-size: 20px; }\n"
        "    h2 { margin: 18px 0 8px; font-size: 14px; text-transform: uppercase; letter-spacing: 0.04em; opacity: 0.8; }\n"
        "    ul.criteria { list-style: none; padding: 0; margin: 0; display: grid; gap: 6px; }\n"
        "    li.crit-item label { display: flex; gap: 8px; align-items: flex-start; cursor: pointer; }\n"
        "    .muted { opacity: 0.78; font-size: 13px; }\n"
        "    .desc { white-space: pre-wrap; font-size: 14px; line-height: 1.45; margin: 8px 0 0; }\n"
        "    .problems { margin: 8px 0 0; padding-left: 18px; font-size: 13px; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        f'  <article class="card" data-contribution="{cid}" data-stage="{stage}" data-approval="{approval_state}">\n'
        f"    <h1>{title}</h1>\n"
        '    <div class="meta">\n'
        f'      <span class="pill">id: {cid}</span>\n'
        f'      <span class="pill">repo: {repo}</span>\n'
        f'      <span class="pill">stage: {stage}</span>\n'
        f'      <span class="pill">profile: {profile}</span>\n'
        f'      <span class="pill {approval_state}">approval: {approval_state}</span>\n'
        "    </div>\n"
        f'    <p class="muted">{approval_note}</p>\n'
        + (f'    <div class="desc">{desc_preview}</div>\n' if desc_preview else "")
        + f'    <h2>Acceptance Criteria (<span id="crit-progress">{done_count}/{total_count}</span>)</h2>\n'
        '    <ul class="criteria">\n'
        f"{criteria_html}\n"
        "    </ul>\n"
        "    <h2>Gate Flags</h2>\n"
        '    <div class="meta">\n'
        f"{flags_html}\n"
        "    </div>\n"
        f"    {problems_html}\n"
        "  </article>\n"
        "  <script>\n"
        "    (function () {\n"
        "      var boxes = document.querySelectorAll('.crit-box');\n"
        "      var counter = document.getElementById('crit-progress');\n"
        "      function update() {\n"
        "        var checked = 0;\n"
        "        for (var i = 0; i < boxes.length; i++) { if (boxes[i].checked) checked++; }\n"
        "        if (counter) counter.textContent = checked + '/' + boxes.length;\n"
        "      }\n"
        "      for (var j = 0; j < boxes.length; j++) { boxes[j].addEventListener('change', update); }\n"
        "    })();\n"
        "  </script>\n"
        "</body>\n"
        "</html>\n"
    )


def _read_context_object(root: Path, args: dict, *, public_only: bool) -> dict:
    otype = str(args.get("type") or "").strip().lower()
    oid = str(args.get("id") or "").strip()
    rel_path = str(args.get("path") or "").strip()

    found_path: Path | None = None
    meta: dict = {}
    body = ""

    if rel_path:
        ctx_dir = (root / "context").resolve()
        candidate = (root / rel_path).resolve()
        try:
            candidate.relative_to(ctx_dir)
        except ValueError as exc:
            raise ValueError("path must stay inside context/") from exc
        if not candidate.is_file():
            raise ValueError(f"context file not found: {rel_path}")
        meta, body = frontmatter.parse(candidate.read_text(encoding="utf-8"))
        found_path = candidate
        otype = str(meta.get("type") or otype or "")
    elif oid:
        types = [otype] if otype in objects.TYPE_DIRS else list(objects.TYPE_DIRS)
        for t in types:
            hit = objects.find(root, t, oid)
            if hit is not None:
                found_path, meta, body = hit
                otype = t
                break
        if found_path is None:
            raise ValueError(f"context object not found: {oid}")
    else:
        raise ValueError("provide either id or path")

    vis = str(meta.get("visibility") or ("public" if otype in ("repo", "contribution") else "private")).lower()
    if public_only and vis != "public":
        raise PermissionError("private context objects are hidden in --public-only mode")

    return {
        "id": str(meta.get("id") or found_path.stem),
        "type": otype,
        "title": str(meta.get("title") or found_path.stem),
        "visibility": vis,
        "path": found_path.resolve().relative_to(root.resolve()).as_posix(),
        "meta": meta,
        "body": body,
    }


def _project_status(root: Path, project_ref: str, *, public_only: bool) -> dict:
    from ctx import ui_snapshot
    found = objects.find(root, "project", project_ref)
    if found is None:
        raise ValueError(f"project not found: {project_ref}")
    path, meta, _body = found
    vis = str(meta.get("visibility") or "private").lower()
    if public_only and vis != "public":
        raise PermissionError("private project status is hidden in --public-only mode")
    pid = str(meta.get("id") or path.stem)
    rollup = ui_snapshot._project_rollup(root, pid)
    return {
        "id": pid,
        "title": str(meta.get("title") or path.stem),
        "status": str(meta.get("status") or "active"),
        "updated": str(meta.get("updated") or ""),
        **rollup,
    }


def _inbox_capture(root: Path, args: dict) -> dict:
    from ctx import ui
    title = str(args.get("title") or "").strip()
    body = str(args.get("body") or "").strip()
    kind = str(args.get("kind") or "").strip()
    note_body = body
    if kind and kind.lower() != "note":
        note_body = f"Kind: {kind}\n\n{body}".strip() if body else f"Kind: {kind}"
    try:
        res = ui.capture(root, title, note_body, source="MCP")
    except ui.UiError as exc:
        raise ValueError(str(exc)) from exc
    return {
        "ok": True,
        "name": res["name"],
        "path": res["path"],
        "title": title,
        "kind": kind or "note",
    }


def _propose_decision(root: Path, args: dict) -> dict:
    from ctx import writeback
    title = str(args.get("title") or "").strip()
    summary = str(args.get("summary") or "").strip()
    repo = str(args.get("repo") or "").strip()
    project = str(args.get("project") or "").strip()
    parts: list[str] = []
    if repo or project:
        ctx_lines = []
        if repo:
            ctx_lines.append(f"- Repo: `{repo}`")
        if project:
            ctx_lines.append(f"- Project: `{project}`")
        parts.append("\n".join(ctx_lines))
    if summary:
        parts.append(summary)
    text = "\n\n".join(parts)
    try:
        res = writeback.propose_note(root, "decision", title, text, source="MCP")
    except writeback.WritebackError as exc:
        raise ValueError(str(exc)) from exc
    out = {
        "ok": True,
        "name": Path(res["path"]).name,
        "path": res["path"],
        "kind": "decision",
        "title": res["title"],
    }
    if repo:
        out["repo"] = repo
    if project:
        out["project"] = project
    return out


def _task_set_status(root: Path, args: dict) -> dict:
    from ctx import ui
    task_id = str(args.get("id") or "").strip()
    status = str(args.get("status") or "").strip()
    try:
        ui.set_task_status(root, task_id, status)
    except ui.UiError as exc:
        raise ValueError(str(exc)) from exc
    found = objects.find(root, "task", task_id)
    resolved_id = str(found[1].get("id") or task_id) if found is not None else task_id
    updated = str(found[1].get("updated") or "") if found is not None else ""
    return {
        "ok": True,
        "id": resolved_id,
        "status": status,
        "updated": updated,
    }


def call_tool(
    root: Path,
    name: str,
    arguments: dict | None = None,
    *,
    public_only: bool = False,
    allow_writes: bool = False,
) -> dict:
    """Execute one Stead MCP tool and return a structured result dict."""
    args = arguments if isinstance(arguments, dict) else {}
    if name in WRITE_TOOL_NAMES:
        if not allow_writes:
            raise PermissionError("write tools require --allow-writes")
        if public_only:
            raise PermissionError("write tools are disabled in --public-only mode")
        if name == "inbox_capture":
            return _inbox_capture(root, args)
        if name == "propose_decision":
            return _propose_decision(root, args)
        if name == "task_set_status":
            return _task_set_status(root, args)

    if name == "context_search":
        repos = args.get("repos") or ([args["repo"]] if args.get("repo") else [])
        hits = graph.federated_search(
            root,
            str(args.get("query") or ""),
            repos=repos,
            limit=int(args.get("limit") or 20),
            public_only=public_only,
            include_mounts=bool(args.get("global", False)),
        )
        return {"results": hits, "count": len(hits)}

    if name == "context_bundle":
        include_private = False if public_only else bool(args.get("include_private", False))
        return bundle.assemble_bundle(
            root,
            str(args.get("contribution") or ""),
            budget=int(args.get("budget") or 12000),
            include_private=include_private,
        )

    if name == "context_timeline":
        repos = args.get("repos") or ([args["repo"]] if args.get("repo") else [])
        entries = graph.federated_timeline(
            root,
            since=str(args.get("since") or ""),
            repos=repos,
            kind=str(args.get("kind") or ""),
            limit=int(args.get("limit") or 30),
            public_only=public_only,
            include_mounts=bool(args.get("global", False)),
        )
        return {"entries": entries, "count": len(entries)}

    if name == "context_read":
        return _read_context_object(root, args, public_only=public_only)

    if name == "context_graph":
        return graph.traverse_relations(
            root,
            str(args.get("id") or ""),
            depth=int(args.get("depth") or 2),
            public_only=public_only,
        )

    if name == "status":
        return _project_status(root, str(args.get("project") or ""), public_only=public_only)

    if name == "doctor":
        drift_flag = False if public_only else bool(args.get("drift", False))
        repo_filter = str(args.get("repo") or "").strip() or None
        return doctor.run(root, drift=drift_flag, repo=repo_filter)

    if name == "slop_check":
        return _slop_check(root, args, public_only=public_only)

    if name == "test_quality_check":
        return _test_quality_check(root, args, public_only=public_only)

    if name == "spec_validate":
        return _spec_validate(root, args, public_only=public_only)

    if name == "metrics_summary":
        return _metrics_summary(root, args, public_only=public_only)

    raise KeyError(f"unknown tool: {name}")


def _slop_check(root: Path, args: dict, *, public_only: bool) -> dict:
    from ctx import slop

    contribution = str(args.get("contribution") or "").strip()
    file_path = str(args.get("path") or "").strip()
    raw_text = args.get("text")
    text = str(raw_text) if raw_text is not None else None
    rel_path = str(args.get("rel_path") or "snippet.py").strip() or "snippet.py"

    if file_path and public_only:
        raise PermissionError("file path slop checks are disabled in --public-only mode")
    if contribution and public_only:
        found = objects.find(root, "contribution", contribution)
        if found is not None:
            _check_contribution_public_only(root, found[1], label="private contribution slop checks")

    return slop.check_target(
        root,
        contribution=contribution,
        path=file_path,
        text=text,
        rel_path=rel_path,
        allow_arbitrary_path=False,
    )


def _test_quality_check(root: Path, args: dict, *, public_only: bool) -> dict:
    from ctx import agent, agent_git, test_quality

    contribution = str(args.get("contribution") or "").strip()
    file_path = str(args.get("path") or "").strip()
    raw_diff = args.get("diff")

    if contribution:
        found = objects.find(root, "contribution", contribution)
        if found is None:
            raise ValueError(f"contribution not found: {contribution}")
        cpath, cmeta, _cbody = found
        if public_only:
            _check_contribution_public_only(root, cmeta, label="private contribution test checks")
        cid = str(cmeta.get("id") or cpath.stem)
        check_fn = getattr(test_quality, "check_contribution_tests", None)
        if callable(check_fn):
            res = check_fn(root, cid)
            if isinstance(res, dict):
                return res
            findings = list(res)
            return {
                "ok": not findings,
                "mode": "contribution",
                "contribution": cid,
                "findings": findings,
                "finding_count": len(findings),
            }
        try:
            diff_res = agent_git.build_diff(root, cid)
        except agent.BuildError as exc:
            raise ValueError(str(exc)) from exc
        findings = test_quality.check_diff_tests(diff_res["diff"])
        return {
            "ok": not findings,
            "mode": "contribution",
            "contribution": cid,
            "branch": diff_res["branch"],
            "base": diff_res["base"],
            "findings": findings,
            "finding_count": len(findings),
        }

    if file_path:
        if public_only:
            raise PermissionError("file path test-quality checks are disabled in --public-only mode")
        try:
            res = test_quality.inspect_target(root, path=file_path, allow_arbitrary_path=False)
        except test_quality.TestQualityError as exc:
            raise ValueError(str(exc)) from exc
        return {**res, "finding_count": len(res.get("findings") or [])}

    if raw_diff is not None:
        findings = test_quality.check_diff_tests(str(raw_diff))
        return {
            "ok": not findings,
            "mode": "diff",
            "findings": findings,
            "finding_count": len(findings),
        }

    raise ValueError("specify contribution, path, or diff")


def _spec_validate(root: Path, args: dict, *, public_only: bool) -> dict:
    contrib_ref = str(args.get("contribution") or "").strip()
    if not contrib_ref:
        raise ValueError("contribution is required")
    found = objects.find(root, "contribution", contrib_ref)
    if found is None:
        raise ValueError(f"contribution not found: {contrib_ref}")
    path, meta, body = found
    if public_only:
        _check_contribution_public_only(root, meta, label="private spec validation")
    info = _evaluate_spec(path, meta, body)
    info.pop("description", None)
    return info


def _metrics_summary(root: Path, args: dict, *, public_only: bool) -> dict:
    from ctx import metrics
    from ctx.writeback import RECORD_TAG, REVIEW_TAG

    repo_filter = str(args.get("repo") or "").strip() or None
    since_filter = str(args.get("since") or "").strip() or None

    if public_only:
        if repo_filter:
            rfound = objects.find(root, "repo", repo_filter)
            if rfound is not None and _object_visibility("repo", rfound[1]) != "public":
                raise PermissionError("private repo metrics are hidden in --public-only mode")
        for _path, meta, _body in objects.iter_objects(root, "document"):
            raw_tags = meta.get("tags")
            if isinstance(raw_tags, list):
                tags = {str(t).lower() for t in raw_tags}
            elif isinstance(raw_tags, str) and raw_tags.strip():
                tags = {raw_tags.strip().lower()}
            else:
                tags = set()
            if RECORD_TAG not in tags and REVIEW_TAG not in tags:
                continue
            if repo_filter and f"repo:{repo_filter}".lower() not in tags:
                continue
            if _object_visibility("document", meta) != "public":
                raise PermissionError(
                    "metrics_summary is disabled in --public-only mode when private build records exist"
                )

    return metrics.collect(root, repo=repo_filter, since=since_filter)


MCP_PROMPTS: list[dict] = [
    {
        "name": "stead:draft-spec",
        "description": "Bootstrap a spec-driven feature plan using repo conventions, glossary, and recent ADRs.",
        "arguments": [
            {"name": "repo", "description": "Repo ID (e.g. repo-org-name)", "required": True},
            {"name": "title", "description": "Optional feature title", "required": False},
        ],
    },
    {
        "name": "stead:review-branch",
        "description": "Review a contribution/spec branch against its acceptance criteria and repo constitution.",
        "arguments": [
            {"name": "contribution", "description": "Contribution/spec ID", "required": True},
        ],
    },
    {
        "name": "stead:triage-inbox",
        "description": "Triage unsorted notes in inbox/ into tasks, documents, meetings, or archive.",
        "arguments": [],
    },
    {
        "name": "stead:onboard-repo",
        "description": "Generate an onboarding reading path through a repo's specs, decisions, and glossary.",
        "arguments": [
            {"name": "repo", "description": "Repo ID (e.g. repo-org-name)", "required": True},
        ],
    },
]


def list_prompts() -> list[dict]:
    """Return MCP prompt descriptors."""
    return list(MCP_PROMPTS)


def get_prompt(
    root: Path,
    name: str,
    arguments: dict | None = None,
    *,
    public_only: bool = False,
) -> dict:
    """Render one MCP prompt with live Stead context."""
    args = arguments or {}
    if name == "stead:draft-spec":
        repo_id = str(args.get("repo") or "").strip()
        if not repo_id:
            raise ValueError("repo argument is required")
        title = str(args.get("title") or "New feature").strip()
        text = (
            f"Draft a concise, testable feature spec for `{repo_id}` titled **{title}**.\n\n"
            f"1. Call `context_search` for related specs, glossary terms, and ADRs in `{repo_id}`.\n"
            "2. Include `## Problem`, `## Plan` (exact files/symbols), and `## Acceptance criteria` checklist.\n"
            "3. Keep scope small and verifiable; never fabricate file paths or flags."
        )
        return {"description": "Draft a spec-driven feature plan", "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
    if name == "stead:review-branch":
        cid = str(args.get("contribution") or "").strip()
        if not cid:
            raise ValueError("contribution argument is required")
        text = (
            f"Review contribution `{cid}` against its approved spec and acceptance criteria.\n\n"
            f"1. Call `context_bundle(contribution=\"{cid}\")` to load the spec and provenance.\n"
            "2. Verify every acceptance criterion has a real failing-before/passing-after test.\n"
            "3. Flag any protected-path edits, anti-slop issues, or scope creep."
        )
        return {"description": "Review a spec branch", "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
    if name == "stead:triage-inbox":
        inbox_dir = root / "inbox"
        items = sorted(p.name for p in inbox_dir.glob("*.md")) if (inbox_dir.is_dir() and not public_only) else []
        listing = "\n".join(f"- `{n}`" for n in items[:20]) or "(inbox is empty or hidden in public-only mode)"
        text = (
            "Triage the following unsorted items in `inbox/` and recommend whether each should become "
            "a task, document, meeting note, or be archived:\n\n" + listing
        )
        return {"description": "Triage inbox notes", "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
    if name == "stead:onboard-repo":
        repo_id = str(args.get("repo") or "").strip()
        if not repo_id:
            raise ValueError("repo argument is required")
        text = (
            f"Onboard onto `{repo_id}` using Stead's two-reader context graph:\n\n"
            f"1. Read `stead://wiki/{repo_id}/home`.\n"
            f"2. Call `context_timeline(repos=[\"{repo_id}\"])` for recent changes.\n"
            "3. Summarize architecture, key decisions (ADRs), glossary terms, and open specs."
        )
        return {"description": "Onboard onto a repository", "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
    raise KeyError(f"unknown prompt: {name}")


def complete_argument(
    root: Path,
    ref: dict,
    argument: dict,
    *,
    public_only: bool = False,
) -> dict:
    """Autocomplete ``repo`` and ``contribution`` IDs for ``ref/prompt`` and ``ref/resource``."""
    if not isinstance(ref, dict):
        raise ValueError("ref must be an object")
    if not isinstance(argument, dict):
        raise ValueError("argument must be an object")

    ref_type = str(ref.get("type") or "").strip()
    if ref_type not in ("ref/prompt", "ref/resource"):
        raise ValueError(f"unsupported completion ref type: {ref_type!r}")
    if ref_type == "ref/prompt":
        prompt_name = str(ref.get("name") or "").strip()
        if not prompt_name:
            raise ValueError("ref.name is required for ref/prompt")
    else:
        res_uri = str(ref.get("uri") or "").strip()
        if not res_uri:
            raise ValueError("ref.uri is required for ref/resource")

    arg_name = str(argument.get("name") or "").strip().lower()
    if not arg_name:
        raise ValueError("argument.name is required")
    prefix = str(argument.get("value") or "").strip().lower()

    candidates: list[str] = []
    if arg_name == "repo":
        candidates = [
            str(meta.get("id") or path.stem)
            for path, meta, _body in _visible_repos(root, public_only=public_only)
        ]
    elif arg_name == "contribution":
        candidates = [
            str(meta.get("id") or path.stem)
            for path, meta, _body in _visible_contributions(root, public_only=public_only)
        ]
    elif arg_name == "page" and ref_type == "ref/resource":
        candidates = ["home", "specs", "decisions", "glossary"] if public_only else [
            "home", "overview", "specs", "decisions", "glossary",
        ]

    if prefix:
        starts = [c for c in candidates if c.lower().startswith(prefix)]
        contains = [c for c in candidates if prefix in c.lower() and not c.lower().startswith(prefix)]
        matched = starts + contains
    else:
        matched = list(candidates)

    values = matched[:100]
    return {
        "completion": {
            "values": values,
            "total": len(matched),
            "hasMore": len(matched) > len(values),
        }
    }


def build_spec_elicitation(
    root: Path,
    contribution_ref: str,
    *,
    request_id: str | int | None = None,
    public_only: bool = False,
) -> dict:
    """Build a standards-compliant MCP ``elicitation/create`` form request for spec approval."""
    from ctx import autonomy

    ref = str(contribution_ref or "").strip()
    if not ref:
        raise ValueError("contribution_ref is required")
    found = objects.find(root, "contribution", ref)
    if found is None:
        raise ValueError(f"contribution not found: {ref}")
    path, meta, body = found
    if public_only:
        _check_contribution_public_only(root, meta, label="private spec elicitations")

    info = _evaluate_spec(path, meta, body)
    cid = info["id"]
    defaults = autonomy.factory_defaults(root)
    default_reach = str(defaults.get("reach") or "shadow")
    if default_reach not in autonomy.INSTALL_REACHES:
        default_reach = "shadow"

    flag_note = (
        f" Gate flags to review: {', '.join(info['flags'])}."
        if info["flags"]
        else " All deterministic spec gates passed."
    )
    message = (
        f"Review spec '{info['title']}' ({cid}) with {info['criteria_count']} "
        f"acceptance criteria (status: {info['approval_state']}).{flag_note} "
        "Confirm approval, choose a reach ceiling, and add any optional steering note."
    )
    req_id = request_id if request_id is not None else f"elicit-spec-{cid}"
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "elicitation/create",
        "params": {
            "mode": "form",
            "message": message,
            "requestedSchema": {
                "type": "object",
                "properties": {
                    "approve": {
                        "type": "boolean",
                        "title": "Approve spec",
                        "description": "Approve this exact spec body (SHA-256 bound) for building.",
                        "default": False,
                    },
                    "reach": {
                        "type": "string",
                        "title": "Execution reach",
                        "description": "Maximum execution reach ceiling for this contribution.",
                        "enum": list(autonomy.INSTALL_REACHES),
                        "default": default_reach,
                    },
                    "steer_note": {
                        "type": "string",
                        "title": "Steering note",
                        "description": "Optional human steering guidance or revision note (non-sensitive text only).",
                        "default": "",
                    },
                },
                "required": ["approve"],
            },
        },
    }


def _negotiate_protocol_version(params: dict) -> str:
    requested = str(params.get("protocolVersion") or "").strip()
    if requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return PROTOCOL_VERSION


def _check_subscribe_uri(root: Path, uri: str, *, public_only: bool) -> None:
    if not uri:
        raise ValueError("resource uri is required")
    if not uri.startswith("stead://"):
        raise ValueError(f"unsupported resource URI: {uri}")
    if not public_only:
        return
    if uri.startswith("stead://repo/"):
        repo_ref = uri[len("stead://repo/"):].strip("/")
        found = objects.find(root, "repo", repo_ref) if repo_ref and "/" not in repo_ref else None
        if found is not None and _object_visibility("repo", found[1]) != "public":
            raise PermissionError("private repo resources are hidden in --public-only mode")
    elif uri.startswith("stead://ui/spec/"):
        cid = uri[len("stead://ui/spec/"):].strip("/")
        found = objects.find(root, "contribution", cid) if cid and "/" not in cid else None
        if found is not None:
            _check_contribution_public_only(root, found[1], label="private spec UI resources")


def handle_rpc(
    root: Path,
    request: dict,
    *,
    public_only: bool = False,
    allow_writes: bool = False,
    protocol_version: str | None = None,
) -> dict | None:
    """Handle one JSON-RPC 2.0 request dict; returns response dict or None for notifications."""
    method = request.get("method")
    req_id = request.get("id")
    params = request.get("params") if isinstance(request.get("params"), dict) else {}

    # Notifications carry no id and expect no reply.
    if req_id is None and isinstance(method, str) and method.startswith("notifications/"):
        return None

    def _ok(result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _err(code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        negotiated = _negotiate_protocol_version(params)
        return _ok({
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {},
                "resources": {"subscribe": True, "listChanged": False},
                "prompts": {},
                "completions": {},
            },
            "serverInfo": {"name": "stead", "version": __version__},
        })
    if method == "ping":
        return _ok({})
    if method == "tools/list":
        include_v2 = protocol_version != PROTOCOL_VERSION
        return _ok({"tools": list_tools(allow_writes=allow_writes, include_v2=include_v2)})
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            data = call_tool(
                root,
                tool_name,
                tool_args,
                public_only=public_only,
                allow_writes=allow_writes,
            )
            return _ok({
                "content": [{"type": "text", "text": json.dumps(data, indent=2, ensure_ascii=False)}],
                "structuredContent": data,
                "isError": False,
            })
        except KeyError as exc:
            return _err(-32602, str(exc))
        except (ValueError, PermissionError, bundle.BundleError) as exc:
            return _ok({
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            })
    if method == "resources/list":
        return _ok({"resources": list_resources(root, public_only=public_only)})
    if method == "resources/templates/list":
        return _ok({"resourceTemplates": list_resource_templates()})
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        try:
            item = read_resource(root, uri, public_only=public_only)
            return _ok({"contents": [item]})
        except PermissionError as exc:
            return _err(-32001, str(exc))
        except ValueError as exc:
            return _err(-32602, str(exc))
    if method == "resources/subscribe":
        uri = str(params.get("uri") or "").strip()
        try:
            _check_subscribe_uri(root, uri, public_only=public_only)
            return _ok({"subscribed": uri})
        except PermissionError as exc:
            return _err(-32001, str(exc))
        except ValueError as exc:
            return _err(-32602, str(exc))
    if method == "resources/unsubscribe":
        uri = str(params.get("uri") or "").strip()
        if not uri:
            return _err(-32602, "resource uri is required")
        if not uri.startswith("stead://"):
            return _err(-32602, f"unsupported resource URI: {uri}")
        return _ok({"unsubscribed": uri})
    if method == "prompts/list":
        return _ok({"prompts": list_prompts()})
    if method == "prompts/get":
        pname = str(params.get("name") or "")
        pargs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            return _ok(get_prompt(root, pname, pargs, public_only=public_only))
        except (KeyError, ValueError) as exc:
            return _err(-32602, str(exc))
    if method == "completion/complete":
        ref = params.get("ref") if isinstance(params.get("ref"), dict) else {}
        argument = params.get("argument") if isinstance(params.get("argument"), dict) else {}
        try:
            return _ok(complete_argument(root, ref, argument, public_only=public_only))
        except ValueError as exc:
            return _err(-32602, str(exc))
    return _err(-32601, f"method not found: {method}")


def handle_stateless_http(
    root: Path,
    body: dict | bytes,
    headers: dict[str, str] | None = None,
    *,
    public_only: bool = False,
    allow_writes: bool = False,
) -> dict:
    """Handle one MCP 2.0 (``2026-07-28``) stateless HTTP request without prior handshake.

    Supports both standard JSON-RPC 2.0 request envelopes and header-routed stateless
    requests using ``Mcp-Method`` and ``Mcp-Name`` HTTP headers.
    """
    if isinstance(body, bytes | bytearray):
        raw_text = body.decode("utf-8", errors="replace").strip()
        if not raw_text:
            payload: dict = {}
        else:
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"parse error: {exc}"},
                }
            if not isinstance(parsed, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "invalid request: body must be a JSON object"},
                }
            payload = parsed
    elif isinstance(body, dict):
        payload = dict(body)
    else:
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "invalid request: body must be a dict or JSON bytes"},
        }

    norm_headers = {str(k).strip().lower(): str(v).strip() for k, v in (headers or {}).items()}
    mcp_method = norm_headers.get("mcp-method", "")
    mcp_name = norm_headers.get("mcp-name", "")
    mcp_protocol = norm_headers.get("mcp-protocol-version", "")

    if "method" in payload and payload.get("method"):
        body_method = str(payload["method"])
        if mcp_method and body_method != mcp_method:
            return {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {
                    "code": -32600,
                    "message": f"Mcp-Method header ({mcp_method!r}) does not match body method ({body_method!r})",
                },
            }
        req = dict(payload)
        req_params = dict(req["params"]) if isinstance(req.get("params"), dict) else {}
        if body_method in ("tools/call", "prompts/get") and mcp_name and not req_params.get("name"):
            req_params["name"] = mcp_name
        elif body_method in ("resources/read", "resources/subscribe", "resources/unsubscribe") and mcp_name and not req_params.get("uri"):
            req_params["uri"] = mcp_name
        elif body_method == "initialize" and mcp_protocol and not req_params.get("protocolVersion"):
            req_params["protocolVersion"] = mcp_protocol
        req["params"] = req_params
    elif mcp_method:
        req_id = payload.get("id")
        if mcp_method in ("tools/call", "prompts/get"):
            if isinstance(payload.get("params"), dict):
                req_params = dict(payload["params"])
            elif isinstance(payload.get("arguments"), dict):
                req_params = {
                    "name": mcp_name or str(payload.get("name") or ""),
                    "arguments": dict(payload["arguments"]),
                }
            else:
                direct_args = {
                    k: v for k, v in payload.items()
                    if k not in ("jsonrpc", "id", "name")
                }
                req_params = {
                    "name": mcp_name or str(payload.get("name") or ""),
                    "arguments": direct_args,
                }
            if mcp_name and not req_params.get("name"):
                req_params["name"] = mcp_name
        elif mcp_method in ("resources/read", "resources/subscribe", "resources/unsubscribe"):
            if isinstance(payload.get("params"), dict):
                req_params = dict(payload["params"])
            else:
                req_params = {k: v for k, v in payload.items() if k not in ("jsonrpc", "id")}
            if mcp_name and not req_params.get("uri"):
                req_params["uri"] = mcp_name
        else:
            if isinstance(payload.get("params"), dict):
                req_params = dict(payload["params"])
            else:
                req_params = {k: v for k, v in payload.items() if k not in ("jsonrpc", "id")}
            if mcp_method == "initialize" and mcp_protocol and not req_params.get("protocolVersion"):
                req_params["protocolVersion"] = mcp_protocol
        req = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": mcp_method,
            "params": req_params,
        }
    else:
        return {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "error": {
                "code": -32600,
                "message": "missing method: provide JSON-RPC method or Mcp-Method header",
            },
        }

    resp = handle_rpc(
        root,
        req,
        public_only=public_only,
        allow_writes=allow_writes,
    )
    return resp if resp is not None else {"jsonrpc": "2.0", "result": {"ok": True}}


def _read_message(stream: BinaryIO) -> tuple[dict | None, str]:
    """Read one JSON-RPC message (supports both newline JSON and Content-Length framing)."""
    while True:
        line = stream.readline()
        if not line:
            return None, "jsonl"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            return json.loads(stripped.decode("utf-8")), "jsonl"
        # Content-Length header framed mode
        headers: dict[str, str] = {}
        cur = line
        while cur and cur.strip():
            text = cur.decode("ascii", errors="replace")
            if ":" in text:
                k, v = text.split(":", 1)
                headers[k.strip().lower()] = v.strip()
            cur = stream.readline()
        length = int(headers.get("content-length", "0"))
        if length <= 0:
            return None, "framed"
        body = stream.read(length)
        if not body:
            return None, "framed"
        return json.loads(body.decode("utf-8")), "framed"


def _write_message(stream: BinaryIO, payload: dict, framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framing == "framed":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    root: Path,
    *,
    public_only: bool = False,
    allow_writes: bool = False,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Run the Stead MCP JSON-RPC 2.0 server loop over stdio."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    session_protocol: str | None = None
    while True:
        try:
            msg, framing = _read_message(in_stream)
        except (ValueError, json.JSONDecodeError) as exc:
            _write_message(out_stream, {
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": f"parse error: {exc}"},
            }, "jsonl")
            continue
        if msg is None:
            break
        if not isinstance(msg, dict):
            _write_message(out_stream, {
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "invalid request"},
            }, framing)
            continue
        reply = handle_rpc(
            root,
            msg,
            public_only=public_only,
            allow_writes=allow_writes,
            protocol_version=session_protocol,
        )
        if msg.get("method") == "initialize" and isinstance(reply, dict):
            res = reply.get("result")
            if isinstance(res, dict) and res.get("protocolVersion"):
                session_protocol = str(res["protocolVersion"])
        if reply is not None:
            _write_message(out_stream, reply, framing)
    return 0


_MCP_CONFIG_HINTS: dict[str, str] = {
    "claude-code": "Save to .mcp.json in your project root (or ~/.claude.json)",
    "cursor": "Save to .cursor/mcp.json (or ~/.cursor/mcp.json)",
    "codex": "Append to ~/.codex/config.toml",
    "windsurf": "Save to ~/.codeium/windsurf/mcp_config.json",
    "antigravity": "Add under MCP Servers in Antigravity settings",
}


def resolve_stead_command(python_cmd: str | None = None) -> tuple[str, list[str]]:
    """Resolve the Stead command and prefix args for external IDE/agent configurations."""
    if python_cmd is not None and python_cmd.strip():
        return python_cmd.strip(), ["-m", "stead"]
    stead_exe = shutil.which("stead")
    if stead_exe:
        # On Windows, shutil.which() searches cwd first and can return a relative
        # path such as ".\\stead.CMD", which breaks when an IDE launches from
        # another working directory. Resolve relative hits on disk to an absolute path.
        if not stead_exe.startswith("/") and not Path(stead_exe).is_absolute():
            candidate = Path(stead_exe)
            if candidate.exists():
                stead_exe = str(candidate.resolve())
        return stead_exe, []
    return sys.executable or "python3", ["-m", "stead"]


def generate_client_config(
    root: Path,
    client: str = "claude-code",
    *,
    public_only: bool = False,
    allow_writes: bool = False,
    python_cmd: str | None = None,
) -> dict:
    """Generate an IDE/agent MCP client configuration snippet for this Stead workspace."""
    client_key = (client or "claude-code").strip().lower()
    if client_key not in SUPPORTED_CLIENTS:
        raise ValueError(
            f"unsupported client: {client!r}; choose from {', '.join(SUPPORTED_CLIENTS)}"
        )
    ws_root = str(Path(root).resolve())
    cmd, prefix_args = resolve_stead_command(python_cmd)
    args = [*prefix_args, "--root", ws_root, "mcp"]
    if public_only:
        args.append("--public-only")
    if allow_writes:
        args.append("--allow-writes")

    if client_key == "codex":
        fmt = "toml"
        snippet = (
            "[mcp_servers.stead]\n"
            f"command = {json.dumps(cmd)}\n"
            f"args = {json.dumps(args)}\n"
        )
    else:
        fmt = "json"
        payload = {
            "mcpServers": {
                "stead": {
                    "command": cmd,
                    "args": args,
                }
            }
        }
        snippet = json.dumps(payload, indent=2, ensure_ascii=False)

    return {
        "client": client_key,
        "format": fmt,
        "command": cmd,
        "args": args,
        "public_only": bool(public_only),
        "allow_writes": bool(allow_writes),
        "config_hint": _MCP_CONFIG_HINTS.get(client_key, ""),
        "snippet": snippet,
    }


def run_self_test(
    root: Path,
    *,
    public_only: bool = False,
    allow_writes: bool = False,
) -> dict:
    """Run an in-memory JSON-RPC 2.0 round-trip self-test through ``serve_stdio``."""
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "doctor", "arguments": {}}},
    ]
    stdin_buf = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
    stdout_buf = io.BytesIO()
    rc = serve_stdio(
        root,
        public_only=public_only,
        allow_writes=allow_writes,
        stdin=stdin_buf,
        stdout=stdout_buf,
    )
    replies = [
        json.loads(line)
        for line in stdout_buf.getvalue().decode("utf-8").splitlines()
        if line.strip()
    ]
    by_id = {r.get("id"): r for r in replies if isinstance(r, dict)}
    init_res = (by_id.get(1) or {}).get("result") or {}
    tools_res = ((by_id.get(2) or {}).get("result") or {}).get("tools") or []
    resources_res = ((by_id.get(3) or {}).get("result") or {}).get("resources") or []
    doctor_res = (by_id.get(4) or {}).get("result") or {}
    doctor_data = doctor_res.get("structuredContent") or {}
    protocol_version = str(init_res.get("protocolVersion") or "")
    tool_count = len(tools_res)
    resource_count = len(resources_res)
    doctor_checked = int(doctor_data.get("checked") or 0)
    ok = (
        rc == 0
        and len(replies) == 4
        and protocol_version == PROTOCOL_VERSION
        and tool_count >= len(TOOLS_SPEC)
        and resource_count >= 1
        and not bool(doctor_res.get("isError", False))
    )
    return {
        "ok": ok,
        "protocol_version": protocol_version,
        "tool_count": tool_count,
        "resource_count": resource_count,
        "allow_writes": bool(allow_writes),
        "public_only": bool(public_only),
        "doctor_checked": doctor_checked,
    }
