"""Built-in stdlib-only read-only MCP stdio server (``python -m stead mcp``).

Exposes Stead's markdown context, budgeted bundles, timeline, relation graph,
project status, and doctor checks to external coding agents (Claude Code,
Codex, Cursor, Antigravity, Hermes) over JSON-RPC 2.0 stdio with zero third-party
SDK dependencies. Strictly read-only: never modifies files or runs commands.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import BinaryIO

from ctx import __version__, bundle, doctor, graph, objects

PROTOCOL_VERSION = "2024-11-05"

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
        "description": "Run read-only frontmatter, relation, date, and index lint checks across the Stead workspace.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _read_context_object(root: Path, args: dict, *, public_only: bool) -> dict:
    from ctx import frontmatter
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


def call_tool(root: Path, name: str, arguments: dict | None = None, *, public_only: bool = False) -> dict:
    """Execute one read-only Stead MCP tool and return a structured result dict."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "context_search":
        repos = args.get("repos") or ([args["repo"]] if args.get("repo") else [])
        hits = graph.federated_search(
            root,
            str(args.get("query") or ""),
            repos=repos,
            limit=int(args.get("limit") or 20),
            public_only=public_only,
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
        return doctor.run(root)

    raise KeyError(f"unknown tool: {name}")


def handle_rpc(root: Path, request: dict, *, public_only: bool = False) -> dict | None:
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
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stead", "version": __version__},
        })
    if method == "ping":
        return _ok({})
    if method == "tools/list":
        return _ok({"tools": TOOLS_SPEC})
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            data = call_tool(root, tool_name, tool_args, public_only=public_only)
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
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Run the read-only Stead MCP JSON-RPC 2.0 server loop over stdio."""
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
        reply = handle_rpc(root, msg, public_only=public_only)
        if reply is not None:
            _write_message(out_stream, reply, framing)
    return 0
