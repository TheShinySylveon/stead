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

import io
import json
import sys
from pathlib import Path
from typing import BinaryIO

from ctx import __version__, bundle, doctor, frontmatter, graph, objects, wiki

PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_CLIENTS = ("claude-code", "cursor", "codex", "windsurf", "antigravity")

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
    },
]

WRITE_TOOL_NAMES = frozenset(t["name"] for t in WRITE_TOOLS_SPEC)


def list_tools(*, allow_writes: bool = False) -> list[dict]:
    """Return MCP tool definitions, including write tools only when ``allow_writes=True``."""
    if allow_writes:
        return list(TOOLS_SPEC) + list(WRITE_TOOLS_SPEC)
    return list(TOOLS_SPEC)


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

    raise ValueError(f"unknown resource URI: {raw_uri}")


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

    raise KeyError(f"unknown tool: {name}")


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


def handle_rpc(
    root: Path,
    request: dict,
    *,
    public_only: bool = False,
    allow_writes: bool = False,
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
        return _ok({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
            "serverInfo": {"name": "stead", "version": __version__},
        })
    if method == "ping":
        return _ok({})
    if method == "tools/list":
        return _ok({"tools": list_tools(allow_writes=allow_writes)})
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
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        try:
            item = read_resource(root, uri, public_only=public_only)
            return _ok({"contents": [item]})
        except PermissionError as exc:
            return _err(-32001, str(exc))
        except ValueError as exc:
            return _err(-32602, str(exc))
    if method == "prompts/list":
        return _ok({"prompts": list_prompts()})
    if method == "prompts/get":
        pname = str(params.get("name") or "")
        pargs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            return _ok(get_prompt(root, pname, pargs, public_only=public_only))
        except (KeyError, ValueError) as exc:
            return _err(-32602, str(exc))
    return _err(-32601, f"method not found: {method}")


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
        reply = handle_rpc(root, msg, public_only=public_only, allow_writes=allow_writes)
        if reply is not None:
            _write_message(out_stream, reply, framing)
    return 0


def generate_client_config(
    root: Path,
    client: str = "claude-code",
    *,
    public_only: bool = False,
    allow_writes: bool = False,
    python_cmd: str = "python",
) -> dict:
    """Generate an IDE/agent MCP client configuration snippet for this Stead workspace."""
    client_key = (client or "claude-code").strip().lower()
    if client_key not in SUPPORTED_CLIENTS:
        raise ValueError(
            f"unsupported client: {client!r}; choose from {', '.join(SUPPORTED_CLIENTS)}"
        )
    ws_root = str(Path(root).resolve())
    cmd = (python_cmd or "python").strip() or "python"
    args = ["-m", "stead", "--root", ws_root, "mcp"]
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
