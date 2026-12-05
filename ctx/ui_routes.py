"""Route tables and request handlers for the Stead cockpit HTTP API.

Split out of ``ctx/ui.py`` so every GET and POST endpoint is registered in a
declarative dispatch table instead of a 750-line ``if/elif`` chain.
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import os
from pathlib import Path
from collections.abc import Callable

from ctx import objects, task_query
from ctx.tasks import TaskRunner

JSON_CT = "application/json; charset=utf-8"
HTML_CT = "text/html; charset=utf-8"
MANIFEST_CT = "application/manifest+json; charset=utf-8"


def _ui():
    return importlib.import_module("ctx.ui")


@dataclass
class RequestContext:
    root: Path
    query: dict[str, str]
    payload: dict
    port: int | None
    session_actor: str
    session_role: str
    tasks: TaskRunner
    tls_enabled: bool
    session_account: str = ""
    allowed_repos: set[str] | None = None
    headers: dict[str, str] | None = None
    raw_body: bytes | None = None


def _json_resp(ui, data, status: int = 200) -> tuple[int, bytes, str]:
    return status, ui._json(data), JSON_CT


# ---------------------------------------------------------------------------
# GET handlers
# ---------------------------------------------------------------------------

def _get_index(ctx: RequestContext) -> tuple[int, bytes, str]:
    return 200, _ui().render_page().encode("utf-8"), HTML_CT


def _get_favicon(ctx: RequestContext) -> tuple[int, bytes, str]:
    return 204, b"", "image/x-icon"


def _get_manifest(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    manifest = {
        "name": "Stead",
        "short_name": "Stead",
        "description": "Local-first engineering context & agentic delivery cockpit.",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#1a1d24",
        "theme_color": "#1a1d24",
        "icons": [],
    }
    return 200, ui._json(manifest), MANIFEST_CT


def _get_bench_history(ctx: RequestContext) -> tuple[int, bytes, str]:
    from ctx.bench import bench_history, compare_profiles
    return _json_resp(_ui(), {
        "ok": True,
        "history": bench_history(ctx.root, limit=30),
        "comparison": compare_profiles(ctx.root),
    })


def _get_snapshot(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.snapshot(
        ctx.root, port=ctx.port, session_actor=ctx.session_actor,
        session_role=ctx.session_role, tls_enabled=ctx.tls_enabled,
        allowed_repos=ctx.allowed_repos,
    ))


def _get_wiki(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.wiki_view(
        ctx.root, ctx.query.get("repo", ""), ctx.query.get("page", ""),
        allowed_repos=ctx.allowed_repos,
    ))


def _get_wiki_sync_status(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx import wiki_sync
    st = wiki_sync.wiki_sync_status(ctx.root)
    if ui.shared_server(ctx.root):
        st["abs_wiki_dir"] = ""
        st["config"] = {**st["config"], "obsidian_vault": ""}
        for sp in st.get("spaces") or []:
            sp["abs_home_path"] = ""
    return _json_resp(ui, st)


def _get_run(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.run_detail(ctx.root, ctx.query.get("id", "")))


def _get_object(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.object_detail(
        ctx.root, ctx.query.get("type", ""), ctx.query.get("id", ""),
        allowed_repos=ctx.allowed_repos,
    ))


def _get_inbox(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.read_inbox(ctx.root, ctx.query.get("name", "")))


def _get_task(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    task = ctx.tasks.get(ctx.query.get("id", ""))
    if task is None:
        return _json_resp(ui, {"error": "task not found"}, 404)
    return _json_resp(ui, task)


def _get_tasks_export(ctx: RequestContext) -> tuple[int, bytes, str]:
    rows = task_query.task_list_rows(
        ctx.root,
        project=ctx.query.get("project") or None,
        status=ctx.query.get("status") or None,
        sort=ctx.query.get("sort", "").lower() in ("1", "true", "yes"),
    )
    return _json_resp(_ui(), rows)


def _get_metrics(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.metrics_report(ctx.root, ctx.query.get("repo", ""), ctx.query.get("since", "")))


def _get_doctor(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    drift = ctx.query.get("drift", "").lower() in ("1", "true", "yes")
    repo = ctx.query.get("repo", "")
    report = ui.doctor_report(ctx.root, drift=drift, repo=repo)
    if (ctx.query.get("format") or "").strip().lower() == "sarif":
        from ctx import sarif
        findings = [
            {"rule": "doctor.error", "severity": "error", "hard": True,
             "path": item.get("path", "."), "message": item.get("message", "")}
            for item in report.get("errors") or []
        ] + [
            {"rule": "doctor.warning", "severity": "warning",
             "path": item.get("path", "."), "message": item.get("message", "")}
            for item in report.get("warnings") or []
        ] + [
            {"rule": f"doctor.drift.{item.get('kind', 'drift')}", "severity": "warning",
             "path": item.get("path", "."), "message": item.get("message", "")}
            for item in report.get("drift") or []
        ]
        report = {**report, "sarif": sarif.to_sarif("stead-doctor", findings)}
    return _json_resp(ui, report)


def _get_search(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    repos_raw = ctx.query.get("repos", "")
    global_flag = ctx.query.get("global", "").strip().lower() in ("1", "true", "yes")
    if repos_raw or global_flag:
        from ctx import graph
        target_repos = repos_raw or ctx.query.get("repo", "") or None
        try:
            hits = graph.federated_search(
                ctx.root, ctx.query.get("q", ""), repos=target_repos, include_mounts=global_flag,
            )
        except ValueError as exc:
            raise ui.UiError(str(exc)) from exc
        if ctx.allowed_repos is not None:
            from ctx import ui_snapshot
            proj_repos = ui_snapshot._project_repo_map(ctx.root)
            filtered = []
            for h in hits:
                if h.get("mounted"):
                    if str(h.get("repo") or "") in ctx.allowed_repos:
                        filtered.append(h)
                    continue
                otype = str(h.get("type") or "")
                oid = str(h.get("id") or "")
                found = objects.find(ctx.root, otype, oid) if otype in objects.TYPE_DIRS else None
                meta = found[1] if found else h
                if ui_snapshot._object_visible(otype, meta, ctx.allowed_repos, proj_repos):
                    filtered.append(h)
            hits = filtered
        return _json_resp(ui, hits)
    return _json_resp(ui, ui.search_objects(
        ctx.root, ctx.query.get("q", ""), ctx.query.get("repo", ""),
        allowed_repos=ctx.allowed_repos,
    ))


def _get_context_bundle(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.bundle import BundleError, assemble_bundle
    try:
        budget = int(ctx.query.get("budget", "12000"))
    except ValueError as exc:
        raise ui.UiError("budget must be an integer") from exc
    try:
        res = assemble_bundle(
            ctx.root, ctx.query.get("contribution", ""),
            budget=budget,
            include_private=ctx.query.get("include_private", "").lower() in ("1", "true", "yes"),
        )
    except BundleError as exc:
        raise ui.UiError(str(exc)) from exc
    return _json_resp(ui, res)


def _get_context_timeline(ctx: RequestContext) -> tuple[int, bytes, str]:
    from ctx import graph
    from ctx.stead_publish import timeline as build_timeline
    try:
        lim = int(ctx.query.get("limit", "50"))
    except ValueError:
        lim = 50
    repos_raw = ctx.query.get("repos", "")
    global_flag = ctx.query.get("global", "").strip().lower() in ("1", "true", "yes")
    if repos_raw or global_flag:
        target_repos = repos_raw or ctx.query.get("repo", "") or None
        entries = graph.federated_timeline(
            ctx.root,
            since=ctx.query.get("since", ""),
            repos=target_repos,
            kind=ctx.query.get("kind", ""),
            limit=lim,
            include_mounts=global_flag,
        )
    else:
        entries = build_timeline(
            ctx.root,
            since=ctx.query.get("since", ""),
            repo=ctx.query.get("repo", ""),
            kind=ctx.query.get("kind", ""),
            limit=lim,
        )
    if ctx.allowed_repos is not None:
        entries = [e for e in entries if str(e.get("repo") or "") in ctx.allowed_repos]
    return _json_resp(_ui(), entries)


def _get_context_mounts(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    if ui.shared_server(ctx.root):
        return _json_resp(ui, {"ok": True, "mounts": []})
    from ctx import federation
    mounts = federation.list_mounts(ctx.root)
    if ctx.allowed_repos is not None:
        mounts = [m for m in mounts if m.get("repo") in ctx.allowed_repos]
    return _json_resp(ui, {"ok": True, "mounts": mounts})


def _get_context_graph(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx import graph
    try:
        depth = int(ctx.query.get("depth", "2"))
    except ValueError as exc:
        raise ui.UiError("depth must be an integer") from exc
    try:
        res = graph.traverse_relations(
            ctx.root, ctx.query.get("id", ""), depth=depth, allowed_repos=ctx.allowed_repos,
        )
    except PermissionError as exc:
        raise ui.UiError(str(exc), 403) from exc
    except ValueError as exc:
        raise ui.UiError(str(exc), 404) from exc
    return _json_resp(ui, res)


def _get_model_profiles(ctx: RequestContext) -> tuple[int, bytes, str]:
    from ctx.models import profiles_view
    return _json_resp(_ui(), profiles_view(ctx.root))


def _get_tasks(ctx: RequestContext) -> tuple[int, bytes, str]:
    return _json_resp(_ui(), {"tasks": ctx.tasks.list() if ctx.tasks is not None else []})


def _get_schedule_status(ctx: RequestContext) -> tuple[int, bytes, str]:
    from ctx.schedule import job_status
    return _json_resp(_ui(), job_status(ctx.root))


def _get_build_lock(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.build_lock(ctx.root, ctx.query.get("contribution", "")))


def _get_build_diff(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    return _json_resp(ui, ui.build_diff(
        ctx.root,
        ctx.query.get("contribution", ""),
        file_path=ctx.query.get("file", ""),
    ))


def _get_build_steer(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.steer import SteerError, list_steers
    cid = ctx.query.get("contribution", "").strip()
    if not cid:
        raise ui.UiError("contribution is required")
    found = objects.find(ctx.root, "contribution", cid)
    if found is None:
        raise ui.UiError(f"contribution not found: {cid}", 404)
    if ctx.allowed_repos is not None:
        from ctx import ui_snapshot
        if not ui_snapshot._object_visible("contribution", found[1], ctx.allowed_repos, {}):
            raise ui.UiError("access denied for this repository", 403)
    canonical = str(found[1].get("id") or cid)
    pending_only = str(ctx.query.get("pending", "")).strip().lower() in ("1", "true", "yes")
    try:
        items = list_steers(ctx.root, canonical, pending_only=pending_only)
    except SteerError as exc:
        raise ui.UiError(str(exc)) from exc
    pending_count = sum(1 for item in items if not item.get("consumed"))
    return _json_resp(ui, {
        "ok": True,
        "contribution": canonical,
        "steers": items,
        "pending_count": pending_count,
    })


def _get_account_sessions(ctx: RequestContext) -> tuple[int, bytes, str]:
    from ctx import sessions as session_store
    acct_filter = ""
    if ctx.session_role != "admin" and ctx.session_account:
        acct_filter = ctx.session_account
    else:
        acct_filter = ctx.query.get("name", "")
    rows = session_store.list_sessions(ctx.root, account_name=acct_filter)
    return _json_resp(_ui(), {"ok": True, "sessions": rows})


def _get_audit(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    if ctx.session_role != "admin":
        raise ui.UiError("admin role required for this action", 403)
    from ctx.audit import read_audit
    try:
        lim = int(ctx.query.get("limit", "100"))
    except ValueError:
        lim = 100
    rows = read_audit(
        ctx.root,
        limit=lim,
        account=ctx.query.get("account", ""),
        path_prefix=ctx.query.get("path", ""),
    )
    return _json_resp(ui, {"ok": True, "entries": rows})


def _get_mcp_config(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx import mcp_server
    client = str(ctx.query.get("client") or "claude-code").strip() or "claude-code"
    public_only = str(ctx.query.get("public_only") or "").strip().lower() in ("1", "true", "yes")
    allow_writes = str(ctx.query.get("allow_writes") or "").strip().lower() in ("1", "true", "yes")
    try:
        res = mcp_server.generate_client_config(
            ctx.root,
            client=client,
            public_only=public_only,
            allow_writes=allow_writes,
        )
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc
    return _json_resp(ui, {"ok": True, **res})


def _get_acp_config(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx import acp_server
    client = str(ctx.query.get("client") or "zed").strip() or "zed"
    public_only = str(ctx.query.get("public_only") or "").strip().lower() in ("1", "true", "yes")
    use_model = str(ctx.query.get("use_model") or "").strip().lower() in ("1", "true", "yes")
    try:
        res = acp_server.generate_client_config(
            ctx.root,
            client=client,
            public_only=public_only,
            use_model=use_model,
        )
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc
    return _json_resp(ui, {"ok": True, **res})


def _get_slop_rules(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx import slop

    try:
        res = slop.rules_view(ctx.root, repo=ctx.query.get("repo", ""))
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc
    return _json_resp(ui, res)


def _get_pr_triage(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx import pr_triage

    repo_ref = ctx.query.get("repo", "").strip()
    if not repo_ref:
        raise ui.UiError("repo is required")
    try:
        rpath, rmeta, _rbody = pr_triage._resolve_repo(ctx.root, repo_ref)
    except pr_triage.PrTriageError as exc:
        raise ui.UiError(str(exc), 404) from exc
    repo_id = str(rmeta.get("id") or rpath.stem)
    if ctx.allowed_repos is not None and repo_id not in ctx.allowed_repos:
        raise ui.UiError("access denied for this repository", 403)
    try:
        report = pr_triage.triage_repo_prs(ctx.root, repo_id)
    except pr_triage.PrTriageError as exc:
        raise ui.UiError(str(exc), 404) from exc
    return _json_resp(ui, {**report, "markdown": pr_triage.format_triage_markdown(report)})


def _get_onboard_probe(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("environment probing is only available in local mode", 403)
    from ctx.onboard import probe_environment
    skip_models = (ctx.query.get("models") or "").strip().lower() in ("0", "false", "no")
    return _json_resp(ui, probe_environment(probe_local_models=not skip_models))


def _get_mcp_export(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.agent_exports import EXPORT_TARGETS, render_target
    target = (ctx.query.get("target") or ctx.query.get("kind") or "agents").strip().lower()
    if target not in EXPORT_TARGETS:
        raise ui.UiError(f"target must be one of {', '.join(EXPORT_TARGETS)}")
    repo_id = (ctx.query.get("repo") or "").strip()
    if repo_id and ctx.allowed_repos is not None and repo_id not in ctx.allowed_repos:
        raise ui.UiError("access denied for this repository", 403)
    files = render_target(ctx.root, target, repo_id=repo_id)
    first_filename = next(iter(files.keys()), "AGENTS.md")
    if len(files) == 1:
        content = next(iter(files.values()))
    else:
        content = "\n\n".join(f"<!-- {rel} -->\n{body}" for rel, body in files.items())
    return _json_resp(ui, {
        "ok": True,
        "kind": target,
        "target": target,
        "filename": first_filename,
        "repo": repo_id,
        "content": content,
        "files": files,
    })


def _get_hooks_snippets(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.ci_hooks import render_github_action, render_pre_push_hook
    return _json_resp(ui, {
        "github_action": render_github_action(),
        "pre_push": render_pre_push_hook(),
    })


def _get_stack(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.stack import stack_graph
    repo_ref = (ctx.query.get("repo") or "").strip()
    if repo_ref and ctx.allowed_repos is not None:
        found_repo = objects.find(ctx.root, "repo", repo_ref)
        rid = str(found_repo[1].get("id") or repo_ref) if found_repo else repo_ref
        if rid not in ctx.allowed_repos:
            raise ui.UiError("access denied for this repository", 403)
    res = stack_graph(ctx.root, repo_ref=repo_ref)
    if ctx.allowed_repos is not None:
        nodes = {
            cid: node for cid, node in (res.get("nodes") or {}).items()
            if str(node.get("repo") or "") in ctx.allowed_repos
        }
        chains = [
            [item for item in chain if item.get("id") in nodes]
            for chain in (res.get("chains") or [])
        ]
        chains = [c for c in chains if c]
        res = {**res, "nodes": nodes, "chains": chains, "count": len(nodes)}
    return _json_resp(ui, {"ok": True, **res})


def _get_context_bench(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.context_bench import ContextBenchError, run_bench
    try:
        res = run_bench(ctx.root)
    except ContextBenchError as exc:
        raise ui.UiError(str(exc)) from exc
    return _json_resp(ui, res)


def _get_integrations(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    from ctx.integrations import (
        render_raycast_capture_script,
        render_raycast_search_script,
        render_web_clipper_bookmarklet,
        watchfiles_available,
    )
    default_origin = f"http://127.0.0.1:{ctx.port or 8765}"
    origin = (ctx.query.get("origin") or default_origin).strip() or default_origin
    try:
        bookmarklet = render_web_clipper_bookmarklet(origin)
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc
    return _json_resp(ui, {
        "ok": True,
        "origin": origin,
        "raycast_capture": render_raycast_capture_script(ctx.root),
        "raycast_search": render_raycast_search_script(ctx.root),
        "bookmarklet": bookmarklet,
        "watchfiles_available": watchfiles_available(),
    })


def _tls_configured(ctx: RequestContext) -> bool:
    return bool(
        ctx.tls_enabled
        or ((os.environ.get("STEAD_TLS_CERT") or "").strip()
            and (os.environ.get("STEAD_TLS_KEY") or "").strip())
    )


def _get_otel(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    if ctx.session_role != "admin":
        raise ui.UiError("admin role required for this action", 403)
    from ctx import otel
    cfg = otel.public_otel_config(ctx.root)
    return _json_resp(ui, {"ok": True, "otel": cfg, **cfg})


def _get_chatops_status(ctx: RequestContext) -> tuple[int, bytes, str]:
    ui = _ui()
    if ctx.session_role != "admin":
        raise ui.UiError("admin role required for this action", 403)
    from ctx import chatops
    status = chatops.chatops_status(ctx.root, tls_enabled=_tls_configured(ctx))
    return _json_resp(ui, {"ok": True, "chatops": status, **status})


GET_ROUTES: dict[str, Callable[[RequestContext], tuple[int, bytes, str]]] = {
    "/": _get_index,
    "/favicon.ico": _get_favicon,
    "/manifest.webmanifest": _get_manifest,
    "/api/model/bench/history": _get_bench_history,
    "/api/snapshot": _get_snapshot,
    "/api/wiki": _get_wiki,
    "/api/wiki/sync/status": _get_wiki_sync_status,
    "/api/run": _get_run,
    "/api/object": _get_object,
    "/api/inbox": _get_inbox,
    "/api/task": _get_task,
    "/api/tasks/export": _get_tasks_export,
    "/api/metrics": _get_metrics,
    "/api/doctor": _get_doctor,
    "/api/search": _get_search,
    "/api/context/bundle": _get_context_bundle,
    "/api/context/timeline": _get_context_timeline,
    "/api/context/graph": _get_context_graph,
    "/api/context/mounts": _get_context_mounts,
    "/api/context/bench": _get_context_bench,
    "/api/model/profiles": _get_model_profiles,
    "/api/tasks": _get_tasks,
    "/api/schedule/status": _get_schedule_status,
    "/api/build/lock": _get_build_lock,
    "/api/build/diff": _get_build_diff,
    "/api/build/steer": _get_build_steer,
    "/api/account/sessions": _get_account_sessions,
    "/api/audit": _get_audit,
    "/api/mcp/config": _get_mcp_config,
    "/api/acp/config": _get_acp_config,
    "/api/slop/rules": _get_slop_rules,
    "/api/pr-triage": _get_pr_triage,
    "/api/onboard/probe": _get_onboard_probe,
    "/api/mcp/export": _get_mcp_export,
    "/api/hooks/snippets": _get_hooks_snippets,
    "/api/stack": _get_stack,
    "/api/integrations": _get_integrations,
    "/api/otel": _get_otel,
    "/api/chatops/status": _get_chatops_status,
}


# ---------------------------------------------------------------------------
# POST handlers — Objects, Inbox, Improvements, Wiki
# ---------------------------------------------------------------------------

def _post_task(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().add_task(ctx.root, p.get("title", ""), p.get("project", ""), p.get("status") or "to-do")


def _post_task_status(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().set_task_status(ctx.root, p.get("id", ""), p.get("status", ""))


def _post_contribution(ctx: RequestContext) -> dict:
    return _ui().set_contribution(ctx.root, ctx.payload)


def _post_contribution_add(ctx: RequestContext) -> dict:
    return _ui().create_contribution(ctx.root, ctx.payload)


def _post_contribution_body(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if "body" not in p:
        raise ui.UiError("body is required")
    return ui.save_public_body(
        ctx.root, p.get("id") or "", p.get("body"),
        expected_updated=str(p.get("expected_updated") or ""),
        expected_sha=str(p.get("expected_sha") or ""),
    )


def _post_repo(ctx: RequestContext) -> dict:
    return _ui().set_repo(ctx.root, ctx.payload.get("id") or "", ctx.payload)


def _post_title(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().set_title(
        ctx.root, p.get("type") or "", p.get("id") or "", p.get("title") or "",
        expected_updated=str(p.get("expected_updated") or ""),
        expected_sha=str(p.get("expected_sha") or ""),
    )


def _post_capture(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().capture(ctx.root, p.get("title", ""), p.get("body", ""), kind=str(p.get("kind") or "note"))


def _post_object(ctx: RequestContext) -> dict:
    return _ui().create_object(ctx.root, ctx.payload)


def _post_object_body(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if "body" not in p:
        raise ui.UiError("body is required")
    return ui.save_body(
        ctx.root, p.get("type") or "", p.get("id") or "", p.get("body"),
        expected_updated=str(p.get("expected_updated") or ""),
        expected_sha=str(p.get("expected_sha") or ""),
    )


def _post_object_delete(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    force = bool(p.get("force"))
    if force and ctx.session_role != "admin":
        raise ui.UiError("admin role required for force delete", 403)
    return ui.delete_object(
        ctx.root, p.get("type") or "", p.get("id") or "", force, tasks=ctx.tasks)


def _post_project_status(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().set_project_status(
        ctx.root, p.get("id") or "", p.get("status") or "",
        expected_updated=str(p.get("expected_updated") or ""),
        expected_sha=str(p.get("expected_sha") or ""),
    )


def _post_inbox_triage(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().triage_inbox(
        ctx.root, p.get("name") or "", p.get("type") or "", p.get("project"), p.get("title"))


def _post_inbox_delete(ctx: RequestContext) -> dict:
    return _ui().delete_inbox(ctx.root, ctx.payload.get("name") or "")


def _post_improve_accept(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, accepting improvements is read-only. "
            "Apply improvements on the machine that runs builds.")
    from ctx import writeback
    try:
        return writeback.accept_improvement(ctx.root, ctx.payload.get("name") or "")
    except writeback.WritebackError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_improve_reject(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import writeback
    try:
        return writeback.reject_improvement(
            ctx.root, ctx.payload.get("name") or "", ctx.payload.get("reason") or "")
    except writeback.WritebackError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_improve_edit(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import writeback
    try:
        return writeback.edit_improvement(
            ctx.root, ctx.payload.get("name") or "", ctx.payload.get("change") or "")
    except writeback.WritebackError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_wiki_action(ctx: RequestContext) -> dict:
    return _ui().wiki_action(ctx.root, ctx.payload.get("action") or "", ctx.payload)


def _post_wiki_sync(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    from ctx import wiki_sync
    shared = ui.shared_server(ctx.root)
    inc_arch = None if "include_architecture" not in p else bool(p.get("include_architecture"))
    try:
        if p.get("project") or p.get("repo"):
            return wiki_sync.sync_space(
                ctx.root,
                project_ref=str(p.get("project") or ""),
                repo_ref=str(p.get("repo") or ""),
                include_architecture=inc_arch,
                dry_run=bool(p.get("dry_run")),
                mirror=not shared,
            )
        return wiki_sync.sync_all(
            ctx.root,
            include_architecture=inc_arch,
            dry_run=bool(p.get("dry_run")),
            mirror=not shared,
        )
    except wiki_sync.WikiSyncError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_wiki_auto(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    shared = ui.shared_server(ctx.root)
    if shared and ("obsidian_vault" in p or p.get("clear_obsidian_vault")):
        raise ui.UiError("Obsidian vault mirroring is only configurable in local mode", 403)
    from ctx import config as _cfg, wiki_sync
    try:
        saved = _cfg.save_wiki_config(
            ctx.root,
            auto_sync=bool(p["auto_sync"]) if "auto_sync" in p else None,
            obsidian_vault=str(p["obsidian_vault"]) if ("obsidian_vault" in p and not shared) else None,
            clear_obsidian_vault=bool(p.get("clear_obsidian_vault")) and not shared,
            obsidian_vault_name=str(p["obsidian_vault_name"]) if "obsidian_vault_name" in p else None,
            architecture_map=bool(p["architecture_map"]) if "architecture_map" in p else None,
        )
    except _cfg.ConfigError as exc:
        raise ui.UiError(str(exc)) from exc
    sync_res = None
    if bool(p.get("sync_now")) or (p.get("auto_sync") is True) or (not shared and str(p.get("obsidian_vault") or "").strip()):
        sync_res = wiki_sync.sync_all(ctx.root, mirror=not shared)
    st = wiki_sync.wiki_sync_status(ctx.root)
    if shared:
        st["abs_wiki_dir"] = ""
        st["config"] = {**saved, "obsidian_vault": ""}
        for sp in st.get("spaces") or []:
            sp["abs_home_path"] = ""
    if sync_res is not None:
        st["sync"] = sync_res
    return st


def _post_wiki_enrich(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("wiki enrichment is only available in local mode", 403)
    p = ctx.payload
    proj = str(p.get("project") or "").strip()
    repo = str(p.get("repo") or "").strip()
    if not proj and not repo:
        raise ui.UiError("wiki enrich requires project or repo")
    from ctx import wiki_sync
    try:
        return wiki_sync.enrich_space(ctx.root, project_ref=proj, repo_ref=repo)
    except wiki_sync.WikiSyncError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_wiki_import(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    shared = ui.shared_server(ctx.root)
    source = str(p.get("source") or "").strip()
    if shared:
        raise ui.UiError("importing local wiki files is only available in local mode", 403)
    proj = str(p.get("project") or "").strip()
    repo = str(p.get("repo") or "").strip()
    if not proj and not repo:
        raise ui.UiError("wiki import requires project or repo")
    from ctx import wiki_sync
    try:
        return wiki_sync.import_wiki(
            ctx.root,
            project_ref=proj,
            repo_ref=repo,
            source=source or None,
            overwrite=bool(p.get("overwrite")),
            max_files=int(p.get("max_files") or 100),
            dry_run=bool(p.get("dry_run")),
            mirror=True,
        )
    except (wiki_sync.WikiSyncError, ValueError) as exc:
        raise ui.UiError(str(exc)) from exc


def _post_wiki_create(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    shared = ui.shared_server(ctx.root)
    source = str(p.get("source") or "").strip()
    if shared and source:
        raise ui.UiError("importing local wiki files is only available in local mode", 403)
    from ctx import wiki_sync
    try:
        return wiki_sync.create_or_import_wiki(
            ctx.root,
            title=str(p.get("title") or ""),
            project_ref=str(p.get("project") or ""),
            repo_ref=str(p.get("repo") or ""),
            source=source or None,
            overwrite=bool(p.get("overwrite")),
            max_files=int(p.get("max_files") or 100),
            dry_run=bool(p.get("dry_run")),
            mirror=not shared,
        )
    except (wiki_sync.WikiSyncError, ValueError) as exc:
        raise ui.UiError(str(exc)) from exc


# ---------------------------------------------------------------------------
# POST handlers — Onboarding, Sync, Models, Evals
# ---------------------------------------------------------------------------

def _post_welcome(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, welcome setup is read-only. Configure deployment on the host.")
    from ctx.onboard import OnboardError, welcome
    try:
        result = welcome(ctx.root, p.get("title") or "", p.get("url"))
    except OnboardError as exc:
        raise ui.UiError(str(exc)) from exc
    mode = p.get("deployment") or "single"
    if mode not in ("single", "multi"):
        raise ui.UiError("deployment must be single or multi")
    from ctx.config import ConfigError, choose
    try:
        chosen = choose(ctx.root, mode)
    except ConfigError as exc:
        raise ui.UiError(str(exc)) from exc
    result["deployment"] = chosen["deployment"]
    save_default = bool(p.get("save_default", False))
    if save_default and not ui.shared_server(ctx.root):
        from ctx.config import save_default_workspace
        try:
            saved = save_default_workspace(ctx.root)
        except ConfigError as exc:
            raise ui.UiError(str(exc)) from exc
        result["saved_default"] = True
        result["default_root"] = str(saved)
    else:
        result["saved_default"] = False
    if chosen.get("access_token"):
        result["access_token"] = chosen["access_token"]
        result["next"] = (
            "Shared server chosen. Start it with Docker, not by opening "
            "this computer to the network: set STEAD_ACCESS_TOKEN to the "
            "token below, then docker compose up --build"
        )
    return result


def _post_onboard(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, onboarding a local checkout is read-only. "
            "Run `stead onboard` on the machine that runs builds.")
    from ctx.onboard import OnboardError, onboard
    run_specify = (
        (not bool(p.get("no_specify")))
        if "no_specify" in p
        else (p.get("run_specify", True) is not False)
    )
    import_docs = (
        (not bool(p.get("no_import_docs")))
        if "no_import_docs" in p
        else (p.get("import_docs", True) is not False)
    )
    try:
        return onboard(
            ctx.root, p.get("title") or "",
            kind=p.get("kind") or "own",
            url=p.get("url"),
            code_path=p.get("path"),
            method=p.get("method") or "spec-kit",
            integration=p.get("integration") or "claude",
            run_specify_init=run_specify,
            import_docs=import_docs,
        )
    except OnboardError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_sync(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().sync_github(
        ctx.root, bool(p.get("offline")),
        repos=p.get("repos"),
        digest=bool(p.get("digest")),
        all_repos=bool(p.get("all_repos")),
        remember=bool(p.get("remember")),
        inbound_prs=bool(p.get("inbound_prs")),
    )


def _post_sync_context(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    push = bool(p.get("push"))
    if push:
        ui._refuse_shared_remote(ctx.root, "sync context push")
        ui._require_confirm(p, "sync context push")
    from ctx.context_sync import ContextSyncError, sync_context
    try:
        return sync_context(ctx.root, push=push, message=str(p.get("message") or ""))
    except ContextSyncError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_sync_tracker(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    try:
        limit = int(p.get("limit") or 50)
    except (TypeError, ValueError) as exc:
        raise ui.UiError("limit must be an integer") from exc
    return ui.sync_tracker(ctx.root, repo=str(p.get("repo") or ""), limit=limit)


def _post_context_mount(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.federation import FederationError, mount_stead
    try:
        return mount_stead(
            ctx.root,
            str(p.get("repo") or p.get("repo_id") or ""),
            str(p.get("path") or ""),
        )
    except FederationError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_context_unmount(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.federation import FederationError, unmount_stead
    rid = str(p.get("repo") or p.get("repo_id") or "")
    try:
        removed = unmount_stead(ctx.root, rid)
    except FederationError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "removed": removed, "repo": rid}


def _model_common_kwargs(ui, p: dict) -> dict:
    kwargs: dict = {
        "provider": p.get("provider") or "",
        "name": p.get("name") or "",
        "base_url": p.get("base_url") or "",
        "api_key": p.get("api_key"),
        "api_key_env": p.get("api_key_env") or None,
        "input_price": ui._opt_float(p, "input_price"),
        "output_price": ui._opt_float(p, "output_price"),
        "call_timeout": ui._opt_int(p, "call_timeout"),
        "context": ui._opt_int(p, "context"),
    }
    mt = ui._opt_int(p, "max_tokens")
    if mt is not None:
        kwargs["max_tokens"] = mt
    if "prompt_caching" in p and p.get("prompt_caching") is not None:
        kwargs["prompt_caching"] = str(p.get("prompt_caching")).lower() in ("1", "true", "yes", "on")
    return kwargs


def _post_model(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, the model endpoint is read-only: "
            "pointing base_url at another server would send the stored "
            "key there, and the configured model drives every scheduled "
            "build on this host. Set it on the machine that runs builds.")
    from ctx.models import ModelError, set_model
    try:
        kwargs = _model_common_kwargs(ui, ctx.payload)
        kwargs["block"] = "reviewer" if ctx.payload.get("review") else "model"
        result = set_model(ctx.root, **kwargs)
        result["ok"] = True
        return result
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_model_test(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.models import ModelError, test_model
    try:
        return test_model(ctx.root, timeout=60)
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_model_bench(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    from ctx.bench import bench_model
    from ctx.models import ModelError
    role = str(p.get("role") or "build").strip() or "build"
    timeout = ui._opt_int(p, "timeout")
    suite = str(p.get("suite") or "").strip()
    bench_kwargs: dict = {"role": role, "timeout": timeout}
    if suite:
        bench_kwargs["suite"] = suite
    if bool(p.get("async")) and ctx.tasks is not None:
        task_id = ctx.tasks.start(
            "model-bench", role,
            lambda progress=None: bench_model(ctx.root, progress=progress, **bench_kwargs),
        )
        return {"ok": True, "task": task_id, "task_id": task_id, "async": True}
    try:
        return bench_model(ctx.root, **bench_kwargs)
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_model_list(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.models import ModelError, list_models
    try:
        result = list_models(ctx.root)
        result["ok"] = True
        return result
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_model_add(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, model profiles are read-only: "
            "pointing base_url at another server or changing api_key_env "
            "could leak host secrets or hijack scheduled builds. "
            "Set them on the machine that runs builds.")
    from ctx.models import ModelError, add_model
    try:
        kwargs = _model_common_kwargs(ui, ctx.payload)
        result = add_model(ctx.root, ctx.payload.get("profile") or "", **kwargs)
        result["ok"] = True
        return result
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_model_remove(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, model profiles are read-only. "
            "Edit them on the machine that runs builds.")
    from ctx.models import ModelError, remove_model
    try:
        result = remove_model(ctx.root, ctx.payload.get("profile") or "")
        result["ok"] = True
        return result
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_model_role(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, model role bindings are read-only. "
            "Edit them on the machine that runs builds.")
    from ctx.models import ModelError, set_role
    try:
        result = set_role(ctx.root, ctx.payload.get("role") or "", ctx.payload.get("profile") or "")
        result["ok"] = True
        return result
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_eval_run(ctx: RequestContext) -> dict:
    return _ui().check_evals(ctx.root, ctx.payload.get("factory") or "")


def _post_eval_status(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.models import ModelError, eval_status
    factory_name = ctx.payload.get("factory") or ""
    try:
        result = eval_status(ctx.root, factory_name, ctx.payload.get("version") or "")
    except ModelError as exc:
        raise ui.UiError(str(exc)) from exc
    checks = ui.check_evals(ctx.root, factory_name)
    result["spec_gates"] = checks["spec_gates"]
    result["check_problems"] = checks["problems"]
    return result


def _post_eval_judge(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    factory_name = p.get("factory") or ""
    case_id = p.get("case") or ""
    version = p.get("version") or ""
    runs = p.get("runs", 1)
    if bool(p.get("async")) and ctx.tasks is not None:
        task_id = ctx.tasks.start(
            "eval-judge", f"{factory_name}:{case_id}",
            lambda _progress=None: ui.judge_eval(ctx.root, factory_name, case_id, version, runs),
        )
        return {"ok": True, "task": task_id, "task_id": task_id, "async": True}
    return ui.judge_eval(ctx.root, factory_name, case_id, version, runs)


def _post_eval_replay(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.models import ModelError
    from ctx.pipeline_eval import PipelineEvalError, run_pipeline_evals
    factory_name = p.get("factory") or "feature-builder"
    case_id = p.get("case") or ""
    live = bool(p.get("live"))
    role = str(p.get("role") or "build")
    mode = str(p.get("mode") or "auto")
    if bool(p.get("async")) and ctx.tasks is not None:
        task_id = ctx.tasks.start(
            "eval-replay", factory_name,
            lambda progress=None: run_pipeline_evals(
                ctx.root, factory_name, case_id=case_id, live=live, role=role,
                mode=mode, progress=progress,
            ),
        )
        return {"ok": True, "task": task_id, "task_id": task_id, "async": True}
    try:
        return run_pipeline_evals(
            ctx.root, factory_name, case_id=case_id, live=live, role=role, mode=mode)
    except (PipelineEvalError, ModelError) as exc:
        raise ui.UiError(str(exc)) from exc


def _post_prompt_promote(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().promote_prompt(ctx.root, p.get("factory") or "", p.get("version") or "")


# ---------------------------------------------------------------------------
# POST handlers — Factories, Pipeline, Build, Review, Delivery
# ---------------------------------------------------------------------------

def _post_factory_run(ctx: RequestContext) -> dict:
    return _ui().shadow_run(ctx.root, ctx.payload)


def _post_run_verdict(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().set_run_verdict(
        ctx.root, p.get("id"), p.get("verdict") or "", p.get("output"),
        remember=bool(p.get("remember")),
    )


def _post_run_log(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().log_run(
        ctx.root,
        p.get("factory") or "",
        p.get("task") or "",
        p.get("prompt_version") or "",
        output=p.get("output"),
        verdict=p.get("verdict") or "pending",
        project=p.get("project") or None,
        mode=p.get("mode") or "shadow",
    )


def _post_run_file(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().file_run(ctx.root, p.get("id"), p.get("title"))


def _post_task_cancel(ctx: RequestContext) -> dict:
    ui = _ui()
    tid = str(ctx.payload.get("id") or "").strip()
    if not tid:
        raise ui.UiError("task id is required")
    snap = ctx.tasks.cancel(tid)
    if snap is None:
        raise ui.UiError("task not found", 404)
    return {"ok": True, "task": snap}


def _post_factory_defaults(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, factory defaults are read-only: they "
            "set the trigger and autonomy ceiling for every repo without "
            "explicit values, and a scheduled build on this host would "
            "execute under them. Set them on the machine that runs builds.")
    from ctx.autonomy import AutonomyError, set_defaults
    try:
        result = set_defaults(
            ctx.root,
            trigger=p.get("trigger") or None,
            reach=p.get("reach") or None,
            max_builds_per_day=ui._opt_int(p, "max_builds_per_day"),
            build_minutes=ui._opt_int(p, "build_minutes"),
            max_tokens_per_build=ui._opt_int(p, "max_tokens_per_build"),
            max_cost_per_build_usd=ui._opt_float(p, "max_cost_per_build_usd"),
            max_spend_per_day_usd=ui._opt_float(p, "max_spend_per_day_usd"),
            max_spend_per_month_usd=ui._opt_float(p, "max_spend_per_month_usd"),
        )
        result["ok"] = True
        return result
    except AutonomyError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_factory_new(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().new_factory(
        ctx.root,
        p.get("name") or "",
        p.get("title") or "",
        input_kind=str(p.get("input") or "project"),
        template=str(p.get("template") or ""),
    )


def _post_factory_delete(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().delete_factory(ctx.root, p.get("name") or "", force=bool(p.get("force")))


def _post_factory_watch(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    want_build = bool(p.get("build"))
    want_publish = bool(p.get("publish"))
    want_merge = bool(p.get("merge"))
    workers = max(1, min(int(ui._opt_int(p, "workers") or 1), 8))
    if want_publish or want_merge:
        ui._require_confirm(p, "watch publish")
        ui._refuse_shared_remote(ctx.root)
    if want_build and bool(p.get("async")):
        ui.require_local_execution(ctx.root)
        task_id = ctx.tasks.start(
            "watch",
            f"workers={workers}",
            lambda _progress=None: ui.watch_now(
                ctx.root, True, publish=want_publish, merge=want_merge, workers=workers),
        )
        return {"ok": True, "task": task_id, "task_id": task_id, "async": True}
    return ui.watch_now(ctx.root, want_build, publish=want_publish, merge=want_merge, workers=workers)


def _post_factory_stop(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("on a shared server, the build stop switch is read-only.")
    return ui.set_stopped(ctx.root, True)


def _post_factory_start(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("on a shared server, the build stop switch is read-only.")
    return ui.set_stopped(ctx.root, False)


def _post_factory_publish(ctx: RequestContext) -> dict:
    ui = _ui()
    ui._require_confirm(ctx.payload, "publish")
    return ui.publish_contribution(
        ctx.root, ctx.payload.get("contribution") or "",
        include_proof=bool(ctx.payload.get("include_proof")),
    )


def _post_factory_merge(ctx: RequestContext) -> dict:
    ui = _ui()
    ui._require_confirm(ctx.payload, "merge")
    return ui.merge_contribution(
        ctx.root, ctx.payload.get("contribution") or "", cleanup=bool(ctx.payload.get("cleanup")))


def _post_factory_comment(ctx: RequestContext) -> dict:
    ui = _ui()
    ui._require_confirm(ctx.payload, "comment")
    return ui.comment_contribution(
        ctx.root, ctx.payload.get("contribution") or "", ctx.payload.get("pr_url") or "")


def _post_contribution_file(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    ui._require_confirm(p, "file_issue")
    ui._refuse_shared_remote(ctx.root)
    from ctx.issue_file import IssueFileError, file_issue
    try:
        labels = p.get("labels") if isinstance(p.get("labels"), list) else []
        return file_issue(ctx.root, p.get("contribution") or "", labels=labels)
    except IssueFileError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_spec_approve(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    contribution = p.get("contribution") or ""
    want_build = bool(p.get("build"))
    if want_build:
        if p.get("publish") or p.get("merge"):
            ui._require_confirm(p, "build publish/merge")
            ui._refuse_shared_remote(ctx.root)
        build_opts = (
            ui._opt_int(p, "max_minutes"),
            ui._opt_int(p, "max_tokens"),
            ui._opt_float(p, "max_cost"),
            ui._opt_int(p, "max_steps"),
            ui._opt_int(p, "wait_minutes"),
            ui._opt_int(p, "repair_rounds"),
        )
    result = ui.approve_spec(ctx.root, contribution)
    if want_build:
        pub_opt = p["publish"] if "publish" in p else None
        started = ui.build_task(
            ctx.root, contribution,
            build_opts[0], build_opts[1], build_opts[2], build_opts[3], ctx.tasks,
            resume=bool(p.get("resume")),
            retry=bool(p.get("retry")),
            publish=pub_opt,
            merge=bool(p.get("merge")),
            wait=bool(p.get("wait")),
            wait_minutes=build_opts[4],
            repair_rounds=build_opts[5],
            reach=p.get("reach") or None,
            include_proof=bool(p.get("include_proof")),
        )
        result = {**result, **started}
    return result


def _post_spec_acceptance(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().run_spec_acceptance(
        ctx.root, p.get("contribution") or "", code_path=str(p.get("path") or ""))


def _post_spec_reject(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().reject_spec(
        ctx.root, p.get("contribution") or "", p.get("reason") or "")


def _post_spec_split(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    contribution = str(p.get("contribution") or "").strip()
    if not contribution:
        raise ui.UiError("contribution is required")
    max_slices = ui._opt_int(p, "max_slices")
    deterministic = bool(p.get("deterministic"))
    from ctx.spec_split import split_spec_into_slices
    try:
        return split_spec_into_slices(
            ctx.root,
            contribution,
            max_slices=max_slices if max_slices is not None else 4,
            deterministic=deterministic,
            dag=bool(p.get("dag")),
            stack=bool(p.get("stack")),
        )
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_spec_draft(ctx: RequestContext) -> dict:
    p = ctx.payload
    prof = str(p.get("profile") or "").strip().lower() or None
    return _ui().draft_spec_task(
        ctx.root, p.get("contribution") or "", bool(p.get("redraft")),
        ctx.tasks, profile=prof)


def _post_spec_draft_all(ctx: RequestContext) -> dict:
    return _ui().draft_all_specs_task(ctx.root, ctx.tasks)


def _post_build(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if p.get("publish") or p.get("merge"):
        ui._require_confirm(p, "build publish/merge")
        ui._refuse_shared_remote(ctx.root)
    pub_opt = p["publish"] if "publish" in p else None
    return ui.build_task(
        ctx.root, p.get("contribution") or "",
        ui._opt_int(p, "max_minutes"),
        ui._opt_int(p, "max_tokens"),
        ui._opt_float(p, "max_cost"),
        ui._opt_int(p, "max_steps"), ctx.tasks,
        resume=bool(p.get("resume")),
        retry=bool(p.get("retry")),
        publish=pub_opt,
        merge=bool(p.get("merge")),
        wait=bool(p.get("wait")),
        wait_minutes=ui._opt_int(p, "wait_minutes"),
        repair_rounds=ui._opt_int(p, "repair_rounds"),
        reach=p.get("reach") or None,
        include_proof=bool(p.get("include_proof")),
        steer_note=str(p.get("steer") or p.get("steer_note") or ""),
    )


def _post_build_steer(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().steer_build(
        ctx.root,
        str(p.get("contribution") or ""),
        str(p.get("note") or ""),
        ctx.tasks,
        resume=bool(p.get("resume")),
    )


def _post_repo_detect_checks(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    from ctx import safety as _safety
    found = objects.find(ctx.root, "repo", ctx.payload.get("repo") or "")
    if found is None:
        raise ui.UiError("repo not found", 404)
    _rpath, rmeta, _rbody = found
    raw_code = str(ctx.payload.get("code_path") or rmeta.get("code_path") or "").strip()
    return _safety.detect_checks(Path(raw_code)) if raw_code else {
        "detected": False, "command": "", "stack": "", "reason": "set code_path first",
    }


def _post_repair(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    push = (not bool(p.get("no_push"))) if "no_push" in p else bool(p.get("push", True))
    if push:
        ui._require_confirm(p, "CI repair push")
        ui._refuse_shared_remote(ctx.root)
    contribution = p.get("contribution") or ""
    flaky_opt = ui._opt_int(p, "flaky_retries")
    flaky_retries = 1 if flaky_opt is None else max(0, flaky_opt)
    from ctx.repair import RepairError, repair_ci
    if ctx.tasks is not None:
        def _run_repair(progress):
            return repair_ci(
                ctx.root, contribution, push=push,
                flaky_retries=flaky_retries, progress=progress,
            )
        tid = ctx.tasks.start("repair", contribution, _run_repair)
        return {"ok": True, "task": tid}
    try:
        return repair_ci(ctx.root, contribution, push=push, flaky_retries=flaky_retries)
    except RepairError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_build_lock_remove(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, build locks are read-only. "
            "Manage locks on the machine that runs builds.")
    return ui.clear_build_lock(
        ctx.root, ctx.payload.get("contribution") or "", force=bool(ctx.payload.get("force")))


def _post_review(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().review_task(
        ctx.root, p.get("contribution") or "", ctx.tasks,
        require_independent=bool(p.get("require_independent")),
        walkthrough=bool(p.get("walkthrough", True)),
    )


def _post_test_quality(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.test_quality import TestQualityError, inspect_target
    try:
        res = inspect_target(
            ctx.root,
            path=str(p.get("path") or ""),
            contribution=str(p.get("contribution") or ""),
            allow_arbitrary_path=False,
        )
    except TestQualityError as exc:
        raise ui.UiError(str(exc)) from exc
    if str(p.get("format") or "").strip().lower() == "sarif":
        from ctx import sarif
        res = {**res, "sarif": sarif.to_sarif("stead-test-quality", res.get("findings") or [])}
    return res


def _require_local_note_access(ui, ctx: RequestContext) -> None:
    if ui.shared_server(ctx.root):
        raise ui.UiError(
            "on a shared server, local review notes are unavailable. "
            "Manage local review notes on the machine that runs builds.")
    if (ctx.session_role or "admin").strip().lower() == "viewer":
        raise ui.UiError("viewer accounts are read-only", 403)


def _post_review_note_add(ctx: RequestContext) -> dict:
    ui = _ui()
    _require_local_note_access(ui, ctx)
    p = ctx.payload
    from ctx.local_review import LocalReviewError, add_note
    try:
        note = add_note(
            ctx.root,
            str(p.get("contribution") or ""),
            path=str(p.get("path") or ""),
            line=p.get("line"),
            body=str(p.get("body") or ""),
        )
    except LocalReviewError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "note": note}


def _post_review_note_clear(ctx: RequestContext) -> dict:
    ui = _ui()
    _require_local_note_access(ui, ctx)
    p = ctx.payload
    from ctx.local_review import LocalReviewError, clear_notes
    note_id = p.get("id") if p.get("id") is not None else p.get("note_id")
    try:
        removed = clear_notes(
            ctx.root,
            str(p.get("contribution") or ""),
            note_id=str(note_id).strip() if note_id is not None else None,
        )
    except LocalReviewError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "removed": removed}


def _post_review_address(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    local = bool(p.get("local"))
    push = False if local else (not bool(p.get("no_push")))
    if push:
        ui._refuse_shared_remote(ctx.root, "address review push")
        ui._require_confirm(p, "address review push")
    return ui.address_review_task(
        ctx.root, p.get("contribution") or "", push, ctx.tasks, local=local,
    )


def _post_metrics_mark(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().metrics_mark(
        ctx.root, p.get("record") or "",
        str(p.get("correct")).lower() == "true",
        rule=p.get("rule") or "",
    )


# ---------------------------------------------------------------------------
# POST handlers — Context, Settings, People, Maintenance
# ---------------------------------------------------------------------------

def _post_context_compact(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.events import EventError, compact_quarter
    dry_run = bool(p.get("dry_run", True))
    if not dry_run:
        ui._require_confirm(p, "quarterly history compaction")
    try:
        comp_kwargs: dict = {
            "dry_run": dry_run,
            "include_private": bool(p.get("include_private")),
        }
        if p.get("generate"):
            comp_kwargs["generate"] = True
        return compact_quarter(ctx.root, str(p.get("quarter") or ""), **comp_kwargs)
    except EventError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_context_publish(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.stead_publish import SteadPublishError, publish_stead_dir
    raw_dir = str(p.get("dir") or "").strip()
    target_dir = Path(raw_dir) if raw_dir else None
    try:
        pub_kwargs: dict = {"target_dir": target_dir}
        if p.get("dry_run"):
            pub_kwargs["dry_run"] = True
        return publish_stead_dir(ctx.root, p.get("repo") or "", **pub_kwargs)
    except SteadPublishError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_settings(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    from ctx.config import ConfigError, choose, rotate_token
    try:
        if p.get("rotate"):
            token = rotate_token(ctx.root)
            return {"ok": True, "access_token": token}
        target_mode = p.get("deployment") or "single"
        if ui.shared_server(ctx.root) and target_mode != "multi":
            raise ui.UiError(
                "on a shared server, deployment mode cannot be switched "
                "to single-user from the cockpit.")
        result = choose(ctx.root, target_mode)
        result["ok"] = True
        return result
    except ConfigError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_settings_ui(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.config import ConfigError, save_ui_mode
    try:
        saved = save_ui_mode(ctx.root, str(ctx.payload.get("mode") or ""))
    except ConfigError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "mode": saved}


def _post_actor_use(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.actors import ActorError, use
    try:
        return {"ok": True, "actor": use(ctx.root, ctx.payload.get("id") or "")}
    except ActorError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_actor(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().add_actor(ctx.root, p.get("title") or "", p.get("kind") or "human")


def _post_account(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    from ctx.accounts import AccountError, add
    try:
        role = (p.get("role") or "admin").strip().lower()
        shown = add(ctx.root, p.get("name") or "", p.get("actor") or "", role=role)
    except AccountError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "name": (p.get("name") or "").strip().lower(), "role": role, "password": shown}


def _post_account_role(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    from ctx.accounts import AccountError, set_role
    try:
        updated = set_role(ctx.root, p.get("name") or "", p.get("role") or "")
    except AccountError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, **updated}


def _post_account_reset(ctx: RequestContext) -> dict:
    return _ui().reset_account(ctx.root, ctx.payload.get("name") or "")


def _post_account_delete(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import sessions as session_store
    from ctx.accounts import AccountError, delete
    name = str(ctx.payload.get("name") or "")
    try:
        res = delete(ctx.root, name)
    except AccountError as exc:
        raise ui.UiError(str(exc)) from exc
    session_store.revoke_account_sessions(ctx.root, res["name"])
    return {"ok": True, **res}


def _post_account_disable(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import sessions as session_store
    from ctx.accounts import AccountError, set_disabled
    name = str(ctx.payload.get("name") or "")
    disabled = bool(ctx.payload.get("disabled", True))
    try:
        res = set_disabled(ctx.root, name, disabled)
    except AccountError as exc:
        raise ui.UiError(str(exc)) from exc
    if disabled:
        session_store.revoke_account_sessions(ctx.root, res["name"])
    return {"ok": True, **res}


def _post_account_password(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.accounts import AccountError, change_password
    target = ctx.session_account or str(ctx.payload.get("name") or "")
    if not target:
        raise ui.UiError("signed-in account required")
    try:
        res = change_password(
            ctx.root,
            target,
            str(ctx.payload.get("current_password") or ""),
            str(ctx.payload.get("new_password") or ""),
        )
    except AccountError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, **res}


def _post_account_sessions_revoke(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import sessions as session_store
    p = ctx.payload
    if p.get("all"):
        count = session_store.revoke_all_sessions(ctx.root)
        return {"ok": True, "revoked": count, "scope": "all"}
    if p.get("name"):
        count = session_store.revoke_account_sessions(ctx.root, str(p.get("name") or ""))
        return {"ok": True, "revoked": count, "scope": "account"}
    if p.get("id"):
        count = session_store.revoke_session_id(ctx.root, str(p.get("id") or ""))
        return {"ok": True, "revoked": count, "scope": "session"}
    raise ui.UiError("specify id, name, or all=true to revoke sessions")


def _post_account_repos(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.accounts import AccountError, set_allowed_repos
    p = ctx.payload
    try:
        res = set_allowed_repos(ctx.root, str(p.get("name") or ""), p.get("repos"))
    except AccountError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, **res}


def _post_settings_theme(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.config import ConfigError, save_ui_theme
    try:
        theme = save_ui_theme(ctx.root, str(ctx.payload.get("theme") or ""))
    except ConfigError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "theme": theme}


def _post_init(ctx: RequestContext) -> dict:
    return _ui().rebuild_index(ctx.root, reset=bool(ctx.payload.get("reset")))


def _post_upgrade(ctx: RequestContext) -> dict:
    from ctx import factory
    dry_run = bool(ctx.payload.get("dry_run", False))
    return factory.upgrade_factories(ctx.root, apply=not dry_run)


def _post_doctor_fix(ctx: RequestContext) -> dict:
    p = ctx.payload
    return _ui().doctor_fix(
        ctx.root,
        dry_run=bool(p.get("dry_run")),
        drift=bool(p.get("drift")),
        repo=str(p.get("repo") or ""),
    )


def _post_gc(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.gc import GcError, collect_runs
    dry_run = bool(p.get("dry_run", True))
    if not dry_run:
        ui._require_confirm(p, "run-log pruning")
    older_than = ui._opt_int(p, "older_than_days")
    keep_last = ui._opt_int(p, "keep_last")
    try:
        return collect_runs(
            ctx.root,
            older_than_days=30 if older_than is None else older_than,
            keep_last=20 if keep_last is None else keep_last,
            factory=str(p.get("factory") or ""),
            prune_orphans=bool(p.get("prune_orphans", True)),
            dry_run=dry_run,
        )
    except GcError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_backup(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.backup import BackupError, create_backup
    raw_out = str(p.get("out") or "").strip()
    encrypt = bool(p.get("encrypt"))
    passphrase = ""
    if encrypt:
        env_name = str(p.get("passphrase_env") or "STEAD_BACKUP_PASSPHRASE").strip() or "STEAD_BACKUP_PASSPHRASE"
        passphrase = os.environ.get(env_name, "")
        if not passphrase:
            raise ui.UiError(f"encrypted backup requires environment variable {env_name} to be set")
    try:
        return create_backup(
            ctx.root,
            out_path=Path(raw_out) if raw_out else None,
            include_private=bool(p.get("include_private", True)),
            passphrase=passphrase,
            include_private_config=bool(p.get("include_private_config")),
        )
    except BackupError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_restore(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.backup import BackupError, is_encrypted_backup, restore_backup

    raw_archive = str(p.get("archive") or "").strip()
    if not raw_archive:
        raise ui.UiError("archive is required")

    # Resolve archive strictly against an allowlist listing of private/backups/
    # so client input never constructs an arbitrary filesystem path.
    backups_dir = ctx.root / "private" / "backups"
    archive_path: Path | None = None
    if backups_dir.is_dir() and not backups_dir.is_symlink():
        for child in backups_dir.iterdir():
            if child.is_symlink() or not child.is_file():
                continue
            if child.name == raw_archive or str(child.resolve()) == raw_archive:
                archive_path = child
                break
    if archive_path is None:
        raise ui.UiError(f"backup archive not found in private/backups/: {raw_archive}", 404)

    env_name = str(p.get("passphrase_env") or "STEAD_BACKUP_PASSPHRASE").strip() or "STEAD_BACKUP_PASSPHRASE"
    passphrase = os.environ.get(env_name, "")
    include_private_config = bool(p.get("include_private_config"))
    if (is_encrypted_backup(archive_path) or include_private_config) and not passphrase:
        raise ui.UiError(f"encrypted backup restore requires environment variable {env_name} to be set")

    try:
        return restore_backup(
            ctx.root,
            archive_path,
            force=bool(p.get("force")),
            passphrase=passphrase,
            include_private_config=include_private_config,
        )
    except BackupError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_mcp_export(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx import agent_exports

    repo_ref = str(p.get("repo") or "").strip()
    if not repo_ref:
        raise ui.UiError("repo is required")
    found = objects.find(ctx.root, "repo", repo_ref)
    if found is None:
        raise ui.UiError(f"repo not found: {repo_ref}", 404)
    _rpath, rmeta, _rbody = found
    rid = str(rmeta.get("id") or repo_ref)
    if ctx.allowed_repos is not None and rid not in ctx.allowed_repos:
        raise ui.UiError("access denied for this repository", 403)
    raw_code = str(rmeta.get("code_path") or "").strip()
    if not raw_code:
        raise ui.UiError(f"repo {rid} has no code_path configured")
    dest = Path(raw_code).expanduser()
    if dest.is_symlink() or not dest.is_dir():
        raise ui.UiError(f"repo code_path is not a directory: {raw_code}")

    target = str(p.get("target") or "all").strip().lower() or "all"
    if target not in agent_exports.EXPORT_TARGETS:
        raise ui.UiError(f"target must be one of {', '.join(agent_exports.EXPORT_TARGETS)}")
    action = str(p.get("action") or "write").strip().lower()
    if action == "check_drift":
        try:
            drift = agent_exports.check_export_drift(ctx.root, dest, repo_id=rid, target=target)
        except ValueError as exc:
            raise ui.UiError(str(exc)) from exc
        return {
            "ok": True,
            "action": "check_drift",
            "repo": rid,
            "target": target,
            "drift": drift,
            "clean": len(drift) == 0,
        }
    if action == "write":
        overwrite = bool(p.get("overwrite", True))
        try:
            res = agent_exports.export_to_directory(
                ctx.root, dest, repo_id=rid, target=target, overwrite=overwrite,
            )
        except ValueError as exc:
            raise ui.UiError(str(exc)) from exc
        return {"ok": True, "action": "write", "repo": rid, "target": target, **res}
    raise ui.UiError("action must be 'write' or 'check_drift'")


def _post_hook(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    if p.get("revoke"):
        return ui.hook_revoke(ctx.root)
    if p.get("create"):
        return ui.hook_new(ctx.root)
    return ui.hook_view(ctx.root)


def _post_schedule(ctx: RequestContext) -> dict:
    ui = _ui()
    p = ctx.payload
    action = str(p.get("action") or "").strip().lower()
    if action == "uninstall" or p.get("uninstall"):
        if ui.shared_server(ctx.root):
            raise ui.UiError(
                "on a shared server, uninstalling scheduled host jobs is "
                "read-only. Manage schedules on the machine that runs builds.")
        from ctx.schedule import ScheduleError, uninstall
        job = str(p.get("job") or ("monitor" if p.get("interval") else "all")).strip().lower() or "all"
        try:
            return uninstall(ctx.root, job=job)
        except ScheduleError as exc:
            raise ui.UiError(str(exc)) from exc
    interval = p.get("interval") or None
    watch = bool(p.get("watch")) or bool(interval)
    merge = bool(p.get("merge"))
    if p.get("install") or action == "install":
        if ui.shared_server(ctx.root):
            raise ui.UiError(
                "on a shared server, installing scheduled host jobs is "
                "read-only. Install schedules on the machine that runs builds.")
        return ui.schedule_install(
            ctx.root, p.get("project") or None, interval=interval, watch=watch, merge=merge)
    return ui.schedule_view(
        ctx.root, p.get("project") or None, interval=interval, watch=watch, merge=merge)


def _post_mcp_check(ctx: RequestContext) -> dict:
    from ctx import mcp_server
    p = ctx.payload
    return mcp_server.run_self_test(
        ctx.root,
        public_only=bool(p.get("public_only", False)),
        allow_writes=bool(p.get("allow_writes", False)),
    )


def _post_slop_rules_add(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import slop

    try:
        return slop.add_rule_from_payload(ctx.root, ctx.payload)
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_slop_rules_remove(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import slop

    try:
        return slop.remove_rule_by_id(ctx.root, ctx.payload.get("id") or "")
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_slop_check(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx import slop

    p = ctx.payload
    contrib = str(p.get("contribution") or "").strip()
    file_path = str(p.get("path") or "").strip()
    repo_ref = str(p.get("repo") or "").strip()
    diff_range = str(p.get("diff_range") or p.get("git_diff") or p.get("diff") or "").strip()
    staged = bool(p.get("staged"))
    if contrib or file_path or repo_ref or diff_range or staged:
        ui.require_local_execution(ctx.root)

    cwd: Path | None = None
    if repo_ref:
        found = objects.find(ctx.root, "repo", repo_ref)
        if found is None:
            raise ui.UiError(f"repo not found: {repo_ref}", 404)
        rid = str(found[1].get("id") or repo_ref)
        if ctx.allowed_repos is not None and rid not in ctx.allowed_repos:
            raise ui.UiError("access denied for this repository", 403)
        raw_code = str(found[1].get("code_path") or "").strip()
        if not raw_code:
            raise ui.UiError(f"repo {rid} has no code_path configured")
        code_dir = Path(raw_code).expanduser()
        if code_dir.is_symlink() or not code_dir.is_dir():
            raise ui.UiError(f"repo code_path is not a directory: {raw_code}")
        cwd = code_dir
    elif diff_range or staged:
        cwd = ctx.root

    try:
        res = slop.check_target(
            ctx.root,
            contribution=contrib,
            path=file_path,
            text=p.get("text"),
            rel_path=str(p.get("rel_path") or "snippet.py"),
            allow_arbitrary_path=False,
            git_diff=diff_range,
            staged=staged,
            cwd=cwd,
        )
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc
    if str(p.get("format") or "").strip().lower() == "sarif":
        from ctx import sarif
        res = {**res, "sarif": sarif.to_sarif("stead-slop", res.get("findings") or [])}
    return res


def _post_demo_seed(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("demo workspace seeding is only available in local mode", 403)
    from ctx.demo import DemoError, seed_demo
    try:
        return seed_demo(ctx.root)
    except DemoError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_demo_clear(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("demo workspace clearing is only available in local mode", 403)
    from ctx.demo import DemoError, clear_demo
    try:
        return clear_demo(ctx.root)
    except DemoError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_workspace_default(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("default workspace setting is only available in local mode", 403)
    from ctx.config import (
        ConfigError,
        clear_default_workspace,
        save_default_workspace,
    )
    action = str(ctx.payload.get("action") or "set").strip().lower()
    if action == "clear":
        cleared = clear_default_workspace()
        return {"ok": True, "default_root": "", "is_default": False, "cleared": cleared}
    if action != "set":
        raise ui.UiError("action must be 'set' or 'clear'")
    try:
        saved = save_default_workspace(ctx.root)
    except ConfigError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "default_root": str(saved), "is_default": True}


def _post_workspace_open(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("switching workspaces is only available in local mode", 403)
    if ctx.tasks is not None and ctx.tasks.active_targets():
        raise ui.UiError(
            "cannot switch workspaces while background tasks are running; wait or cancel them first",
            409,
        )
    from ctx.config import ConfigError, open_existing_workspace
    raw_path = str(ctx.payload.get("path") or "").strip()
    save_default = bool(ctx.payload.get("save_default", True))
    try:
        return open_existing_workspace(raw_path, save_default=save_default)
    except ConfigError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_settings_onboarding(ctx: RequestContext) -> dict:
    from ctx.config import save_onboarding_dismissed
    dismissed = bool(ctx.payload.get("dismissed", True))
    saved = save_onboarding_dismissed(ctx.root, dismissed)
    return {"ok": True, "onboarding_dismissed": saved}


def _post_notify_config(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.notify import NotifyError, save_notify_config
    p = ctx.payload
    try:
        saved = save_notify_config(
            ctx.root,
            desktop=bool(p["desktop"]) if "desktop" in p else None,
            bell=bool(p["bell"]) if "bell" in p else None,
            webhook_url=str(p["webhook_url"]) if "webhook_url" in p else None,
            webhook_kind=str(p["webhook_kind"]) if "webhook_kind" in p else None,
            events=list(p["events"]) if isinstance(p.get("events"), list) else None,
            clear_webhook=bool(p.get("clear_webhook")),
        )
    except NotifyError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "notify": saved}


def _post_notify_test(ctx: RequestContext) -> dict:
    from ctx.notify import test_notification
    return test_notification(ctx.root)


def _post_mcp_http(ctx: RequestContext) -> dict:
    """Streamable & MCP 2.0 (2026-07-28) stateless HTTP endpoint (/mcp)."""
    from ctx import mcp_server
    shared = _ui().shared_server(ctx.root)
    public_only = (
        (ctx.query.get("public_only") or "").strip().lower() in ("1", "true", "yes")
        or (shared and ctx.allowed_repos is not None)
    )
    want_writes = (ctx.query.get("allow_writes") or "").strip().lower() in ("1", "true", "yes")
    allow_writes = bool(want_writes and not public_only and (not shared or ctx.session_role == "admin"))
    return mcp_server.handle_stateless_http(
        ctx.root,
        ctx.payload,
        headers=ctx.headers,
        public_only=public_only,
        allow_writes=allow_writes,
    )


def _post_acp_check(ctx: RequestContext) -> dict:
    from ctx import acp_server
    p = ctx.payload
    return acp_server.run_acp_self_test(
        ctx.root,
        public_only=bool(p.get("public_only", False)),
    )


def _post_stack(ctx: RequestContext) -> dict:
    ui = _ui()
    ui.require_local_execution(ctx.root)
    p = ctx.payload
    from ctx.stack import StackError, restack_branches, stack_graph
    action = str(p.get("action") or "restack").strip().lower()
    repo_ref = str(p.get("repo") or "").strip()
    if action == "status":
        return {"ok": True, **stack_graph(ctx.root, repo_ref=repo_ref)}
    if action != "restack":
        raise ui.UiError("action must be 'status' or 'restack'")
    if not repo_ref:
        raise ui.UiError("repo is required for restack")
    try:
        return restack_branches(ctx.root, repo_ref, dry_run=bool(p.get("dry_run")))
    except StackError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_context_bench(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.context_bench import ContextBenchError, run_bench
    p = ctx.payload
    raw_cases = p.get("cases") if isinstance(p.get("cases"), list) else None
    try:
        return run_bench(ctx.root, cases=raw_cases)
    except ContextBenchError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_chatops(ctx: RequestContext) -> dict:
    """Strictly HTTPS + cryptographically verified ChatOps action endpoint."""
    ui = _ui()
    if not ctx.tls_enabled:
        raise ui.UiError(
            "ChatOps endpoint refused: HTTPS/TLS transport is required (plaintext HTTP is forbidden)",
            403,
        )
    from ctx import chatops
    if not chatops.load_chatops_config(ctx.root)["enabled"]:
        raise ui.UiError("ChatOps is disabled in workspace settings", 403)
    p = ctx.payload
    provider = str(p.get("provider") or "").strip().lower()
    action = str(p.get("action") or "").strip().lower()
    target_id = str(p.get("target_id") or p.get("contribution") or "").strip()
    note = str(p.get("note") or "")
    expected_spec_sha = str(p.get("expected_spec_sha") or p.get("spec_sha") or "")
    headers = {str(k).lower(): str(v) for k, v in (ctx.headers or {}).items()}
    raw_body = ctx.raw_body if ctx.raw_body is not None else ui._json(p)

    verified = False
    if provider == "slack":
        sig = headers.get("x-slack-signature", "")
        ts = headers.get("x-slack-request-timestamp", "")
        secret = os.environ.get("STEAD_SLACK_SIGNING_SECRET", "")
        if sig and ts and secret:
            verified = chatops.verify_slack_request(raw_body, ts, sig, secret)
    elif provider == "telegram":
        tok = headers.get("x-telegram-bot-api-secret-token", "")
        expected = os.environ.get("STEAD_TELEGRAM_SECRET_TOKEN", "")
        nonce = str(p.get("update_id") or headers.get("x-request-id") or "")
        if tok and expected:
            verified = chatops.verify_telegram_request(tok, expected, nonce=nonce)
    elif provider == "discord":
        sig = headers.get("x-signature-ed25519", "")
        ts = headers.get("x-signature-timestamp", "")
        pubkey = os.environ.get("STEAD_DISCORD_PUBLIC_KEY", "")
        if sig and ts and pubkey:
            try:
                verified = chatops.verify_discord_request(raw_body, ts, sig, pubkey)
            except chatops.ChatOpsSecurityError as exc:
                raise ui.UiError(str(exc), 403) from exc

    try:
        return chatops.handle_chatops_action(
            ctx.root,
            provider=provider,
            action=action,
            target_id=target_id,
            note=note,
            expected_spec_sha=expected_spec_sha,
            is_https=bool(ctx.tls_enabled),
            verified=verified,
        )
    except chatops.ChatOpsSecurityError as exc:
        raise ui.UiError(str(exc), 403) from exc
    except chatops.ChatOpsError as exc:
        raise ui.UiError(str(exc), 400) from exc


def _post_chatops_config(ctx: RequestContext) -> dict:
    from ctx import chatops
    p = ctx.payload
    en = bool(p["enabled"]) if "enabled" in p and p["enabled"] is not None else None
    chatops.save_chatops_config(ctx.root, enabled=en)
    return {
        "ok": True,
        "chatops": chatops.chatops_status(ctx.root, tls_enabled=_tls_configured(ctx)),
    }


def _post_otel_config(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.otel import OtelError, save_otel_config
    p = ctx.payload
    try:
        saved = save_otel_config(
            ctx.root,
            enabled=bool(p["enabled"]) if "enabled" in p and p["enabled"] is not None else None,
            endpoint=str(p["endpoint"]) if "endpoint" in p and p["endpoint"] is not None else None,
            headers_env=str(p["headers_env"]) if "headers_env" in p and p["headers_env"] is not None else None,
            service_name=str(p["service_name"]) if "service_name" in p and p["service_name"] is not None else None,
            include_prompts=(
                bool(p["include_prompts"])
                if "include_prompts" in p and p["include_prompts"] is not None
                else None
            ),
        )
    except OtelError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "otel": saved}


def _post_embeddings_config(ctx: RequestContext) -> dict:
    ui = _ui()
    from ctx.semantic import SemanticError, save_embeddings_config
    p = ctx.payload
    try:
        saved = save_embeddings_config(
            ctx.root,
            enabled=bool(p["enabled"]) if "enabled" in p else None,
            provider=str(p["provider"]) if p.get("provider") else None,
            model=str(p["model"]) if p.get("model") else None,
            base_url=str(p["base_url"]) if "base_url" in p else None,
            key_env=str(p["key_env"]) if p.get("key_env") else None,
        )
    except SemanticError as exc:
        raise ui.UiError(str(exc)) from exc
    return {"ok": True, "embeddings": saved}


def _post_embeddings_index(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("embedding indexing is only available in local mode", 403)
    from ctx.semantic import SemanticError, index_embeddings
    try:
        return index_embeddings(ctx.root, force=bool(ctx.payload.get("force")))
    except SemanticError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_tracker_comment(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("posting tracker comments is refused on a shared server", 403)
    from ctx.tracker import TrackerError, comment_tracker_issue
    p = ctx.payload
    try:
        return comment_tracker_issue(
            ctx.root,
            str(p.get("repo") or ""),
            str(p.get("issue_key") or ""),
            str(p.get("body") or ""),
            dry_run=bool(p.get("dry_run")),
        )
    except TrackerError as exc:
        raise ui.UiError(str(exc)) from exc


def _post_hooks_install(ctx: RequestContext) -> dict:
    ui = _ui()
    if ui.shared_server(ctx.root):
        raise ui.UiError("installing local git hooks is refused on a shared server", 403)
    from ctx.ci_hooks import HookError, install_pre_push_hook
    p = ctx.payload
    try:
        return install_pre_push_hook(ctx.root, str(p.get("repo") or ""), force=bool(p.get("force")))
    except HookError as exc:
        raise ui.UiError(str(exc)) from exc


POST_ROUTES: dict[str, Callable[[RequestContext], dict]] = {
    "/api/task": _post_task,
    "/api/task/status": _post_task_status,
    "/api/contribution": _post_contribution,
    "/api/contribution/add": _post_contribution_add,
    "/api/contribution/body": _post_contribution_body,
    "/api/contribution/file": _post_contribution_file,
    "/api/repo": _post_repo,
    "/api/repo/detect-checks": _post_repo_detect_checks,
    "/api/title": _post_title,
    "/api/capture": _post_capture,
    "/api/object": _post_object,
    "/api/object/body": _post_object_body,
    "/api/object/delete": _post_object_delete,
    "/api/project/status": _post_project_status,
    "/api/inbox/triage": _post_inbox_triage,
    "/api/inbox/delete": _post_inbox_delete,
    "/api/improve/accept": _post_improve_accept,
    "/api/improve/reject": _post_improve_reject,
    "/api/improve/edit": _post_improve_edit,
    "/api/wiki/action": _post_wiki_action,
    "/api/wiki/sync": _post_wiki_sync,
    "/api/wiki/auto": _post_wiki_auto,
    "/api/wiki/enrich": _post_wiki_enrich,
    "/api/wiki/import": _post_wiki_import,
    "/api/wiki/create": _post_wiki_create,
    "/api/welcome": _post_welcome,
    "/api/demo/seed": _post_demo_seed,
    "/api/demo/clear": _post_demo_clear,
    "/api/workspace/default": _post_workspace_default,
    "/api/workspace/open": _post_workspace_open,
    "/api/onboard": _post_onboard,
    "/api/sync": _post_sync,
    "/api/sync/context": _post_sync_context,
    "/api/sync/tracker": _post_sync_tracker,
    "/api/context/mount": _post_context_mount,
    "/api/context/unmount": _post_context_unmount,
    "/api/model": _post_model,
    "/api/model/test": _post_model_test,
    "/api/model/bench": _post_model_bench,
    "/api/model/list": _post_model_list,
    "/api/model/add": _post_model_add,
    "/api/model/remove": _post_model_remove,
    "/api/model/role": _post_model_role,
    "/api/eval/run": _post_eval_run,
    "/api/eval/status": _post_eval_status,
    "/api/eval/judge": _post_eval_judge,
    "/api/eval/replay": _post_eval_replay,
    "/api/prompt/promote": _post_prompt_promote,
    "/api/factory/run": _post_factory_run,
    "/api/factory/defaults": _post_factory_defaults,
    "/api/factory/new": _post_factory_new,
    "/api/factory/delete": _post_factory_delete,
    "/api/factory/watch": _post_factory_watch,
    "/api/factory/stop": _post_factory_stop,
    "/api/factory/start": _post_factory_start,
    "/api/factory/publish": _post_factory_publish,
    "/api/factory/merge": _post_factory_merge,
    "/api/factory/comment": _post_factory_comment,
    "/api/run/verdict": _post_run_verdict,
    "/api/run/log": _post_run_log,
    "/api/run/file": _post_run_file,
    "/api/task/cancel": _post_task_cancel,
    "/api/spec/approve": _post_spec_approve,
    "/api/spec/reject": _post_spec_reject,
    "/api/spec/split": _post_spec_split,
    "/api/spec/acceptance": _post_spec_acceptance,
    "/api/spec/draft": _post_spec_draft,
    "/api/spec/draft-all": _post_spec_draft_all,
    "/api/build": _post_build,
    "/api/build/steer": _post_build_steer,
    "/api/build/lock/remove": _post_build_lock_remove,
    "/api/repair": _post_repair,
    "/api/review": _post_review,
    "/api/test-quality": _post_test_quality,
    "/api/review/address": _post_review_address,
    "/api/address": _post_review_address,
    "/api/review-note/add": _post_review_note_add,
    "/api/review-note/clear": _post_review_note_clear,
    "/api/metrics/mark": _post_metrics_mark,
    "/api/context/compact": _post_context_compact,
    "/api/context/publish": _post_context_publish,
    "/api/settings": _post_settings,
    "/api/settings/ui": _post_settings_ui,
    "/api/settings/theme": _post_settings_theme,
    "/api/settings/onboarding": _post_settings_onboarding,
    "/api/notify/config": _post_notify_config,
    "/api/notify/test": _post_notify_test,
    "/api/embeddings/config": _post_embeddings_config,
    "/api/embeddings/index": _post_embeddings_index,
    "/api/tracker/comment": _post_tracker_comment,
    "/api/hooks/install": _post_hooks_install,
    "/api/actor": _post_actor,
    "/api/actor/use": _post_actor_use,
    "/api/account": _post_account,
    "/api/account/role": _post_account_role,
    "/api/account/reset": _post_account_reset,
    "/api/account/delete": _post_account_delete,
    "/api/account/disable": _post_account_disable,
    "/api/account/password": _post_account_password,
    "/api/account/sessions/revoke": _post_account_sessions_revoke,
    "/api/account/repos": _post_account_repos,
    "/api/init": _post_init,
    "/api/upgrade": _post_upgrade,
    "/api/doctor/fix": _post_doctor_fix,
    "/api/gc": _post_gc,
    "/api/backup": _post_backup,
    "/api/restore": _post_restore,
    "/api/hook": _post_hook,
    "/api/schedule": _post_schedule,
    "/api/mcp/check": _post_mcp_check,
    "/api/mcp/export": _post_mcp_export,
    "/api/acp/check": _post_acp_check,
    "/api/stack": _post_stack,
    "/api/context/bench": _post_context_bench,
    "/api/chatops": _post_chatops,
    "/api/chatops/config": _post_chatops_config,
    "/api/otel/config": _post_otel_config,
    "/mcp": _post_mcp_http,
    "/api/slop/rules/add": _post_slop_rules_add,
    "/api/slop/rules/remove": _post_slop_rules_remove,
    "/api/slop/check": _post_slop_check,
}


def dispatch_request(
    root: Path,
    method: str,
    path: str,
    query: dict[str, str],
    payload: dict | None,
    *,
    token_ok: bool,
    port: int | None = None,
    session_actor: str = "",
    session_role: str = "admin",
    session_account: str = "",
    allowed_repos: set[str] | None = None,
    tasks: TaskRunner | None = None,
    tls_enabled: bool = False,
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, bytes, str]:
    """Dispatch one cockpit HTTP request through GET_ROUTES or POST_ROUTES."""
    ui = _ui()
    ctx = RequestContext(
        root=root,
        query=query,
        payload=payload or {},
        port=port,
        session_actor=session_actor,
        session_role=session_role,
        session_account=session_account,
        allowed_repos=allowed_repos,
        tasks=tasks or ui._RUNNER,
        tls_enabled=tls_enabled,
        headers=headers,
        raw_body=raw_body,
    )
    try:
        if method == "GET":
            handler = GET_ROUTES.get(path)
            if handler is not None:
                return handler(ctx)
            raise ui.UiError("not found", 404)
        if method != "POST":
            raise ui.UiError("not found", 404)
        if not token_ok:
            raise ui.UiError("missing or invalid token", 403)
        post_handler = POST_ROUTES.get(path)
        if post_handler is None:
            raise ui.UiError("not found", 404)
        result = post_handler(ctx)
        return 200, ui._json(result), JSON_CT
    except ui.UiError as exc:
        return exc.status, ui._json({"error": str(exc)}), JSON_CT
