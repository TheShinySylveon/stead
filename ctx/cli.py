"""Command-line interface: `python -m stead <command>` (argparse, stdlib only).

Handlers are plain functions taking a repo root Path so they are unit-testable
and callable from any scheduler or agent without a shell.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

from ctx import autonomy, db, factory, objects, task_query
from ctx.commands import (
    CONTRIB_CI, CONTRIB_KINDS, CONTRIB_METHODS, CONTRIB_REVIEW, CONTRIB_ROLES,
    CONTRIB_STATES, REPO_KINDS, REPO_STATUSES, SPEC_PROFILES, TASK_STATUSES,
    _info, _maybe_draft, _print_draft, cmd_digest, cmd_prompt_promote,
    cmd_sync_github, cmd_task_add, cmd_task_set, log_run as _log_run,
)


def _cli_prog() -> str:
    return "stead" if Path(sys.argv[0] or "").stem == "stead" else "python -m stead"


# --- init -----------------------------------------------------------------

def cmd_init(root: Path, *, reset: bool = False, update_factories: bool = False) -> int:
    seeded = factory.seed_builtin_factories(root)
    upgraded = factory.upgrade_factories(root, apply=True) if update_factories else None
    counts = db.init_db(root, reset=reset)
    print(f"state.db rebuilt from ctx/schema.sql "
          f"(tasks indexed: {counts['tasks']}, repos: {counts['repos']}, "
          f"contributions: {counts['contributions']}, evals loaded: {counts['evals']}, "
          f"prompt versions seeded: {counts['prompt_versions']})")
    if seeded:
        _info(f"seeded {seeded} built-in factory definition(s) into factories/")
    if upgraded and (upgraded["added"] or upgraded["updated"]):
        _info(
            f"updated bundled factories: {len(upgraded['added'])} added, "
            f"{len(upgraded['updated'])} updated"
        )
    from ctx.onboard import needs_welcome
    if needs_welcome(root):
        prog = _cli_prog()
        print("No projects yet. First run:")
        print(f"  {prog} ui")
        print(f'  {prog} welcome --title "My Project"')
    return 0


def cmd_metrics_mark(root: Path, record: str, correct: bool, rule: str = "") -> int:
    """`stead metrics mark`: record the hand-checked correctness verdict on one
    build record. 'Committed' is mechanical; 'correct' is the rubric check."""
    from ctx.writeback import WritebackError, mark_correct
    try:
        marked = mark_correct(root, record, correct, rule=rule)
    except WritebackError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"recorded {marked['id']}: correct={marked['correct']} "
          "(hand-checked rubric verdict; local only, nothing posted)")
    if marked.get("rule_note"):
        print(f"proposed an anti-slop rule to inbox: {marked['rule_note']}")
    return 0


# --- task -----------------------------------------------------------------

def cmd_task_list(root: Path, project: str | None = None, status: str | None = None,
                  sort: bool = False, json: bool = False) -> int:
    rows = task_query.task_list_rows(root, project, status, sort)
    if json:
        import json as _json
        print(_json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no tasks match")
        return 0
    width = max(len(r["id"]) for r in rows)
    for r in rows:
        print(f"{r['id']:<{width}}  {r['status']:<8}  {r['title']}")
    print(f"({len(rows)} task{'s' if len(rows) != 1 else ''})")
    return 0


# --- repo -------------------------------------------------------------------

def cmd_repo_list(root: Path, kind: str | None = None, json: bool = False) -> int:
    db.require_db(root)
    query = "SELECT id, kind, status, title FROM repos"
    params: list = []
    if kind:
        query += " WHERE kind = ?"
        params.append(kind)
    query += " ORDER BY id"
    conn = db.connect(root)
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()
    if json:
        import json as _json
        print(_json.dumps([
            {"id": r["id"], "kind": r["kind"], "status": r["status"], "title": r["title"]}
            for r in rows], indent=2))
        return 0
    if not rows:
        print("no repos match")
        return 0
    width = max(len(r["id"]) for r in rows)
    for r in rows:
        print(f"{r['id']:<{width}}  {r['kind']:<4}  {r['status']:<8}  {r['title']}")
    print(f"({len(rows)} repo{'s' if len(rows) != 1 else ''})")
    return 0


# --- contribution -------------------------------------------------------------

def cmd_contribution_list(root: Path, repo: str | None = None, kind: str | None = None,
                          role: str | None = None, state: str | None = None,
                          json: bool = False, count: bool = False,
                          ready: bool = False) -> int:
    from ctx import plan_paths

    db.require_db(root)
    query = "SELECT id, repo, kind, number, role, state, ci, title FROM contributions"
    clauses, params = [], []
    if repo:
        found = objects.find(root, "repo", repo)
        clauses.append("repo = ?")
        params.append(found[1]["id"] if found else repo)
    for column, value in (("kind", kind), ("role", role), ("state", state)):
        if value:
            clauses.append(f"{column} = ?")
            params.append(value)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    if count and not ready:
        count_query = "SELECT COUNT(*) AS n FROM contributions"
        if clauses:
            count_query += " WHERE " + " AND ".join(clauses)
        conn = db.connect(root)
        try:
            n = conn.execute(count_query, params).fetchone()[0]
        finally:
            conn.close()
        if json:
            import json as _json
            print(_json.dumps(n))
        else:
            print(n)
        return 0
    query += " ORDER BY repo, kind, number"
    conn = db.connect(root)
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()
    if ready:
        filtered = []
        for r in rows:
            found_c = objects.find(root, "contribution", r["id"])
            if found_c is None or plan_paths.is_ready_spec(root, found_c[1]):
                filtered.append(r)
        rows = filtered
    if count:
        n = len(rows)
        if json:
            import json as _json
            print(_json.dumps(n))
        else:
            print(n)
        return 0
    if not rows:
        if json:
            print("[]")
        else:
            print("no contributions match")
        return 0
    if json:
        import json as _json
        print(_json.dumps([
            {"id": r["id"], "repo": r["repo"], "kind": r["kind"], "number": r["number"],
             "role": r["role"], "state": r["state"], "ci": r["ci"], "title": r["title"]}
            for r in rows], indent=2))
        return 0
    width = max(len(r["id"]) for r in rows)
    for r in rows:
        print(f"{r['id']:<{width}}  {r['kind']}#{r['number']:<5}  {r['role']:<9}  "
              f"{r['state']:<7}  ci:{r['ci']:<8}  {r['title']}")
    print(f"({len(rows)} contribution{'s' if len(rows) != 1 else ''})")
    return 0


# --- sync github ----------------------------------------------------------------


# --- status ---------------------------------------------------------------

def cmd_status(root: Path, project: str) -> int:
    found = objects.find(root, "project", project)
    if found is None:
        raise SystemExit(f"project not found: {project!r} (see context/projects/)")
    _path, meta, _body = found
    project_id = meta["id"]
    print(f"# {meta.get('title', project_id)}  [{meta.get('status', '?')}]")
    print(f"id: {project_id}  updated: {meta.get('updated', '?')}")

    import re
    repo_meta = {}
    for _rp, rmeta, _rb in objects.iter_objects(root, "repo"):
        if str(rmeta.get("project") or "") == project_id:
            repo_meta = rmeta
            break
    repo_id = str(repo_meta.get("id") or "")
    build_line = "build: none"
    if repo_id:
        best_key = None
        best_meta = None
        for dp, dmeta, _db in objects.iter_objects(root, "document"):
            tags = {str(t) for t in dmeta.get("tags") or []}
            if "build-record" not in tags or f"repo:{repo_id}" not in tags:
                continue
            m = re.search(r"(\d{8}T\d{6}Z)", dp.name)
            stamp = m.group(1) if m else ""
            key = (str(dmeta.get("created") or ""), stamp)
            if best_key is None or key > best_key:
                best_key = key
                best_meta = dmeta
        if best_meta is not None:
            build_line = (f"build: {best_meta.get('outcome', '?')} "
                          f"({best_meta.get('reason', '')}) {best_meta.get('created', '?')}")
    print(build_line)

    # Counts come from the markdown source of truth, not the index.
    counts = {s: 0 for s in TASK_STATUSES}
    tasks = objects.linked(root, "task", project_id)
    for _p, tmeta, _b in tasks:
        counts[tmeta.get("status", "to-do")] = counts.get(tmeta.get("status", "to-do"), 0) + 1
    print("\nTasks: " + ", ".join(f"{s}={n}" for s, n in counts.items())
          + f"  (total {len(tasks)})")
    for _p, tmeta, _b in tasks:
        print(f"  - {tmeta['id']}  [{tmeta.get('status', '?')}]  {tmeta.get('title', '')}")

    print("\nRecent factory runs:")
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            rows = conn.execute(
                "SELECT id, factory, prompt_version, mode, verdict, created, bundle_path "
                "FROM runs WHERE project = ? ORDER BY id DESC LIMIT 5", (project_id,)
            ).fetchall()
        finally:
            conn.close()
        for r in rows:
            print(f"  run {r['id']}: {r['factory']} {r['prompt_version']} "
                  f"[{r['mode']}] verdict={r['verdict']} at {r['created']}")
            if r["bundle_path"]:
                print(f"    bundle: {r['bundle_path']}")
        if not rows:
            print("  (none)")
    else:
        print("  (state.db missing — run `python -m stead init`)")
    return 0


# --- run log ----------------------------------------------------------------

def cmd_run_log(root: Path, factory_name: str, task_ref: str, prompt_version: str,
                output: str | None = None, verdict: str = "pending",
                project: str | None = None, mode: str = "shadow") -> int:
    try:
        rec = _log_run(
            root, factory_name, task_ref, prompt_version,
            output=output, verdict=verdict, project=project, mode=mode,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"logged run {rec['id']}: {rec['factory']} task={rec['task']} "
          f"prompt={rec['prompt_version']} verdict={rec['verdict']}")
    return 0


# --- prompt -----------------------------------------------------------------

def cmd_prompt_list(root: Path, factory_name: str) -> int:
    db.require_db(root)
    conn = db.connect(root)
    try:
        rows = conn.execute(
            "SELECT version, status, path, created FROM prompt_versions "
            "WHERE factory = ? ORDER BY version", (factory_name,)).fetchall()
    finally:
        conn.close()
    if not rows:
        print(f"no prompt versions for {factory_name}")
        return 0
    for r in rows:
        print(f"{r['version']:<6} {r['status']:<11} {r['path']}")
    return 0


# --- factory run --------------------------------------------------------------

def cmd_feature_build(root: Path, contribution: str, live: bool = False,
                      *, generate: bool = False, reach: str | None = None) -> int:
    mode = "live" if live else "shadow"
    info = _maybe_draft(
        root, factory.assemble_feature_build(root, contribution, mode=mode, reach=reach),
        generate)
    c = info["counts"]
    print(f"run {info['run_id']} recorded [{mode}] — {info['factory']} "
          f"prompt {info['prompt_version']} for {info['contribution']}")
    print(f"method: {info['method']}"
          + (" (Spec-Driven Development via the external, optional specify-cli "
             "toolchain — planning-before-code is unconditional)"
             if info["method"] == "spec-kit" else " (same SDD phases, hand-rolled markdown — no specify CLI)"))
    print(f"bundle: {c['acceptance_criteria']} acceptance criteria, "
          f"{c['related_documents']} related documents, "
          f"{c['related_contributions']} related cached contributions (duplicate sweep)")
    if info["flags"]:
        print(f"spec flags: {', '.join(info['flags'])} — NEEDS DECOMPOSITION; "
              "resolve before any agent builds this spec")
    else:
        print("spec flags: none — spec looks buildable")
    print(f"run dir: {info['run_dir']}/ (bundle.md, prompt.md, run.json)")
    raw_reach = info.get("reach", "shadow")
    raw_ceil = info.get("ceiling", "shadow")
    reach_lbl = autonomy.universal_label(raw_reach)
    ceil_lbl = autonomy.universal_label(raw_ceil)
    reach_sfx = f" ({raw_reach})" if raw_reach not in reach_lbl else ""
    ceil_sfx = f" ({raw_ceil})" if raw_ceil not in ceil_lbl else ""
    print(f"autonomy: {reach_lbl}{reach_sfx} (ceiling {ceil_lbl}{ceil_sfx})")
    if info.get("remote") == "not-implemented":
        print("nothing was pushed. To open a pull request from an isolated branch:")
        print(f"  python -m stead factory publish --contribution {info.get('contribution')}")
    _print_draft(info, generate, coding=True)
    return 0


def cmd_factory_run(root: Path, factory_name: str, project: str | None,
                    live: bool = False, contribution: str | None = None,
                    *, generate: bool = False, reach: str | None = None,
                    repo: str | None = None) -> int:
    from ctx import scaffold

    mode = "live" if live else "shadow"
    if reach and factory_name != factory.FEATURE_BUILDER_FACTORY:
        raise SystemExit("--reach is only valid for --factory feature-builder")
    if contribution is not None and factory_name != factory.FEATURE_BUILDER_FACTORY:
        raise SystemExit("--contribution is only valid for --factory feature-builder")
    fmeta = scaffold.factory_meta(root, factory_name)
    declared_input = str(fmeta.get("input") or "").strip()
    if repo is not None and declared_input != "repo":
        raise SystemExit(f"--repo is only valid for repo-scoped factories (got input={declared_input or 'project'!r})")
    if factory_name == factory.MAINTENANCE_FACTORY:
        info = _maybe_draft(root, factory.assemble_maintenance(root, mode=mode), generate)
        print(f"run {info['run_id']} recorded [{mode}] — {info['factory']} "
              f"prompt {info['prompt_version']}")
        c = info["counts"]
        print(f"bundle: {c['inbox']} inbox, {c['broken']} broken relations, "
              f"{c['stale']} stale, {c['duplicates']} duplicate titles, "
              f"{len(info.get('drift') or [])} drift")
        print(f"run dir: {info['run_dir']}/ (bundle.md, prompt.md, run.json)")
        print("no files were edited. Nothing was posted, pushed, or merged.")
        _print_draft(info, generate)
        return 0
    if factory_name == factory.FEATURE_BUILDER_FACTORY:
        if contribution is None:
            raise SystemExit("--contribution is required for factory 'feature-builder' "
                             "(a spec contribution: kind issue, role author, "
                             "with a ## Acceptance criteria checklist)")
        return cmd_feature_build(root, contribution, live=live, generate=generate, reach=reach)
    if factory_name == factory.DIGEST_FACTORY:
        return cmd_digest(root, live=live, generate=generate)
    if declared_input == "repo":
        if not repo:
            raise SystemExit(f"--repo is required for factory {factory_name!r}")
        info = _maybe_draft(root, factory.assemble_repo(root, factory_name, repo, mode=mode), generate)
        print(f"run {info['run_id']} recorded [{mode}] — {info['factory']} "
              f"prompt {info['prompt_version']} for {info['repo']}")
        c = info["counts"]
        if "quick_win" in c:
            print(
                f"bundle: {c.get('open_prs', 0)} open PR(s) "
                f"(quick_win={c['quick_win']}, contested={c['contested']}, "
                f"slop_or_gate_risk={c['slop_or_gate_risk']}, "
                f"needs_arch_review={c['needs_arch_review']})"
            )
        else:
            print(f"bundle: {c.get('contributions', 0)} contributions")
        print(f"run dir: {info['run_dir']}/ (bundle.md, prompt.md, run.json)")
        _print_draft(info, generate)
        return 0
    if declared_input == "none":
        info = _maybe_draft(root, factory.assemble_digest(root, factory=factory_name, mode=mode), generate)
        print(f"run {info['run_id']} recorded [{mode}] — {info['factory']} "
              f"prompt {info['prompt_version']}")
        print(f"run dir: {info['run_dir']}/ (bundle.md, prompt.md, run.json)")
        _print_draft(info, generate)
        return 0
    if project is None:
        if factory_name != "weekly-project-status" and not fmeta:
            return cmd_digest(root, live=live, generate=generate)
        raise SystemExit(f"--project is required for factory {factory_name!r}")
    info = _maybe_draft(root, factory.assemble(root, factory_name, project, mode=mode), generate)
    print(f"run {info['run_id']} recorded [{mode}] — {info['factory']} "
          f"prompt {info['prompt_version']} for {info['project']}")
    c = info["counts"]
    print(f"bundle: {c['tasks']} tasks, {c['documents']} documents, {c['meetings']} meetings")
    print(f"run dir: {info['run_dir']}/ (bundle.md, prompt.md, run.json)")
    _print_draft(info, generate)
    return 0


# --- parser -------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="stead", description="Stead — local context you own. Command: stead. Stdlib only.")
    p.add_argument("--root", default=None,
                   help="workspace root (defaults to STEAD_ROOT, nearest workspace, saved default, or cwd)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("version", help="print the Stead version")
    init_p = sub.add_parser("init", help="rebuild markdown index in state.db (preserves runs unless --reset)")
    init_p.add_argument("--reset", action="store_true",
                        help="drop and recreate all tables including runs and prompt promotions")
    init_p.add_argument("--update-factories", action="store_true", dest="update_factories",
                        help="also pull newly shipped factory prompts and evals into factories/")
    init_p.add_argument("--demo", action="store_true",
                        help="also seed the self-contained demo workspace for first-run evaluation")
    demo_p = sub.add_parser("demo", help="seed, inspect, or clear the self-contained offline demo workspace")
    demo_p.add_argument("action", nargs="?", choices=("seed", "clear", "status"), default=None,
                        help="demo action: seed (default), status, or clear")
    demo_p.add_argument("--clear", action="store_true",
                        help="remove only the files seeded by demo mode")
    demo_p.add_argument("--json", action="store_true", help="emit JSON")
    probe_p = sub.add_parser("probe", help="detect local tools (git/gh/docker) and loopback model servers")
    probe_p.add_argument("--no-models", action="store_true", dest="no_models",
                         help="skip loopback Ollama/LM Studio probes")
    probe_p.add_argument("--json", action="store_true", help="emit JSON")
    ws_p = sub.add_parser("workspace", help="show or set the default workspace root (avoiding --root)").add_subparsers(dest="sub", required=True)
    ws_show = ws_p.add_parser("show", help="print the active resolved workspace root and saved default")
    ws_show.add_argument("--json", action="store_true", help="emit JSON")
    ws_use = ws_p.add_parser("use", help="save a directory as the default workspace root")
    ws_use.add_argument("path", nargs="?", default="",
                        help="workspace directory (default: current resolved root)")
    ws_use.add_argument("--create", action="store_true",
                        help="create the workspace directory if it does not exist yet")
    ws_p.add_parser("clear", help="clear the saved default workspace root")
    ws_list = ws_p.add_parser("list", help="list recently used Stead workspaces")
    ws_list.add_argument("--json", action="store_true", help="emit JSON")
    cap_p = sub.add_parser("capture", help="quickly drop a note into inbox/ from anywhere")
    cap_p.add_argument("text", help="note text to capture")
    cap_p.add_argument("--title", default="", help="optional short title")
    cap_p.add_argument("--kind", default="note", choices=("note", "decision", "glossary", "rule"),
                       help="inbox kind (note, decision, glossary, rule)")
    hk_p = sub.add_parser("hooks", help="generate GitHub Actions workflow or install local pre-push git hook").add_subparsers(dest="sub", required=True)
    hk_p.add_parser("github-action", help="print .github/workflows/stead-check.yml workflow")
    hk_p.add_parser("pre-push", help="print local pre-push git hook script")
    hk_inst = hk_p.add_parser("install", help="install Stead pre-push hook into a registered repo")
    hk_inst.add_argument("--repo", required=True, help="repo id with code_path configured")
    hk_inst.add_argument("--force", action="store_true", help="overwrite an existing non-Stead pre-push hook")
    not_p = sub.add_parser("notify", help="configure or test OS desktop and Slack/Discord/webhook notifications").add_subparsers(dest="sub", required=True)
    not_show = not_p.add_parser("show", help="show current notification settings (webhook URL redacted)")
    not_show.add_argument("--json", action="store_true", help="emit JSON")
    not_set = not_p.add_parser("set", help="update notification settings in stead.json")
    not_set.add_argument("--desktop", choices=("on", "off"), help="enable or disable native OS desktop notifications")
    not_set.add_argument("--bell", choices=("on", "off"), help="enable or disable terminal bell")
    not_set.add_argument("--webhook-url", dest="webhook_url", help="HTTPS Slack, Discord, or generic webhook URL")
    not_set.add_argument("--clear-webhook", action="store_true", dest="clear_webhook", help="remove saved webhook URL")
    not_set.add_argument("--webhook-kind", dest="webhook_kind", choices=("generic", "slack", "discord"))
    not_set.add_argument("--events", help="comma-separated events (spec_drafted,build_completed,build_failed,ci_repair_needed,spend_cap_warning)")
    not_test = not_p.add_parser("test", help="send a test notification across enabled channels")
    not_test.add_argument("--json", action="store_true", help="emit JSON")
    comp_p = sub.add_parser("completion", help="print shell completion script for stead")
    comp_p.add_argument("shell", choices=("bash", "zsh", "fish", "powershell"))
    emb_p = sub.add_parser("embeddings", help="configure or index optional zero-dep hybrid semantic search").add_subparsers(dest="sub", required=True)
    emb_show = emb_p.add_parser("show", help="show embeddings configuration and indexed count")
    emb_show.add_argument("--json", action="store_true", help="emit JSON")
    emb_set = emb_p.add_parser("set", help="configure optional embeddings provider")
    emb_set.add_argument("--enable", action="store_true", help="enable hybrid semantic search")
    emb_set.add_argument("--disable", action="store_true", help="disable hybrid semantic search")
    emb_set.add_argument("--provider", choices=("ollama", "openai", "custom"))
    emb_set.add_argument("--model", help="embedding model id (e.g. nomic-embed-text)")
    emb_set.add_argument("--base-url", dest="base_url", help="provider base URL")
    emb_set.add_argument("--key-env", dest="key_env", help="env var holding API key (non-ollama)")
    emb_idx = emb_p.add_parser("index", help="build or refresh cached object embeddings in state.db")
    emb_idx.add_argument("--force", action="store_true", help="re-embed all objects even if unchanged")
    emb_idx.add_argument("--json", action="store_true", help="emit JSON")
    trk_p = sub.add_parser("tracker", help="opt-in Linear/Jira tracker actions").add_subparsers(dest="sub", required=True)
    trk_c = trk_p.add_parser("comment", help="post an opt-in comment back to a Linear or Jira issue")
    trk_c.add_argument("--repo", required=True, help="repo id with allow_tracker_comment: true")
    trk_c.add_argument("--issue", required=True, help="external issue key (e.g. ENG-42)")
    trk_c.add_argument("--body", required=True, help="comment text to post")
    trk_c.add_argument("--dry-run", action="store_true", dest="dry_run", help="preview without posting")
    trk_c.add_argument("--json", action="store_true", help="emit JSON")
    upg_p = sub.add_parser("upgrade", help="safely pull newly shipped factory prompts & evals into this workspace")
    upg_p.add_argument("--dry-run", action="store_true", dest="dry_run",
                       help="preview added/updated factory files without writing")
    upg_p.add_argument("--json", action="store_true", help="emit JSON")
    doc = sub.add_parser("doctor", help="lint frontmatter, ids, dates, and relations")
    doc.add_argument("--fix", action="store_true",
                     help="safely repair mechanical frontmatter/index drift")
    doc.add_argument("--dry-run", action="store_true",
                     help="preview --fix repairs without writing to disk")
    doc.add_argument("--drift", action="store_true",
                     help="check for context drift (dead paths/symbols, broken supersession chains)")
    doc.add_argument("--repo", default="",
                     help="with --drift, limit drift checks to one repo id")
    doc.add_argument("--format", choices=("text", "json", "sarif"), default="text",
                     help="output format: text (default), json, or sarif (SARIF 2.1.0)")
    doc.add_argument("--json", action="store_true", help="machine-readable report")
    met = sub.add_parser("metrics", help="dogfood numbers from the build records")
    met.add_argument("--repo", help="only this repo id")
    met.add_argument("--since", help="only records created on or after YYYY-MM-DD")
    met.add_argument("--json", action="store_true", help="machine-readable report")
    met_sub = met.add_subparsers(dest="metrics_sub")
    metmark = met_sub.add_parser("mark",
                                 help="hand-check a build record correct/incorrect")
    metmark.add_argument("record", help="build record id")
    metmark.add_argument("--correct", required=True, choices=("true", "false"),
                         help="the correctness-rubric verdict (criteria actually met)")
    metmark.add_argument("--rule", default="",
                         help="optional: the deterministic check that would have caught "
                              "the failure (proposed to inbox as an anti-slop rule)")

    task = sub.add_parser("task", help="manage the task queue").add_subparsers(dest="sub", required=True)
    ta = task.add_parser("add", help="add a task (writes markdown + index)")
    ta.add_argument("--title", required=True)
    ta.add_argument("--project", required=True)
    ta.add_argument("--status", default="to-do", choices=TASK_STATUSES)
    tl = task.add_parser("list", help="list tasks")
    tl.add_argument("--project")
    tl.add_argument("--status", choices=TASK_STATUSES)
    tl.add_argument("--sort", action="store_true", help="sort tasks by title, then status")
    tl.add_argument("--json", action="store_true", help="print tasks as a JSON array")
    ts = task.add_parser("set", help="set a task's status (file + index)")
    ts.add_argument("id")
    ts.add_argument("--status", required=True, choices=TASK_STATUSES)

    proj_p = sub.add_parser("project", help="manage projects").add_subparsers(dest="sub", required=True)
    pa = proj_p.add_parser("add", help="create a project")
    pa.add_argument("--title", required=True)
    pa.add_argument("--status", default="active", choices=("active", "paused", "done"))
    pa.add_argument("--body", default="")
    ps = proj_p.add_parser("set", help="update project status")
    ps.add_argument("id")
    ps.add_argument("--status", required=True, choices=("active", "paused", "done"))
    pl_p = proj_p.add_parser("list", help="list projects")
    pl_p.add_argument("--status", choices=("active", "paused", "done"))
    pl_p.add_argument("--json", action="store_true", help="emit JSON")

    doc_p = sub.add_parser("document", help="manage documents").add_subparsers(dest="sub", required=True)
    da = doc_p.add_parser("add", help="create a document")
    da.add_argument("--title", required=True)
    da.add_argument("--project", default="")
    da.add_argument("--repo", default="")
    da.add_argument("--visibility", default="", choices=("", "private", "public"))
    da.add_argument("--tags", default="", help="comma-separated tags")
    da.add_argument("--body", default="")
    dl = doc_p.add_parser("list", help="list documents")
    dl.add_argument("--project", default="")
    dl.add_argument("--repo", default="")
    dl.add_argument("--json", action="store_true", help="emit JSON")

    mtg_p = sub.add_parser("meeting", help="manage meetings").add_subparsers(dest="sub", required=True)
    ma_p = mtg_p.add_parser("add", help="create a meeting note")
    ma_p.add_argument("--title", required=True)
    ma_p.add_argument("--project", default="")
    ma_p.add_argument("--date", default="", help="meeting date (YYYY-MM-DD)")
    ma_p.add_argument("--body", default="")
    ml_p = mtg_p.add_parser("list", help="list meetings")
    ml_p.add_argument("--project", default="")
    ml_p.add_argument("--json", action="store_true", help="emit JSON")

    sh_p = sub.add_parser("show", help="inspect any context object's metadata and body")
    sh_p.add_argument("type", choices=("project", "task", "document", "meeting", "repo", "actor", "contribution"))
    sh_p.add_argument("id")
    sh_p.add_argument("--json", action="store_true", help="emit JSON")

    rn_p = sub.add_parser("rename", help="rename a project, task, document, or meeting")
    rn_p.add_argument("type", choices=("project", "task", "document", "meeting"))
    rn_p.add_argument("id")
    rn_p.add_argument("--title", required=True)

    wk_p = sub.add_parser("wiki", help="inspect or organize a repo wiki space").add_subparsers(dest="sub", required=True)
    wks = wk_p.add_parser("show", help="show a repo wiki home or page")
    wks.add_argument("--repo", required=True)
    wks.add_argument("--page", default="", help="optional page slug (e.g. overview, specs, decisions/id)")
    wks.add_argument("--json", action="store_true", help="emit JSON")
    wkp = wk_p.add_parser("pin", help="pin or unpin a wiki page")
    wkp.add_argument("--repo", required=True)
    wkp.add_argument("--page", required=True)
    wkp.add_argument("--unpin", action="store_true")
    wkm = wk_p.add_parser("move", help="reorder a wiki page among its siblings")
    wkm.add_argument("--repo", required=True)
    wkm.add_argument("--page", required=True)
    wkm.add_argument("--direction", required=True, choices=("up", "down"))
    wkr = wk_p.add_parser("request", help="file a wiki change request document")
    wkr.add_argument("--repo", required=True)
    wkr.add_argument("--text", required=True)
    wkr.add_argument("--title", default="")
    wkr.add_argument("--page", default="")
    wksync = wk_p.add_parser("sync", help="generate or refresh materialized Obsidian-compatible Markdown wiki pages")
    wksync.add_argument("--project", default="", help="sync only this project's wiki space")
    wksync.add_argument("--repo", default="", help="sync only this repo's wiki space")
    wksync.add_argument("--no-architecture", action="store_true", dest="no_architecture",
                        help="skip AST/Repo Map Architecture.md generation")
    wksync.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="preview created/updated/pruned wiki files without writing")
    wksync.add_argument("--json", action="store_true", help="emit JSON")
    wkauto = wk_p.add_parser("auto", help="inspect or configure automatic wiki sync and Obsidian vault mirroring")
    wkauto_en = wkauto.add_mutually_exclusive_group()
    wkauto_en.add_argument("--enable", action="store_true", help="enable automatic wiki updates on normal writes")
    wkauto_en.add_argument("--disable", action="store_true", help="disable automatic wiki updates on normal writes")
    wkauto_v = wkauto.add_mutually_exclusive_group()
    wkauto_v.add_argument("--obsidian-vault", dest="obsidian_vault", default=None,
                          help="optional local Obsidian vault folder to mirror context/wiki/ into")
    wkauto_v.add_argument("--clear-obsidian-vault", dest="clear_obsidian_vault", action="store_true",
                          help="stop mirroring to an external Obsidian vault")
    wkauto.add_argument("--vault-name", dest="vault_name", default=None,
                        help="optional Obsidian vault display name for obsidian:// links")
    wkauto_arch = wkauto.add_mutually_exclusive_group()
    wkauto_arch.add_argument("--architecture-map", dest="architecture_map", action="store_true", default=None,
                             help="generate Architecture.md from linked repo checkouts (default)")
    wkauto_arch.add_argument("--no-architecture-map", dest="architecture_map", action="store_false",
                             help="disable Architecture.md repo map generation")
    wkauto.add_argument("--json", action="store_true", help="emit JSON")
    wkenr = wk_p.add_parser("enrich", help="opt-in model-assisted Narrative.md synthesis for a project or repo wiki")
    wkenr.add_argument("--project", default="", help="project id or slug")
    wkenr.add_argument("--repo", default="", help="repo id or slug")
    wkenr.add_argument("--json", action="store_true", help="emit JSON")
    wkimp = wk_p.add_parser("import", help="import an existing Markdown wiki or repo docs folder into a Stead wiki space")
    wkimp.add_argument("--project", default="", help="target project id or slug")
    wkimp.add_argument("--repo", default="", help="target repo id or slug")
    wkimp.add_argument("--source", default="", help="local wiki folder or .md file (blank = auto-detect docs/ or wiki/ in linked repo)")
    wkimp.add_argument("--overwrite", action="store_true", help="overwrite locally edited Stead copies when source changed")
    wkimp.add_argument("--max-files", dest="max_files", type=int, default=100, help="maximum Markdown files to import (default 100)")
    wkimp.add_argument("--dry-run", action="store_true", dest="dry_run", help="preview files without writing")
    wkimp.add_argument("--json", action="store_true", help="emit JSON")
    wkcr = wk_p.add_parser("create", help="create a new project wiki space (and optionally import an existing wiki folder)")
    wkcr.add_argument("--title", default="", help="new project title to create with a wiki space")
    wkcr.add_argument("--project", default="", help="existing project id or slug")
    wkcr.add_argument("--repo", default="", help="existing repo id or slug")
    wkcr.add_argument("--source", default="", help="optional existing wiki folder or .md file to import")
    wkcr.add_argument("--overwrite", action="store_true", help="overwrite locally edited Stead copies when source changed")
    wkcr.add_argument("--max-files", dest="max_files", type=int, default=100, help="maximum Markdown files to import (default 100)")
    wkcr.add_argument("--dry-run", action="store_true", dest="dry_run", help="preview without writing")
    wkcr.add_argument("--json", action="store_true", help="emit JSON")

    repo = sub.add_parser("repo", help="manage repos (own projects + OSS)").add_subparsers(dest="sub", required=True)
    ra = repo.add_parser("add", help="add a repo (writes markdown + index)")
    ra.add_argument("--title", required=True)
    ra.add_argument("--url", help="https://github.com/<owner>/<name>")
    ra.add_argument("--kind", default="oss", choices=REPO_KINDS)
    ra.add_argument("--status", default="active", choices=REPO_STATUSES)
    ra.add_argument("--default-branch")
    ra.add_argument("--contributing", help="CONTRIBUTING url or path")
    ra.add_argument("--notes")
    rlist = repo.add_parser("list", help="list repos")
    rlist.add_argument("--kind", choices=REPO_KINDS)
    rlist.add_argument("--json", action="store_true", help="machine-readable list")
    rs = repo.add_parser("set", help="set this repo's factory trigger and ceiling")
    rs.add_argument("id")
    rs.add_argument("--trigger", choices=("on-demand", "watch"))
    rs.add_argument("--reach", choices=("observe", "spec", "build", "deliver", "ghost", "shadow", "draft-pr", "pr", "merge"))
    rs.add_argument("--path", help="local checkout for this repo. Not this Stead directory.")
    rs.add_argument("--detect-checks", action="store_true",
                    help="auto-detect a test command from the repo's local checkout and save it to checks:")
    rs.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="set any repo field, e.g. checks_isolation=docker, "
                         "worktree_setup='uv sync --frozen', or "
                         "checks_cache_volumes=stead-uv:/root/.cache/uv. "
                         "true/false become booleans; commas become lists")

    contrib = sub.add_parser("contribution", help="manage issues/PRs you're involved with").add_subparsers(dest="sub", required=True)
    ca = contrib.add_parser("add", help="add a contribution (writes markdown + index)")
    ca.add_argument("--title", required=True)
    ca.add_argument("--repo", required=True, help="repo id or slug")
    ca.add_argument("--kind", required=True, choices=CONTRIB_KINDS)
    ca.add_argument("--number", required=True, type=int)
    ca.add_argument("--url")
    ca.add_argument("--role", default="author", choices=CONTRIB_ROLES)
    ca.add_argument("--state", default="open", choices=CONTRIB_STATES)
    ca.add_argument("--ci", default="none", choices=CONTRIB_CI)
    ca.add_argument("--review", default="none", choices=CONTRIB_REVIEW)
    ca.add_argument("--method", default="spec-kit", choices=CONTRIB_METHODS,
                    help="feature-builder tooling (default: spec-kit; planning "
                         "before code is unconditional in both)")
    ca.add_argument("--profile", default="standard", choices=SPEC_PROFILES,
                    help="spec profile: standard (default) or micro (<=3 files / <=80 diff lines)")
    cl = contrib.add_parser("list", help="list contributions")
    cl.add_argument("--repo")
    cl.add_argument("--kind", choices=CONTRIB_KINDS)
    cl.add_argument("--role", choices=CONTRIB_ROLES)
    cl.add_argument("--state", choices=CONTRIB_STATES)
    cl.add_argument("--json", action="store_true", help="machine-readable list")
    cl.add_argument("--count", action="store_true",
                    help="print only the number of matching contributions")
    cl.add_argument("--ready", action="store_true",
                    help="only show contributions whose depends_on dependencies are all merged")
    cs = contrib.add_parser("set", help="update contribution fields (file + index)")
    cs.add_argument("id")
    cs.add_argument("--state", choices=CONTRIB_STATES)
    cs.add_argument("--ci", choices=CONTRIB_CI)
    cs.add_argument("--review", choices=CONTRIB_REVIEW)
    cs.add_argument("--role", choices=CONTRIB_ROLES)
    cs.add_argument("--method", choices=CONTRIB_METHODS)
    cs.add_argument("--profile", choices=SPEC_PROFILES)
    cs.add_argument("--acceptance", help="per-spec acceptance check command (blank clears)")
    cs.add_argument("--depends-on", dest="depends_on", default=None,
                    help="comma-separated dependency contribution IDs (empty or 'none' clears)")
    cf = contrib.add_parser("file", help="file a local-only issue upstream on GitHub (opt-in per repo)")
    cf.add_argument("--contribution", required=True)
    cf.add_argument("--label", action="append", default=[], help="optional GitHub label(s)")

    actor = sub.add_parser("actor", help="humans and agents who write here").add_subparsers(dest="sub", required=True)
    aa = actor.add_parser("add", help="add an actor file")
    aa.add_argument("--title", required=True)
    aa.add_argument("--kind", default="human", choices=("human", "agent"))
    actor.add_parser("list", help="list actors")
    au = actor.add_parser("use", help="remember who is writing. Stamped on later writes.")
    au.add_argument("id")

    ctx = sub.add_parser("context", help="read-only context tools").add_subparsers(dest="sub", required=True)
    cs = ctx.add_parser("search", help="search markdown context objects (read-only)")
    cs.add_argument("query", help="text to find in titles or bodies")
    cs.add_argument("--repo", help="only this repo id and objects that reference it")
    cs.add_argument("--repos", default="", help="comma-separated repo ids/slugs for federated multi-repo search")
    cs.add_argument("--global", dest="global_mounts", action="store_true",
                    help="include mounted external .stead/ directories in search")
    cs.add_argument("--json", action="store_true", help="machine-readable list")
    cpub = ctx.add_parser("publish", help="export a repo's opted-in public context to .stead/")
    cpub.add_argument("--repo", required=True, help="repo id or slug")
    cpub.add_argument("--dir", dest="target_dir", default=None,
                      help="optional output directory (defaults to <code_path>/.stead)")
    cpub.add_argument("--dry-run", action="store_true",
                      help="validate DLP and preview files without writing")
    ctim = ctx.add_parser("timeline", help="chronological timeline across all context and runs")
    ctim.add_argument("--since", default="", help="earliest YYYY-MM-DD date")
    ctim.add_argument("--repo", default="", help="filter to a repo id")
    ctim.add_argument("--repos", default="", help="comma-separated repo ids/slugs for federated multi-repo timeline")
    ctim.add_argument("--kind", default="", help="filter by type (project, task, document, meeting, repo, contribution, run, event)")
    ctim.add_argument("--limit", type=int, default=50, help="max entries (default 50)")
    ctim.add_argument("--global", dest="global_mounts", action="store_true",
                      help="include mounted external .stead/ directories in timeline")
    ctim.add_argument("--json", action="store_true", help="machine-readable list")
    cgr = ctx.add_parser("graph", help="traverse incoming and outgoing cross-repo relations from one object")
    cgr.add_argument("id", help="starting object id or slug")
    cgr.add_argument("--depth", type=int, default=2, help="hop depth 1..5 (default 2)")
    cgr.add_argument("--json", action="store_true", help="emit JSON")
    cbun = ctx.add_parser("bundle", help="assemble a budgeted, provenance-tagged context bundle")
    cbun.add_argument("--contribution", required=True, help="contribution id")
    cbun.add_argument("--budget", type=int, default=12000, help="max bundle characters (default 12000)")
    cbun.add_argument("--include-private", action="store_true", help="allow private documents on OSS repos")
    cbun.add_argument("--json", action="store_true", help="emit JSON")
    ccom = ctx.add_parser("compact", help="compact history/events.jsonl for one quarter into history/YYYY-QN.md")
    ccom.add_argument("--quarter", required=True, help="quarter label, e.g. 2026-Q4")
    ccom.add_argument("--apply", action="store_true", help="write history/YYYY-QN.md (default dry-run preview)")
    ccom.add_argument("--include-private", action="store_true", help="include private events")
    ccom.add_argument("--generate", action="store_true", help="draft an executive summary with the configured model")
    ccom.add_argument("--json", action="store_true", help="emit JSON")
    chyd = ctx.add_parser("hydrate", help="offline import of .stead/ specs, docs, and decisions into context/")
    chyd.add_argument("--repo", default="", help="optional repo id or slug (defaults to all repos)")
    chyd.add_argument("--json", action="store_true", help="emit JSON")
    cmnt = ctx.add_parser("mount", help="mount an external peer .stead/ directory in context/mounts.json")
    cmnt.add_argument("--repo", required=True, help="peer repo id (e.g. repo-peer-app)")
    cmnt.add_argument("--path", required=True, help="checkout root or .stead/ directory path")
    cmnt.add_argument("--json", action="store_true", help="emit JSON")
    cumnt = ctx.add_parser("unmount", help="remove an external peer .stead/ mount from context/mounts.json")
    cumnt.add_argument("--repo", required=True, help="peer repo id")
    cumnt.add_argument("--json", action="store_true", help="emit JSON")
    cmnts = ctx.add_parser("mounts", help="list mounted and auto-discovered .stead/ directories")
    cmnts.add_argument("--json", action="store_true", help="emit JSON")
    cbench = ctx.add_parser("bench", help="run golden-task context retrieval benchmark against context/retrieval-evals.json")
    cbench.add_argument("--path", default="", help="optional path to golden retrieval evals JSON file")
    cbench.add_argument("--json", action="store_true", help="emit JSON")

    account = sub.add_parser("account", help="shared-server sign-in. Not a login on this computer.").add_subparsers(dest="sub", required=True)
    ac = account.add_parser("add", help="add a person. Prints a password once.")
    ac.add_argument("--name", required=True)
    ac.add_argument("--actor", required=True)
    ac.add_argument("--role", default="admin", choices=("viewer", "editor", "admin"),
                    help="shared-server role (viewer=read-only, editor=context edits, admin=full)")
    ac.add_argument("--password", help="optional. If omitted, one is generated and printed once.")
    account.add_parser("list", help="list names, actors, and roles. Never prints a password.")
    ar = account.add_parser("reset", help="replace a password. Prints the new one once.")
    ar.add_argument("--name", required=True)
    arole = account.add_parser("role", help="change an account's shared-server role")
    arole.add_argument("--name", required=True)
    arole.add_argument("--role", required=True, choices=("viewer", "editor", "admin"))
    adel = account.add_parser("delete", help="remove a shared-server account and revoke its sessions")
    adel.add_argument("--name", required=True)
    adis = account.add_parser("disable", help="disable (or re-enable) a shared-server account")
    adis.add_argument("--name", required=True)
    adis.add_argument("--enable", action="store_true", help="re-enable a previously disabled account")
    apw = account.add_parser("password", help="change an account password (verifies current password)")
    apw.add_argument("--name", required=True)
    apw.add_argument("--current", default="", help="current password (prompts if omitted)")
    apw.add_argument("--new", dest="new_password", default="", help="new password (prompts if omitted)")
    asess = account.add_parser("sessions", help="list or revoke active persisted shared-server sessions")
    asess.add_argument("--name", default="", help="filter or revoke sessions for one account")
    asess.add_argument("--revoke", default="", help="revoke one session by id prefix")
    asess.add_argument("--revoke-all", action="store_true", dest="revoke_all",
                       help="revoke every active session on this server")
    asess.add_argument("--json", action="store_true", help="emit JSON")
    arepos = account.add_parser("repos", help="set or clear per-repo ACL scoping for a shared-server account")
    arepos.add_argument("--name", required=True)
    arepos.add_argument("--repos", default="", help="comma-separated repo ids (omit or use --all for all repos)")
    arepos.add_argument("--all", action="store_true", dest="all_repos", help="clear repo restriction (grant all repos)")

    audit_p = sub.add_parser("audit", help="inspect the shared-server mutation audit log").add_subparsers(dest="sub", required=True)
    aud_l = audit_p.add_parser("list", help="list recent shared-server POST mutations from private/audit.jsonl")
    aud_l.add_argument("--limit", type=int, default=50, help="max entries (default 50)")
    aud_l.add_argument("--account", default="", help="filter to one account name")
    aud_l.add_argument("--path", default="", help="filter by path prefix (e.g. /api/account)")
    aud_l.add_argument("--json", action="store_true", help="emit JSON")

    inbox = sub.add_parser("inbox", help="unsorted capture").add_subparsers(dest="sub", required=True)
    imported = inbox.add_parser("import", help="copy a local .eml, .ics, .md, or .txt file into inbox/")
    imported.add_argument("path")
    listed = inbox.add_parser("list", help="list inbox notes. Read-only.")
    listed.add_argument("--kind", choices=("decision", "glossary", "rule", "note"),
                        help="limit output to one kind")
    icap = inbox.add_parser("capture", help="write one unsorted note into inbox/")
    icap.add_argument("--title", required=True)
    icap.add_argument("--body", default="")
    icap.add_argument("--kind", default="note", choices=("note", "decision", "glossary", "rule"),
                      help="inbox kind (note, decision, glossary, rule)")
    itri = inbox.add_parser("triage", help="move an inbox note into context/ as a typed object")
    itri.add_argument("name", help="inbox filename")
    itri.add_argument("--type", required=True, choices=("task", "document", "meeting"))
    itri.add_argument("--project", help="project id (required for task)")
    itri.add_argument("--title", help="optional title override")
    idel = inbox.add_parser("delete", help="remove an inbox note")
    idel.add_argument("name", help="inbox filename")
    improve = sub.add_parser("improve", help="proposed improvements (model proposals to accept/reject)").add_subparsers(dest="sub", required=True)
    improve.add_parser("list", help="list proposed improvements. Read-only.")
    imp_accept = improve.add_parser("accept", help="apply one: eval-case writes an eval, prompt writes a prompt, code files a task")
    imp_accept.add_argument("name")
    imp_reject = improve.add_parser("reject", help="dismiss one")
    imp_reject.add_argument("name")
    imp_reject.add_argument("--reason", default="", help="why it was rejected (recorded)")
    imp_edit = improve.add_parser("edit", help="replace the ## Change section of a proposed improvement")
    imp_edit.add_argument("name")
    imp_edit.add_argument("--change", required=True, help="replacement text for ## Change")

    slop_root = sub.add_parser("slop", help="inspect and manage deterministic anti-slop rules")
    slop_root.add_argument("--contribution", default="", help="contribution id whose branch diff hunks to check")
    slop_root.add_argument("--path", default="", help="local file path to check")
    slop_root.add_argument("--diff", dest="git_diff", default="", help="git diff range to check (e.g. HEAD~1..HEAD)")
    slop_root.add_argument("--staged", action="store_true", help="check staged git diff (--cached)")
    slop_root.add_argument("--github-annotations", action="store_true", dest="github_annotations",
                           help="emit GitHub Actions ::error / ::warning annotations")
    slop_root.add_argument("--format", choices=("text", "json", "sarif"), default="text",
                           help="output format: text (default), json, or sarif (SARIF 2.1.0)")
    slop_root.add_argument("--json", action="store_true", help="emit JSON")
    slop_p = slop_root.add_subparsers(dest="sub")
    slop_chk = slop_p.add_parser("check", help="check a contribution diff, git diff, or file against built-in + custom rules")
    slop_chk_tgt = slop_chk.add_mutually_exclusive_group(required=True)
    slop_chk_tgt.add_argument("--contribution", help="contribution id whose branch diff hunks to check")
    slop_chk_tgt.add_argument("--path", help="local file path to check")
    slop_chk_tgt.add_argument("--diff", dest="git_diff", help="git diff range to check (e.g. HEAD~1..HEAD)")
    slop_chk_tgt.add_argument("--staged", action="store_true", help="check staged git diff (--cached)")
    slop_chk.add_argument("--github-annotations", action="store_true", dest="github_annotations",
                          help="emit GitHub Actions ::error / ::warning annotations")
    slop_chk.add_argument("--format", choices=("text", "json", "sarif"), default="text",
                          help="output format: text (default), json, or sarif (SARIF 2.1.0)")
    slop_chk.add_argument("--json", action="store_true", help="emit JSON")
    slop_rules = slop_p.add_parser("rules", help="list built-in and custom anti-slop rules")
    slop_rules.add_argument("--repo", default="", help="optional repo id to include .stead/slop-rules.json")
    slop_rules.add_argument("--json", action="store_true", help="emit JSON")
    slop_add = slop_p.add_parser("add", help="add or update a custom rule in context/slop-rules.json")
    slop_add.add_argument("--id", required=True, help="rule id (lowercase slug)")
    slop_add.add_argument("--pattern", required=True, help="regex pattern (<= 240 chars, ReDoS-checked)")
    slop_add.add_argument("--message", required=True, help="diagnostic message (<= 300 chars)")
    slop_add.add_argument("--ext", default="*", help="comma-separated extensions e.g. .py,.js (default *)")
    slop_add.add_argument("--advisory", action="store_true", help="mark rule advisory instead of hard-blocking")
    slop_add.add_argument("--json", action="store_true", help="emit JSON")
    slop_rem = slop_p.add_parser("remove", help="remove a custom rule from context/slop-rules.json")
    slop_rem.add_argument("--id", required=True, help="custom rule id to remove")
    slop_rem.add_argument("--json", action="store_true", help="emit JSON")
    lk = sub.add_parser("lock", help="inspect or clear the build lock for a contribution's checkout")
    lk.add_argument("--contribution", required=True)
    lk.add_argument("--clear", action="store_true", help="remove a stale lock (or any lock with --force)")
    lk.add_argument("--force", action="store_true", help="with --clear, remove even an active lock")
    sett = sub.add_parser("settings", help="deployment mode and access token").add_subparsers(dest="sub", required=True)
    sdep = sett.add_parser("deployment", help="switch deployment mode between single and multi")
    sdep.add_argument("--mode", required=True, choices=("single", "multi"))
    sett.add_parser("rotate", help="rotate the shared-server access token (printed once)")
    sui = sett.add_parser("ui", help="get or set the cockpit view mode (simplified or advanced)")
    sui.add_argument("--mode", choices=("simplified", "advanced"),
                     help="simplified (core workflow views) or advanced (all 10 views)")
    sth = sett.add_parser("theme", help="get or set the cockpit color theme (system, dark, or light)")
    sth.add_argument("--mode", choices=("system", "dark", "light"),
                     help="system (follows prefers-color-scheme), dark, or light")
    sonb = sett.add_parser("onboarding", help="get or set the Cockpit Getting Started checklist visibility")
    sonb_g = sonb.add_mutually_exclusive_group()
    sonb_g.add_argument("--dismiss", action="store_true", help="hide the Getting Started checklist")
    sonb_g.add_argument("--show", action="store_true", help="show the Getting Started checklist")
    sched_root = sub.add_parser("schedule", help="the weekly and monitor local jobs")
    sched_root.add_argument("--uninstall", action="store_true", help="remove installed scheduled jobs")
    sched_root.add_argument("--job", default="all", choices=("all", "weekly", "monitor"),
                            help="with --uninstall, which job to remove (default: all)")
    sched_root.add_argument("--json", action="store_true", help="emit JSON")
    sched = sched_root.add_subparsers(dest="sub")
    sshow = sched.add_parser("show", help="print the Friday command. Does not install it.")
    sshow.add_argument("--project", help="also assemble this project's status")
    sshow.add_argument("--watch", action="store_true", help="also build and publish watched specs")
    sshow.add_argument("--merge", action="store_true", help="with --watch, merge when reach: merge")
    sshow.add_argument("--interval", choices=("hourly", "daily"),
                       help="print the shorter monitor cadence (sync + watch) "
                            "instead of the weekly digest job")
    sinst = sched.add_parser("install", help="install weekly or monitor local job (Windows/macOS/Linux). No remote writes.")
    sinst.add_argument("--project", help="also assemble this project's status")
    sinst.add_argument("--watch", action="store_true", help="also build and publish watched specs")
    sinst.add_argument("--merge", action="store_true", help="with --watch, merge when reach: merge")
    sinst.add_argument("--interval", choices=("hourly", "daily"),
                       help="install the shorter monitor cadence (sync + watch) "
                            "instead of the weekly digest job")
    suninst = sched.add_parser("uninstall", help="remove installed weekly/monitor scheduled jobs")
    suninst.add_argument("--job", default="all", choices=("all", "weekly", "monitor"),
                         help="which job to remove (default: all)")
    suninst.add_argument("--json", action="store_true", help="emit JSON")
    sstat = sched.add_parser("status", help="show last-run health and recent errors for scheduled jobs")
    sstat.add_argument("--json", action="store_true", help="emit JSON")
    sstat.add_argument("--limit", type=int, default=20, help="recent runs to include (default 20)")
    srec = sched.add_parser("record", help="record a scheduled job outcome in local health log")
    srec.add_argument("--job", required=True, choices=("weekly", "monitor"))
    srec.add_argument("--ok", action="store_true", help="mark run as succeeded")
    srec.add_argument("--failed", action="store_true", help="mark run as failed")
    srec.add_argument("--summary", default="", help="short run summary")
    srec.add_argument("--error", default="", help="error message on failure")
    gc_p = sub.add_parser("gc", help="preview or prune old factory run-log folders and orphaned private sidecars (dry-run by default)")
    gc_p.add_argument("--older-than", type=int, default=30, dest="older_than",
                      help="prune runs older than N days (default 30)")
    gc_p.add_argument("--keep-last", type=int, default=20, dest="keep_last",
                      help="always keep the newest N runs per factory (default 20)")
    gc_p.add_argument("--factory", default="", help="limit pruning to one factory name")
    gc_p.add_argument("--no-orphans", action="store_true", dest="no_orphans",
                      help="skip sweeping orphaned private/{local_reviews,proofs,steer} JSON sidecars")
    gc_p.add_argument("--apply", action="store_true",
                      help="actually delete matching run folders and orphaned sidecars (default is dry-run preview)")
    gc_p.add_argument("--json", action="store_true", help="emit JSON")
    bak_p = sub.add_parser("backup", help="create a verified zip backup (markdown + online SQLite snapshot)")
    bak_p.add_argument("--out", default="", help="optional output zip file or directory")
    bak_p.add_argument("--no-private", action="store_true", dest="no_private",
                       help="exclude private/ from the backup archive")
    bak_p.add_argument("--encrypt", action="store_true",
                       help="encrypt archive with Scrypt + AES-256-GCM (requires stead[security])")
    bak_p.add_argument("--passphrase-env", default="STEAD_BACKUP_PASSPHRASE", dest="passphrase_env",
                       help="environment variable holding backup encryption passphrase (default: STEAD_BACKUP_PASSPHRASE)")
    bak_p.add_argument("--include-private-config", action="store_true", dest="include_private_config",
                       help="with --encrypt, include private config inside the encrypted archive")
    bak_p.add_argument("--json", action="store_true", help="emit JSON")
    res_p = sub.add_parser("restore", help="verify checksums and restore a Stead backup archive")
    res_p.add_argument("archive", help="path to stead-backup-*.zip or .zip.enc")
    res_p.add_argument("--force", action="store_true",
                       help="overwrite existing markdown files in target workspace")
    res_p.add_argument("--passphrase-env", default="STEAD_BACKUP_PASSPHRASE", dest="passphrase_env",
                       help="environment variable holding decryption passphrase (default: STEAD_BACKUP_PASSPHRASE)")
    res_p.add_argument("--include-private-config", action="store_true", dest="include_private_config",
                       help="allow restoring private config from an encrypted backup archive")
    res_p.add_argument("--json", action="store_true", help="emit JSON")
    hook = sub.add_parser("hook", help="loopback or shared-server capture webhook").add_subparsers(dest="sub", required=True)
    hook.add_parser("set", help="create a webhook token. Printed once. Stored in stead.json.")
    hook.add_parser("show", help="say whether a webhook token is set. Never prints it.")
    hook.add_parser("revoke", help="revoke and disable the stored webhook token.")

    dele = sub.add_parser("delete", help="remove one object file. Git history is the audit trail.")
    dele.add_argument("type", choices=("project", "task", "document", "meeting", "repo", "actor", "contribution"))
    dele.add_argument("id")
    dele.add_argument("--force", action="store_true",
                      help="delete a project or repo that still has linked objects")

    bld = sub.add_parser("build", help="model-driven build: plan, edit, run checks, commit. Optional PR.")
    bld.add_argument("--contribution", required=True)
    bld.add_argument("--publish", action="store_true",
                     help="push the branch and open a pull request when the ceiling allows")
    bld.add_argument("--merge", action="store_true",
                     help="after opening, merge when the repo says reach: merge and checks are green")
    bld.add_argument("--steps", type=int, default=300,
                     help="max model steps for this build (default 300)")
    bld.add_argument("--resume", action="store_true",
                     help="continue a failed build on its branch, keeping its WIP commit")
    bld.add_argument("--retry", action="store_true",
                     help="re-run a spec that already had a failed build attempt, "
                          "without re-approving its body")
    bld.add_argument("--wait", action="store_true",
                     help="with --publish, wait for PR checks before merging")
    bld.add_argument("--wait-minutes", type=int, default=30)
    bld.add_argument("--repair-rounds", type=int, default=2,
                     help="how many failed check rounds the model may fix")
    bld.add_argument("--max-minutes", type=int, default=240,
                     help="wall-clock budget for this build (default 240 = 4 hours)")
    bld.add_argument("--max-tokens", type=int,
                     help="token budget for this build. Defaults to the install default.")
    bld.add_argument("--max-cost", type=float,
                     help="USD budget for this build (needs model prices). "
                          "Defaults to the install default.")
    bld.add_argument("--include-proof", action="store_true",
                     help="with --publish on kind: own repos, include verified acceptance proof & walkthrough in PR body")
    bld.add_argument("--steer", default="",
                     help="queue a trusted operator steering note before the build starts")
    st_p = sub.add_parser("steer", help="queue a trusted operator steering note or inspect receipts for a build")
    st_p.add_argument("--contribution", required=True)
    st_p.add_argument("--note", default="", help="trusted operator amendment (<= 2000 chars)")
    st_p.add_argument("--status", action="store_true",
                      help="show queued and applied steering receipts for this contribution")
    st_p.add_argument("--resume", action="store_true",
                      help="also resume the build branch after queueing the steer note")
    st_p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    df = sub.add_parser("diff", help="inspect the committed local git diff on a contribution's build branch")
    df.add_argument("--contribution", required=True)
    df.add_argument("--stat", action="store_true",
                    help="show only the diffstat summary")
    df.add_argument("--file", default="", dest="file_path",
                    help="filter diff and local notes to a single repository-relative path")
    df.add_argument("--notes", action="store_true",
                    help="also display local pre-PR review notes")
    df.add_argument("--json", action="store_true",
                    help="emit machine-readable JSON")
    rev = sub.add_parser("review", help="independent reviewer pass on a build branch. Approve or reject.")
    rev.add_argument("--contribution", required=True)
    rev.add_argument("--require-independent", action="store_true",
                     help="refuse to run unless the reviewer model is distinct from the builder model")
    rev.add_argument("--walkthrough", action=argparse.BooleanOptionalAction, default=True,
                     help="include intent-grouped diff walkthrough (default: on)")
    rev.add_argument("--json", action="store_true",
                     help="emit machine-readable JSON")
    tq = sub.add_parser("test-quality", help="check a test file or build branch diff for hollow or tautological assertions")
    tq.add_argument("--path", default="", help="repository-relative or local test file path")
    tq.add_argument("--contribution", default="", help="contribution id whose build branch diff tests to inspect")
    tq.add_argument("--format", choices=("text", "json", "sarif"), default="text",
                    help="output format: text (default), json, or sarif (SARIF 2.1.0)")
    tq.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    rn_note = sub.add_parser("review-note", help="manage local pre-PR inline review notes").add_subparsers(dest="sub", required=True)
    rna = rn_note.add_parser("add", help="attach a local review note to a file and line")
    rna.add_argument("--contribution", required=True)
    rna.add_argument("--path", required=True, help="repository-relative file path")
    rna.add_argument("--line", required=True, type=int, help="1-based target line number")
    rna.add_argument("--body", required=True, help="review note text")
    rna.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    rnl = rn_note.add_parser("list", help="list local review notes for a contribution")
    rnl.add_argument("--contribution", required=True)
    rnl.add_argument("--unresolved", action="store_true", help="only show unresolved notes")
    rnl.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    rnc = rn_note.add_parser("clear", help="remove one or all local review notes")
    rnc.add_argument("--contribution", required=True)
    rnc.add_argument("--id", dest="note_id", default=None, help="optional note id to remove")
    rnc.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    adr = sub.add_parser("address", help="address review comments on a published PR or local review notes")
    adr.add_argument("--contribution", required=True)
    adr.add_argument("--local", action="store_true",
                     help="address local pre-PR review notes on the build branch without pushing")
    adr.add_argument("--no-push", action="store_true",
                     help="commit the fix locally; do not push to the PR")
    adr.add_argument("--json", action="store_true",
                     help="emit machine-readable JSON")

    sp = sub.add_parser("spec", help="approve a feature spec by its body hash").add_subparsers(dest="sub", required=True)
    spa = sp.add_parser("approve", help="approve the current body of a contribution as a build spec")
    spa.add_argument("--contribution", required=True)
    spa.add_argument("--build", action="store_true",
                     help="immediately start a build after approving the spec")
    spa.add_argument("--publish", action="store_true",
                     help="with --build, open a PR after a successful build")
    spa.add_argument("--merge", action="store_true",
                     help="with --build --publish, merge when checks are green and reach allows")
    spa.add_argument("--resume", action="store_true",
                     help="with --build, continue on an existing build branch")
    spa.add_argument("--retry", action="store_true",
                     help="with --build, retry on a clean branch")
    spa.add_argument("--wait", action="store_true",
                     help="with --build --publish, wait for PR checks")
    spa.add_argument("--wait-minutes", type=int, default=30)
    spa.add_argument("--repair-rounds", type=int, default=2)
    spa.add_argument("--steps", type=int, default=300)
    spa.add_argument("--max-minutes", type=int, default=240)
    spa.add_argument("--max-tokens", type=int, default=None)
    spa.add_argument("--max-cost", type=float, default=None)
    spa.add_argument("--include-proof", action="store_true",
                     help="with --build --publish on kind: own repos, include acceptance proof & walkthrough in PR body")
    spd = sp.add_parser("draft", help="draft a feature spec from a raw issue in one model call")
    spd.add_argument("--contribution",
                     help="the source issue id (mutually exclusive with --all)")
    spd.add_argument("--all", action="store_true",
                     help="draft every open stead-build issue with no draft yet. Never approves.")
    spd.add_argument("--redraft", action="store_true",
                     help="replace the body of the existing draft and clear its approval")
    spd.add_argument("--profile", choices=SPEC_PROFILES, default=None,
                     help="draft for standard (default) or micro spec profile")
    spx = sp.add_parser("acceptance", help="run a contribution's approved acceptance: check command")
    spx.add_argument("--contribution", required=True)
    spx.add_argument("--path", help="override repo checkout path (useful in CI)")
    spx.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    spr = sp.add_parser("reject", help="reject a spec and record its approach as a private dead-end memory")
    spr.add_argument("--contribution", required=True)
    spr.add_argument("--reason", required=True, help="why this spec/approach was rejected")
    spr.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    sps = sp.add_parser("split", help="split a large feature spec into dependency-linked slice specs")
    sps.add_argument("--contribution", required=True)
    sps.add_argument("--max-slices", type=int, default=4,
                     help="maximum number of child slices to create (2..6, default 4)")
    sps.add_argument("--deterministic", action="store_true",
                     help="use deterministic vertical slicer without calling a model")
    sps.add_argument("--dag", action="store_true",
                     help="wire fan-out/fan-in dependency DAG instead of a linear chain")
    sps.add_argument("--stack", action="store_true",
                     help="record base_slice on single-parent slices for stacked PR branches")
    sps.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    sy = sub.add_parser("sync", help="sync external context or git-sync local context").add_subparsers(dest="sub", required=True)
    sg = sy.add_parser("github", help="cache your GitHub PRs/reviews/issues via gh (READ-ONLY)")
    sg.add_argument("--author", default="@me")
    sg.add_argument("--limit", type=int, default=30)
    sg.add_argument("--offline", action="store_true",
                    help="skip network; re-index existing contribution files")
    sg.add_argument("--digest", action="store_true",
                    help="if the cache changed, assemble the digest. Nothing is posted.")
    sg.add_argument("--repo", action="append", metavar="OWNER/NAME",
                    help="only this repo (repeatable). Overrides the saved scope for this run.")
    sg.add_argument("--all-repos", action="store_true",
                    help="ignore the saved scope for this run")
    sg.add_argument("--remember", action="store_true",
                    help="save --repo as this store's default scope (or clear it with --all-repos)")
    sg.add_argument("--inbound-prs", action="store_true", dest="inbound_prs",
                    help="also fetch open inbound PRs for scoped or tracked GitHub repos (READ-ONLY)")
    pt = sub.add_parser("pr-triage", help="deterministically triage cached open inbound PRs for a repo")
    pt.add_argument("--repo", required=True, help="repo id, slug, or owner/name")
    pt.add_argument("--json", action="store_true", help="emit JSON")
    sgl = sy.add_parser("gitlab", help="cache your GitLab MRs and issues via glab (READ-ONLY)")
    sgl.add_argument("--offline", action="store_true",
                     help="skip network; re-index existing contribution files")
    sgl.add_argument("--repo", action="append", metavar="GROUP/NAME",
                     help="only this GitLab repo (repeatable)")
    sgl.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    sc = sy.add_parser("context", help="commit local context/ + inbox/ changes, pull --rebase, and optionally push")
    sc.add_argument("--push", action="store_true",
                    help="push committed context changes to the configured remote tracking branch")
    sc.add_argument("--message", default="",
                    help="custom commit message (default: stead: sync context (YYYY-MM-DD))")
    sc.add_argument("--json", action="store_true",
                    help="emit machine-readable JSON")
    st = sy.add_parser("tracker", help="cache open issues from configured Linear/Jira trackers (READ-ONLY)")
    st.add_argument("--repo", default="", help="only this repo id or slug")
    st.add_argument("--limit", type=int, default=50, help="max open issues per repo (default 50)")
    st.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    model = sub.add_parser("model", help="the rented model factories may draft with").add_subparsers(dest="sub", required=True)
    model.add_parser("show", help="show the configured model. Never prints the key.")
    ms = model.add_parser("set", help="choose an OpenAI-compatible endpoint")
    from ctx.models import MAX_JUDGE_RUNS, MODEL_ROLES, PROVIDERS
    ms.add_argument("--provider", required=True, choices=tuple(PROVIDERS))
    ms.add_argument("--name", required=True, help="model name, such as gpt-4.1-mini or llama3.2")
    ms.add_argument("--base-url", help="defaults to the provider preset")
    ms.add_argument("--key", help="stored in gitignored stead.json. Prefer STEAD_MODEL_API_KEY.")
    ms.add_argument("--key-env", default=None)
    ms.add_argument("--review", action="store_true",
                    help="configure the optional independent reviewer model. "
                         "Falls back to the builder model when unset.")
    ms.add_argument("--input-price", type=float,
                    help="USD per 1M input tokens, for a cost budget")
    ms.add_argument("--output-price", type=float,
                    help="USD per 1M output tokens, for a cost budget")
    ms.add_argument("--call-timeout", type=int, metavar="SECONDS",
                    help="seconds one model call may take during a build or "
                         "review (default 300, 30 to 7200). Raise it for a large "
                         "local model.")
    ms.add_argument("--context", type=int, metavar="TOKENS",
                    help="the model's context window in tokens (0 = unset). "
                         "Local models vary wildly; set this so the build trims "
                         "its prompt instead of overflowing the window.")
    ms.add_argument("--max-tokens", type=int, metavar="TOKENS",
                    help="max output tokens per completion (Anthropic default 8192)")
    ms.add_argument("--prompt-caching", dest="prompt_caching", action="store_true", default=None,
                    help="enable Anthropic ephemeral prompt caching on system prompts")
    ms.add_argument("--no-prompt-caching", dest="prompt_caching", action="store_false",
                    help="disable Anthropic ephemeral prompt caching")
    mt = model.add_parser("test", help="one live call to prove the model works. Never prints the key.")
    mt.add_argument("--prompt", default="Reply with exactly one word: ok")
    mt.add_argument("--timeout", type=int, default=60)
    mb = model.add_parser("bench", help="run readiness self-tests against the configured model")
    mb.add_argument("--role", default="build", choices=MODEL_ROLES,
                    help="model role to test (default: build)")
    mb.add_argument("--suite", default="", choices=("", "core", "role", "all"),
                    help="check suite: core (default), role (role-specific contracts), or all")
    mb.add_argument("--timeout", type=int, default=None,
                    help="per-check timeout in seconds")
    mb.add_argument("--history", action="store_true",
                    help="show recent persisted model benchmark ledger entries")
    mb.add_argument("--compare", action="store_true",
                    help="compare latest readiness scores across profiles and models")
    mb.add_argument("--json", action="store_true", help="output JSON")
    model.add_parser("list", help="list model ids the endpoint offers")
    model.add_parser("profiles", help="list saved model profiles and role bindings")
    ma = model.add_parser("add", help="save a named provider connection (a profile)")
    ma.add_argument("profile")
    ma.add_argument("--provider", required=True, choices=tuple(PROVIDERS))
    ma.add_argument("--name", required=True, help="model name, such as gpt-4.1-mini or llama3.2")
    ma.add_argument("--base-url", help="defaults to the provider preset")
    ma.add_argument("--key", help="stored in gitignored stead.json. Prefer an env var.")
    ma.add_argument("--key-env", default=None)
    ma.add_argument("--input-price", type=float, help="USD per 1M input tokens")
    ma.add_argument("--output-price", type=float, help="USD per 1M output tokens")
    ma.add_argument("--call-timeout", type=int, metavar="SECONDS")
    ma.add_argument("--context", type=int, metavar="TOKENS",
                    help="the model's context window in tokens (0 = unset)")
    ma.add_argument("--max-tokens", type=int, metavar="TOKENS",
                    help="max output tokens per completion")
    ma.add_argument("--prompt-caching", dest="prompt_caching", action="store_true", default=None,
                    help="enable Anthropic ephemeral prompt caching on system prompts")
    ma.add_argument("--no-prompt-caching", dest="prompt_caching", action="store_false",
                    help="disable Anthropic ephemeral prompt caching")
    mr = model.add_parser("remove", help="remove a saved profile")
    mr.add_argument("profile")
    mrole = model.add_parser("role", help="bind a job to a profile")
    mrole.add_argument("role", choices=MODEL_ROLES)
    mrole.add_argument("profile", help="profile name, or '-' to unbind and fall back to the default")

    ev = sub.add_parser("eval", help="factory eval cases").add_subparsers(dest="sub", required=True)
    er = ev.add_parser("run", help="check eval files. No model, no network.")
    er.add_argument("--factory")
    ej = ev.add_parser("judge", help="ask the configured model to judge one draft")
    ej.add_argument("--factory", required=True)
    ej.add_argument("--case", required=True)
    ej.add_argument("--output", help="path to the draft markdown (defaults to newest recorded run)")
    ej.add_argument("--prompt-version", default="",
                    help="select a recorded draft version, or label --output (defaults to production for files)")
    ej.add_argument("--runs", type=int, default=1,
                    help=f"judge the draft 1–{MAX_JUDGE_RUNS} times (default: 1)")
    es = ev.add_parser("status", help="show per-case pass rates from local history")
    es.add_argument("--factory", required=True)
    es.add_argument("--version", default="", help="factory prompt version (defaults to production)")
    ep = ev.add_parser("replay", help="replay code-pipeline evals (checks, diff size, human acceptance)")
    ep.add_argument("--factory", default="feature-builder")
    ep.add_argument("--case", default="", help="optional single pipeline eval case id")
    ep.add_argument("--live", action="store_true", help="run the configured model against fixture specs")
    ep.add_argument("--mode", default="auto", choices=("auto", "agent", "single-shot"),
                    help="with --live, execution mode (auto=real agent.build when spec is present)")
    ep.add_argument("--role", default="build", choices=MODEL_ROLES, help="with --live, model role to evaluate")
    ep.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    dg = sub.add_parser("digest", help="assemble the weekly contribution digest")
    dg.add_argument("--shadow", action="store_true", help="shadow mode (default)")
    dg.add_argument("--live", action="store_true", help="record as live. Still does not post.")
    dg.add_argument("--generate", action="store_true",
                    help="draft with the configured model. Nothing is posted.")

    st = sub.add_parser("status", help="project rollup: task counts + recent runs")
    st.add_argument("project")

    run = sub.add_parser("run", help="run ledger").add_subparsers(dest="sub", required=True)
    rl = run.add_parser("log", help="record a run / supply generated output + verdict")
    rl.add_argument("--factory", required=True)
    rl.add_argument("--task", required=True, help="task reference (project id for the status factory)")
    rl.add_argument("--prompt-version", required=True)
    rl.add_argument("--output")
    rl.add_argument("--verdict", default="pending")
    rl.add_argument("--project")
    rl.add_argument("--mode", default="shadow", choices=("shadow", "live"))
    rf = run.add_parser("file", help="file an approved digest or status as a private document. Never posts.")
    rf.add_argument("--run", required=True)
    rf.add_argument("--title")
    rv = run.add_parser("verdict", help="record a human review verdict (approved/rejected) on an existing run")
    rv.add_argument("--run", required=True)
    rv.add_argument("--verdict", required=True, choices=("approved", "rejected"))
    rv.add_argument("--note", default="", help="optional review note")
    rv.add_argument("--remember", action="store_true",
                    help="when rejecting with --note, also save a private rejection-memory document")
    rt = run.add_parser("tasks", help="list recent persisted background tasks and metrics")
    rt.add_argument("--limit", type=int, default=20, help="max tasks to display (default 20)")
    rt.add_argument("--json", action="store_true", help="emit JSON")
    rc = run.add_parser("cancel", help="mark a persisted background task as cancelled")
    rc.add_argument("--id", required=True, help="background task id")
    rsh = run.add_parser("show", help="inspect one factory run record, prompt, bundle, and draft")
    rsh.add_argument("id", help="run id")
    rsh.add_argument("--json", action="store_true", help="emit JSON")
    pr = sub.add_parser("prompt", help="versioned prompts").add_subparsers(dest="sub", required=True)
    pl = pr.add_parser("list", help="list prompt versions")
    pl.add_argument("--factory", required=True)
    pp = pr.add_parser("promote", help="promote a version to production (retire old)")
    pp.add_argument("--factory", required=True)
    pp.add_argument("--version", required=True)

    from ctx.scaffold import INPUTS as SCAFFOLD_INPUTS, TEMPLATES as SCAFFOLD_TEMPLATES
    fr = sub.add_parser("factory", help="factory runner").add_subparsers(dest="sub", required=True)
    frun = fr.add_parser("run", help="assemble a bundle. --generate drafts with the configured model.")
    frun.add_argument("--factory", required=True)
    frun.add_argument("--project", help="project id. Not needed for weekly-contribution-digest or context-maintenance")
    frun.add_argument("--contribution", help="spec contribution id (required for feature-builder)")
    frun.add_argument("--repo", help="repo id (required for repo-scoped factories)")
    frun.add_argument("--shadow", action="store_true", help="shadow mode (default)")
    frun.add_argument("--live", action="store_true", help="record as live. Still does not push or open a PR.")
    frun.add_argument("--generate", action="store_true",
                      help="draft with the configured model. Nothing is posted or pushed.")
    frun.add_argument("--reach", choices=("observe", "spec", "build", "deliver", "ghost", "shadow", "draft-pr", "pr", "merge"),
                      help="feature-builder only. Cannot exceed the repo ceiling. "
                           "Does not push. Merge is never inherited.")
    fwatch = fr.add_parser("watch", help="assemble open feature specs on repos set to watch")
    fwatch.add_argument("--build", action="store_true",
                        help="run the model build after assembly. Needs a configured model.")
    fwatch.add_argument("--publish", action="store_true",
                        help="with --build, open a pull request when the ceiling allows")
    fwatch.add_argument("--merge", action="store_true",
                        help="with --publish, merge when the repo says reach: merge and checks are green")
    fwatch.add_argument("--workers", type=int, default=1,
                        help="max concurrent cross-repo builds when --build is set (1-8, default 1)")
    fnew = fr.add_parser("new", help="scaffold a factory folder. Does not call a model.")
    fnew.add_argument("--name", default="")
    fnew.add_argument("--title", default="")
    fnew.add_argument("--input", default="project", choices=SCAFFOLD_INPUTS)
    fnew.add_argument("--template", default="", choices=SCAFFOLD_TEMPLATES)
    fdel = fr.add_parser("delete", help="remove a factory folder. Refuses shipped factories and run logs without --force.")
    fdel.add_argument("--name", required=True)
    fdel.add_argument("--force", action="store_true",
                      help="also delete a shipped factory or its run logs (audit trail)")
    fpub = fr.add_parser("publish", help="push an isolated branch and open a pull request. Never merges.")
    fpub.add_argument("--contribution", required=True)
    fpub.add_argument("--include-proof", action="store_true",
                      help="for kind: own repos, include verified acceptance proof & walkthrough in PR body")
    fmerge = fr.add_parser("merge", help="merge a green pull request. Repo must say reach: merge. Never bypasses protection.")
    fmerge.add_argument("--contribution", required=True)
    fmerge.add_argument("--cleanup", action="store_true",
                        help="delete the local build branch after a verified merge")
    rep = sub.add_parser("repair", help="fetch failing CI logs for a PR and run a resumable repair build")
    rep.add_argument("--contribution", required=True)
    rep.add_argument("--no-push", action="store_true", help="commit locally without pushing")
    rep.add_argument("--flaky-retries", type=int, default=1,
                     help="local check retries on branch before spending repair tokens (0 disables, default 1)")
    rep.add_argument("--json", action="store_true", help="emit JSON")
    fcomment = fr.add_parser("comment", help="comment on the issue linking the PR. Gated: allow_comment + kind own.")
    fcomment.add_argument("--contribution", required=True)
    fcomment.add_argument("--pr-url", help="the pull request URL to link; defaults to the build record's")
    fdef = fr.add_parser("defaults", help="install factory preference. Cannot be merge.")
    fdef.add_argument("--trigger", choices=("on-demand", "watch"))
    fdef.add_argument("--reach", choices=("observe", "spec", "build", "ghost", "shadow", "draft-pr", "pr"))
    fdef.add_argument("--max-builds-per-day", type=int,
                      help="watched builds after which the scheduler stops (0 = no cap)")
    fdef.add_argument("--build-minutes", type=int,
                      help="wall-clock budget for each watched build")
    fdef.add_argument("--max-tokens-per-build", type=int,
                      help="token budget for each build (0 = off)")
    fdef.add_argument("--max-cost-per-build", type=float,
                      help="USD budget for each build, needs model prices (0 = off)")
    fdef.add_argument("--max-spend-per-day", type=float,
                      help="cumulative daily USD spend cap across builds (0 = off)")
    fdef.add_argument("--max-spend-per-month", type=float,
                      help="cumulative monthly USD spend cap across builds (0 = off)")
    fr.add_parser("stop", help="create .stead-stop: builds stop between steps")
    fr.add_parser("start", help="remove .stead-stop and allow builds again")

    welcome = sub.add_parser("welcome", help="first run: name a project and optional GitHub URL")
    welcome.add_argument("--title", required=True)
    welcome.add_argument("--url", help="https://github.com/owner/name")
    welcome.add_argument("--deployment", default="single", choices=("single", "multi"),
                         help="single: this computer. multi: shared server, needs Docker")
    welcome.add_argument("--save-default", action="store_true", dest="save_default",
                         help="save this workspace as the default root (avoiding --root)")

    ob = sub.add_parser("onboard", help="create a project, its repo record, and the initial constitution")
    ob.add_argument("--title", required=True)
    ob.add_argument("--kind", default="own", choices=REPO_KINDS)
    ob.add_argument("--url", help="https://github.com/owner/name")
    ob.add_argument("--path", help="existing code directory; not this context repo")
    ob.add_argument("--method", default="spec-kit", choices=CONTRIB_METHODS,
                    help="spec-kit runs specify init when it is on PATH; builtin writes markdown only")
    ob.add_argument("--integration", default="claude",
                    choices=("claude", "copilot", "gemini", "codex", "generic"))
    ob.add_argument("--no-specify", action="store_true",
                    help="do not run specify init, even if it is installed")
    ob.add_argument("--no-import-docs", action="store_true", dest="no_import_docs",
                    help="do not auto-import existing docs/ or wiki/ Markdown files from --path")

    cockpit = sub.add_parser("ui", help="open the local cockpit in a browser (loopback only)")
    cockpit.add_argument("--port", type=int, default=None,
                         help="listen port (default 8765; stead.json may also set port)")
    cockpit.add_argument("--host", default=None,
                         help="single-user: loopback only. multi-user --deploy: 0.0.0.0")
    cockpit.add_argument("--deploy", action="store_true",
                         help="shared server. Requires an access token. Prefer Docker.")
    cockpit.add_argument("--no-browser", action="store_true",
                         help="serve without opening a browser")
    cockpit.add_argument("--demo", action="store_true",
                         help="seed the offline demo workspace before opening the cockpit")
    cockpit.add_argument("--tls-cert", default=None,
                         help="optional PEM certificate file for native HTTPS (pair with --tls-key)")
    cockpit.add_argument("--tls-key", default=None,
                         help="optional PEM private key file for native HTTPS (pair with --tls-cert)")

    from ctx.mcp_server import SUPPORTED_CLIENTS
    mcp_p = sub.add_parser("mcp", help="run the built-in MCP stdio server, config generator, or self-test")
    mcp_p.add_argument("--public-only", action="store_true", dest="public_only",
                       help="expose only public repos/contributions (hide private notes/meetings)")
    mcp_p.add_argument("--allow-writes", action="store_true", dest="allow_writes",
                       help="opt in to safe inbox capture, decision proposal, and task status write tools")
    mcp_sub = mcp_p.add_subparsers(dest="mcp_sub")
    mcp_serve = mcp_sub.add_parser("serve", help="run the MCP stdio JSON-RPC server (default)")
    mcp_serve.add_argument("--public-only", action="store_true", dest="public_only", default=argparse.SUPPRESS,
                           help="expose only public repos/contributions (hide private notes/meetings)")
    mcp_serve.add_argument("--allow-writes", action="store_true", dest="allow_writes", default=argparse.SUPPRESS,
                           help="opt in to safe inbox capture, decision proposal, and task status write tools")
    mcp_cfg = mcp_sub.add_parser("config", help="generate IDE/client MCP configuration snippet")
    mcp_cfg.add_argument("--client", default="claude-code", choices=SUPPORTED_CLIENTS,
                         help="target client (claude-code, cursor, codex, windsurf, antigravity)")
    mcp_cfg.add_argument("--public-only", action="store_true", dest="public_only", default=argparse.SUPPRESS,
                         help="include --public-only in generated args")
    mcp_cfg.add_argument("--allow-writes", action="store_true", dest="allow_writes", default=argparse.SUPPRESS,
                         help="include --allow-writes in generated args")
    mcp_cfg.add_argument("--json", action="store_true", help="emit JSON metadata + snippet")
    mcp_chk = mcp_sub.add_parser("check", help="run an in-memory MCP stdio round-trip self-test")
    mcp_chk.add_argument("--public-only", action="store_true", dest="public_only", default=argparse.SUPPRESS,
                         help="test with --public-only enabled")
    mcp_chk.add_argument("--allow-writes", action="store_true", dest="allow_writes", default=argparse.SUPPRESS,
                         help="test with --allow-writes enabled")
    mcp_chk.add_argument("--json", action="store_true", help="emit JSON self-test report")
    from ctx.agent_exports import EXPORT_TARGETS
    mcp_exp = mcp_sub.add_parser("export", help="generate agent instruction files (AGENTS.md, SKILL.md, CLAUDE.md, GEMINI.md, Cursor, Copilot, Windsurf)")
    mcp_exp.add_argument("--kind", default="", choices=("", *EXPORT_TARGETS),
                         help="legacy alias for --target (default: agents)")
    mcp_exp.add_argument("--target", default="", choices=("", *EXPORT_TARGETS),
                         help="export target: agents, skill, claude, gemini, cursor, copilot, windsurf, or all")
    mcp_exp.add_argument("--repo", default="", help="optional repo id to scope conventions and ADRs")
    mcp_exp.add_argument("--out", default="", help="optional output file or directory path to write")
    mcp_exp.add_argument("--check-drift", action="store_true", dest="check_drift",
                         help="check an existing directory (--out) for drifted exported instruction files")
    mcp_exp.add_argument("--json", action="store_true", help="emit JSON")

    from ctx.acp_server import SUPPORTED_ACP_CLIENTS
    acp_p = sub.add_parser("acp", help="run the built-in ACP (Agent Client Protocol) stdio server, config generator, or self-test")
    acp_p.add_argument("--public-only", action="store_true", dest="public_only",
                       help="expose only public repos/contributions (hide private notes/meetings)")
    acp_p.add_argument("--use-model", action="store_true", dest="use_model",
                       help="allow configured model responses during ACP prompt turns")
    acp_sub = acp_p.add_subparsers(dest="acp_sub")
    acp_serve = acp_sub.add_parser("serve", help="run the ACP stdio JSON-RPC server (default)")
    acp_serve.add_argument("--public-only", action="store_true", dest="public_only", default=argparse.SUPPRESS,
                           help="expose only public repos/contributions")
    acp_serve.add_argument("--use-model", action="store_true", dest="use_model", default=argparse.SUPPRESS,
                           help="allow configured model responses during ACP prompt turns")
    acp_cfg = acp_sub.add_parser("config", help="generate editor/client ACP configuration snippet")
    acp_cfg.add_argument("--client", default="zed", choices=SUPPORTED_ACP_CLIENTS,
                         help="target ACP client (zed, jetbrains, neovim, generic)")
    acp_cfg.add_argument("--public-only", action="store_true", dest="public_only", default=argparse.SUPPRESS,
                         help="include --public-only in generated args")
    acp_cfg.add_argument("--use-model", action="store_true", dest="use_model", default=argparse.SUPPRESS,
                         help="include --use-model in generated args")
    acp_cfg.add_argument("--json", action="store_true", help="emit JSON metadata + snippet")
    acp_chk = acp_sub.add_parser("check", help="run an in-memory ACP stdio round-trip self-test")
    acp_chk.add_argument("--public-only", action="store_true", dest="public_only", default=argparse.SUPPRESS,
                         help="test with --public-only enabled")
    acp_chk.add_argument("--json", action="store_true", help="emit JSON self-test report")

    stack_p = sub.add_parser("stack", help="inspect stacked contribution branches or topologically restack them")
    stack_p.add_argument("--repo", default="", help="filter stack status to one repo id or slug")
    stack_p.add_argument("--json", action="store_true", help="emit JSON")
    stack_sub = stack_p.add_subparsers(dest="stack_sub")
    stack_st = stack_sub.add_parser("status", help="show dependency-ordered branch stacks (default)")
    stack_st.add_argument("--repo", default=argparse.SUPPRESS, help="filter stack status to one repo id or slug")
    stack_st.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")
    stack_re = stack_sub.add_parser("restack", help="topologically rebase stacked local build branches onto parent tips")
    stack_re.add_argument("--repo", required=True, help="repo id or slug whose local build branches to restack")
    stack_re.add_argument("--dry-run", action="store_true", dest="dry_run",
                          help="preview rebase plan without modifying branches")
    stack_re.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")

    int_p = sub.add_parser("integrations", help="generate desktop quick-capture integrations (Raycast scripts, Web Clipper bookmarklet)")
    int_p.add_argument("--json", action="store_true", help="emit JSON")
    int_sub = int_p.add_subparsers(dest="int_sub")
    int_ray = int_sub.add_parser("raycast", help="print Raycast script commands for Stead capture & context search")
    int_ray.add_argument("--kind", default="all", choices=("capture", "search", "all"),
                         help="script kind: capture, search, or all (default)")
    int_ray.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")
    int_bm = int_sub.add_parser("bookmarklet", help="print a browser Web Clipper javascript: bookmarklet")
    int_bm.add_argument("--origin", default="http://127.0.0.1:8765",
                        help="Stead cockpit origin URL (default: http://127.0.0.1:8765)")
    int_bm.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")

    otel_p = sub.add_parser("otel", help="configure OpenTelemetry (gen_ai.*) OTLP/HTTP span export")
    otel_p.add_argument("--json", action="store_true", help="emit JSON")
    otel_sub = otel_p.add_subparsers(dest="otel_sub")
    otel_show = otel_sub.add_parser("show", help="show current OTel exporter configuration (default)")
    otel_show.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")
    otel_set = otel_sub.add_parser("set", help="update OTel exporter configuration in stead.json")
    otel_en = otel_set.add_mutually_exclusive_group()
    otel_en.add_argument("--enable", action="store_true", help="enable OTLP span export")
    otel_en.add_argument("--disable", action="store_true", help="disable OTLP span export")
    otel_set.add_argument("--endpoint", default=None, help="HTTPS OTLP/HTTP endpoint URL (empty clears)")
    otel_set.add_argument("--service-name", dest="service_name", default=None,
                          help="OTel service.name resource attribute")
    otel_set.add_argument("--headers-env", dest="headers_env", default=None,
                          help="environment variable name holding OTLP headers (empty clears)")
    otel_prompts = otel_set.add_mutually_exclusive_group()
    otel_prompts.add_argument("--include-prompts", dest="include_prompts", action="store_true", default=None,
                              help="opt in to exporting prompt content in spans")
    otel_prompts.add_argument("--no-include-prompts", dest="include_prompts", action="store_false",
                              help="exclude prompt content from spans (default)")
    otel_set.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")

    chatops_p = sub.add_parser("chatops", help="inspect or toggle HTTPS-only ChatOps action ingestion")
    chatops_p.add_argument("--json", action="store_true", help="emit JSON")
    chatops_sub = chatops_p.add_subparsers(dest="chatops_sub")
    chatops_show = chatops_sub.add_parser("show", help="show ChatOps readiness status (default)")
    chatops_show.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")
    chatops_set = chatops_sub.add_parser("set", help="enable or disable inbound ChatOps actions")
    chatops_en = chatops_set.add_mutually_exclusive_group()
    chatops_en.add_argument("--enable", action="store_true", help="enable inbound ChatOps actions")
    chatops_en.add_argument("--disable", action="store_true", help="disable inbound ChatOps actions")
    chatops_set.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")

    return p


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        prog = _cli_prog()
        print("Stead")
        print(f"  {prog} ui")
        print(f'  {prog} welcome --title "My Project"')
        print(f"  {prog} --help")
        return 0
    args = build_parser().parse_args(argv)
    from ctx.config import resolve_root
    root, root_source = resolve_root(args.root)
    if args.command in ("init", "welcome", "onboard", "ui") and root_source in ("cwd", "walk"):
        from ctx.onboard import is_stead_source_checkout, needs_welcome
        if is_stead_source_checkout(root) and needs_welcome(root):
            prog = _cli_prog()
            print(
                f"note: running inside the Stead source repository; pass --root ~/stead-workspace "
                f"(or `{prog} workspace use --create ~/stead-workspace`) to keep personal context separate from app code.",
                file=sys.stderr,
            )
    if args.command == "version":
        from ctx import __version__
        print(__version__)
        return 0
    if args.command == "init":
        rc = cmd_init(root, reset=args.reset, update_factories=bool(args.update_factories))
        if rc == 0 and getattr(args, "demo", False):
            from ctx.demo import seed_demo
            res = seed_demo(root)
            print(f"demo workspace seeded ({res['created_count']} file(s) created)")
        return rc
    if args.command == "demo":
        import json as _json
        from ctx.demo import clear_demo, demo_status, seed_demo
        action = "clear" if getattr(args, "clear", False) else (getattr(args, "action", None) or "seed")
        if action == "status":
            res = demo_status(root)
        elif action == "clear":
            res = clear_demo(root)
        else:
            res = seed_demo(root)
        if getattr(args, "json", False):
            print(_json.dumps(res, indent=2))
        elif action == "status":
            state_lbl = "active" if res["demo_mode"] else "off"
            print(f"demo workspace: {state_lbl} ({res['tracked_count']} tracked file(s))")
        elif action == "clear":
            print(f"demo workspace cleared ({res['removed_count']} file(s) removed)")
        else:
            print(f"demo workspace ready ({res['created_count']} file(s) created; project={res['project']})")
        return 0
    if args.command == "probe":
        import json as _json
        from ctx.onboard import probe_environment
        res = probe_environment(probe_local_models=not bool(getattr(args, "no_models", False)))
        if getattr(args, "json", False):
            print(_json.dumps(res, indent=2))
        else:
            tools_str = ", ".join(k for k, v in res["tools"].items() if v) or "(none)"
            print(f"tools: {tools_str}")
            harnesses_str = ", ".join(
                h["label"] for h in (res.get("harnesses") or []) if h.get("installed")
            ) or "(none)"
            print(f"harnesses: {harnesses_str}")
            if res["local_models"]:
                for srv in res["local_models"]:
                    print(f"local model server: {srv['label']} @ {srv['base_url']} "
                          f"({len(srv['models'])} model(s))")
            else:
                print("local model servers: (none detected on loopback)")
        return 0
    if args.command == "workspace":
        import json as _json
        from ctx.config import (
            ConfigError, clear_default_workspace, default_workspace_path, save_default_workspace,
        )
        if args.sub == "show":
            saved = default_workspace_path()
            info = {
                "root": str(root),
                "source": root_source,
                "default_root": str(saved) if saved else "",
                "is_default": bool(saved and saved == root),
            }
            if getattr(args, "json", False):
                print(_json.dumps(info, indent=2))
            else:
                print(f"active workspace: {info['root']} (via {info['source']})")
                print(f"saved default:    {info['default_root'] or '(not set)'}")
            return 0
        if args.sub == "use":
            target = Path(args.path).expanduser().resolve() if args.path else root
            try:
                saved = save_default_workspace(target, create=bool(getattr(args, "create", False)))
            except ConfigError as exc:
                raise SystemExit(str(exc)) from exc
            print(f"default workspace saved: {saved}")
            return 0
        if args.sub == "list":
            from ctx.config import recent_workspaces
            recents = recent_workspaces()
            if getattr(args, "json", False):
                print(_json.dumps({"recent_roots": recents}, indent=2))
            elif not recents:
                print("(no recent workspaces recorded)")
            else:
                for p_str in recents:
                    print(p_str)
            return 0
        cleared = clear_default_workspace()
        print("default workspace cleared" if cleared else "no default workspace was set")
        return 0
    if args.command == "capture":
        from ctx import ui as cockpit
        title = (getattr(args, "title", "") or "").strip() or args.text.strip().splitlines()[0][:60]
        try:
            res = cockpit.capture(root, title, args.text, kind=getattr(args, "kind", "note") or "note")
        except cockpit.UiError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"captured -> inbox/{res.get('name', '')}")
        return 0
    if args.command == "hooks":
        from ctx.ci_hooks import (
            HookError, install_pre_push_hook, render_github_action, render_pre_push_hook,
        )
        if args.sub == "github-action":
            print(render_github_action(), end="")
            return 0
        if args.sub == "pre-push":
            print(render_pre_push_hook(), end="")
            return 0
        try:
            res = install_pre_push_hook(root, args.repo, force=bool(getattr(args, "force", False)))
        except HookError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"installed pre-push hook -> {res['hook_path']}")
        return 0
    if args.command == "notify":
        import json as _json
        from ctx.notify import NotifyError, public_notify_config, save_notify_config, test_notification
        try:
            if args.sub == "show":
                info = public_notify_config(root)
                if getattr(args, "json", False):
                    print(_json.dumps(info, indent=2))
                else:
                    print(f"desktop: {'on' if info['desktop'] else 'off'}")
                    print(f"bell:    {'on' if info['bell'] else 'off'}")
                    print(f"webhook: {info['webhook_redacted'] or '(not set)'} ({info['webhook_kind']})")
                    print(f"events:  {', '.join(info['events']) or '(none)'}")
                return 0
            if args.sub == "set":
                ev = [e.strip() for e in args.events.split(",") if e.strip()] if getattr(args, "events", None) else None
                saved = save_notify_config(
                    root,
                    desktop=(args.desktop == "on") if getattr(args, "desktop", None) else None,
                    bell=(args.bell == "on") if getattr(args, "bell", None) else None,
                    webhook_url=getattr(args, "webhook_url", None),
                    webhook_kind=getattr(args, "webhook_kind", None),
                    events=ev,
                    clear_webhook=bool(getattr(args, "clear_webhook", False)),
                )
                print(f"notifications saved (desktop={'on' if saved['desktop'] else 'off'}, "
                      f"webhook={'set' if saved['webhook_set'] else 'off'})")
                return 0
            res = test_notification(root)
            if getattr(args, "json", False):
                print(_json.dumps(res, indent=2))
            else:
                print(f"delivered: {', '.join(res['delivered']) or '(no channels enabled)'}")
                for err in res.get("errors") or []:
                    print(f"error: {err}")
            return 0 if res.get("ok") else 1
        except NotifyError as exc:
            raise SystemExit(str(exc)) from exc
    if args.command == "completion":
        cmds = "version init demo probe workspace notify completion upgrade doctor metrics task sync digest status prompt ui model repo contribution actor eval context run inbox improve slop spec review test-quality review-note address repair build steer diff schedule gc backup restore factory account audit lock settings delete hook welcome onboard project document meeting show rename wiki pr-triage mcp acp stack integrations otel chatops"
        if args.shell == "bash":
            print(f'_stead_completions() {{ COMPREPLY=($(compgen -W "{cmds}" -- "${{COMP_WORDS[COMP_CWORD]}}")); }}\ncomplete -F _stead_completions stead')
        elif args.shell == "zsh":
            print(f'#compdef stead\n_stead() {{ local -a cmds=({cmds}); _describe "command" cmds; }}\ncompdef _stead stead')
        elif args.shell == "fish":
            for c in cmds.split():
                print(f"complete -c stead -n '__fish_use_subcommand' -a '{c}'")
        else:
            words = ", ".join(f"'{c}'" for c in cmds.split())
            print(f"Register-ArgumentCompleter -Native -CommandName stead -ScriptBlock {{ param($w) @({words}) | Where-Object {{ $_ -like \"$w*\" }} | ForEach-Object {{ [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_) }} }}")
        return 0
    if args.command == "embeddings":
        import json as _json
        from ctx.semantic import (
            SemanticError, index_embeddings, public_embeddings_config, save_embeddings_config,
        )
        try:
            if args.sub == "show":
                info = public_embeddings_config(root)
                if getattr(args, "json", False):
                    print(_json.dumps(info, indent=2))
                else:
                    print(f"enabled: {'on' if info['enabled'] else 'off'}")
                    print(f"provider: {info['provider']} ({info['model']})")
                    print(f"base_url: {info['base_url']}")
                    print(f"indexed:  {info['indexed_count']} object(s)")
                return 0
            if args.sub == "set":
                en = True if getattr(args, "enable", False) else (False if getattr(args, "disable", False) else None)
                saved = save_embeddings_config(
                    root,
                    enabled=en,
                    provider=getattr(args, "provider", None),
                    model=getattr(args, "model", None),
                    base_url=getattr(args, "base_url", None),
                    key_env=getattr(args, "key_env", None),
                )
                print(f"embeddings saved (enabled={'on' if saved['enabled'] else 'off'}, {saved['provider']}/{saved['model']})")
                return 0
            res = index_embeddings(root, force=bool(getattr(args, "force", False)))
            if getattr(args, "json", False):
                print(_json.dumps(res, indent=2))
            else:
                print(f"embeddings indexed: {res['indexed']} new/updated, {res['skipped']} unchanged (total {res['total']})")
            return 0
        except SemanticError as exc:
            raise SystemExit(str(exc)) from exc
    if args.command == "tracker" and args.sub == "comment":
        import json as _json
        from ctx.tracker import TrackerError, comment_tracker_issue
        try:
            res = comment_tracker_issue(
                root, args.repo, args.issue, args.body, dry_run=bool(getattr(args, "dry_run", False)),
            )
        except TrackerError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(_json.dumps(res, indent=2))
        else:
            mode = "dry-run" if res.get("dry_run") else "posted"
            print(f"tracker comment ({mode}): {res['tracker']} {res['issue_key']}")
        return 0
    if args.command == "upgrade":
        res = factory.upgrade_factories(root, apply=not bool(args.dry_run))
        if args.json:
            import json
            print(json.dumps(res, indent=2))
            return 0
        if res.get("in_place"):
            print("workspace factories/ is already the bundled source checkout; nothing to upgrade.")
            return 0
        mode = "dry-run" if res.get("dry_run") else "applied"
        print(
            f"factory upgrade ({mode}): {len(res['added'])} added, "
            f"{len(res['updated'])} updated, {len(res['unchanged'])} unchanged"
        )
        for path in res["added"]:
            print(f"  + {path}")
        for path in res["updated"]:
            print(f"  ~ {path}")
        return 0
    if args.command == "mcp":
        from ctx import cli_handlers as handlers
        return handlers._handle_mcp(args, root)
    if args.command == "doctor":
        import json as _json
        from ctx import doctor, sarif
        fmt = str(getattr(args, "format", "text") or "text").strip().lower()
        want_json = bool(args.json) or fmt == "json"
        if args.fix:
            result = doctor.fix(
                root, dry_run=args.dry_run,
                drift=bool(getattr(args, "drift", False)),
                repo=(getattr(args, "repo", "") or None),
            )
            if fmt == "sarif":
                rep = result["report"]
                findings = [
                    {"rule": "doctor.error", "severity": "error", "hard": True,
                     "path": item.get("path", "."), "message": item.get("message", "")}
                    for item in rep.get("errors") or []
                ] + [
                    {"rule": "doctor.warning", "severity": "warning",
                     "path": item.get("path", "."), "message": item.get("message", "")}
                    for item in rep.get("warnings") or []
                ] + [
                    {"rule": f"doctor.drift.{item.get('kind', 'drift')}", "severity": "warning",
                     "path": item.get("path", "."), "message": item.get("message", "")}
                    for item in rep.get("drift") or []
                ]
                print(sarif.to_sarif_json("stead-doctor", findings), end="")
            else:
                print(_json.dumps(result, indent=2) if want_json else doctor.render_fix(result))
            return 1 if result["report"]["errors"] else 0
        report = doctor.run(
            root,
            drift=bool(getattr(args, "drift", False)),
            repo=(getattr(args, "repo", "") or None),
        )
        if fmt == "sarif":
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
            print(sarif.to_sarif_json("stead-doctor", findings), end="")
        else:
            print(_json.dumps(report, indent=2) if want_json else doctor.render(report))
        return 1 if report["errors"] else 0
    if args.command == "metrics":
        if getattr(args, "metrics_sub", None) == "mark":
            return cmd_metrics_mark(root, args.record, args.correct == "true",
                                    rule=getattr(args, "rule", ""))
        import json as _json
        from ctx import metrics
        try:
            report = metrics.collect(root, repo=args.repo, since=args.since)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(_json.dumps(report, indent=2) if args.json else metrics.render(report))
        return 0
    if args.command == "task":
        if args.sub == "add":
            return cmd_task_add(root, args.title, args.project, args.status)
        if args.sub == "list":
            return cmd_task_list(root, args.project, args.status, sort=args.sort,
                                 json=args.json)
        if args.sub == "set":
            return cmd_task_set(root, args.id, args.status)
    if args.command == "sync" and args.sub == "github":
        sync_cmd_kw = {"inbound_prs": True} if getattr(args, "inbound_prs", False) else {}
        return cmd_sync_github(root, args.author, args.limit, args.offline, digest=args.digest,
                               repos=args.repo, all_repos=args.all_repos,
                               remember=args.remember, **sync_cmd_kw)
    if args.command == "sync" and args.sub == "gitlab":
        import json as _json
        from ctx import sync as sync_mod
        res = sync_mod.sync_gitlab(root, offline=args.offline, repos=args.repo)
        if getattr(args, "json", False):
            print(_json.dumps(res, indent=2))
        else:
            print(f"gitlab sync: {res['fetched']} fetched ({res['new']} new, {res['updated']} updated)")
        return 0
    if args.command == "sync" and args.sub == "context":
        from ctx import cli_handlers as handlers
        return handlers._handle_sync_context(args, root)
    if args.command == "sync" and args.sub == "tracker":
        from ctx import cli_handlers as handlers
        return handlers._handle_sync_tracker(args, root)
    if args.command == "digest":
        return cmd_digest(root, live=args.live, generate=args.generate)
    if args.command == "status":
        return cmd_status(root, args.project)
    if args.command == "prompt":
        if args.sub == "list":
            return cmd_prompt_list(root, args.factory)
        if args.sub == "promote":
            return cmd_prompt_promote(root, args.factory, args.version)
    if args.command == "ui":
        if getattr(args, "demo", False):
            from ctx.demo import seed_demo
            seed_demo(root)
        from ctx import ui as cockpit
        return cockpit.serve(root, args.host, args.port,
                             open_browser=not args.no_browser, deploy=args.deploy,
                             tls_cert=args.tls_cert, tls_key=args.tls_key)

    from ctx import cli_handlers as handlers
    if args.command == "model":
        from ctx import models
        try:
            if args.sub == "test":
                result = models.test_model(root, prompt=args.prompt,
                                           timeout=max(1, args.timeout))
                print(f"ok: {result['provider']} {result['name']} @ {result['base_url']}")
                print(f"latency: {result['ms']} ms")
                print(f"reply: {result['reply']}")
                return 0
            if args.sub == "bench":
                import json
                from ctx import bench
                if getattr(args, "compare", False):
                    rows = bench.compare_profiles(root)
                    if args.json:
                        print(json.dumps({"comparison": rows}, indent=2))
                    else:
                        if not rows:
                            print("no model benchmark history yet")
                        for r in rows:
                            v = "READY" if r.get("ready") else "NOT READY"
                            print(f"  [{v}] {r.get('role')} · {r.get('profile') or r.get('provider')} "
                                  f"{r.get('model')} ({r.get('passed')}/{r.get('total')}, {r.get('total_ms')} ms)")
                    return 0
                if getattr(args, "history", False):
                    rows = bench.bench_history(root)
                    if args.json:
                        print(json.dumps({"history": rows}, indent=2))
                    else:
                        if not rows:
                            print("no model benchmark history yet")
                        for r in rows:
                            v = "READY" if r.get("ready") else "NOT READY"
                            print(f"  {r.get('timestamp')} [{v}] {r.get('role')} {r.get('model')} "
                                  f"({r.get('passed')}/{r.get('total')})")
                    return 0
                bench_kwargs: dict = {"role": args.role, "timeout": args.timeout}
                if getattr(args, "suite", ""):
                    bench_kwargs["suite"] = args.suite
                result = bench.bench_model(root, **bench_kwargs)
                if args.json:
                    print(json.dumps(result, indent=2))
                else:
                    target = f"{result['provider']} {result['model']}".strip() or "(configured)"
                    print(f"model bench ({result['role']}: {target})")
                    for chk in result["checks"]:
                        mark = "PASS" if chk["passed"] else "FAIL"
                        print(f"  [{mark}] {chk['id']} ({chk['ms']} ms) — {chk['detail']}")
                    verdict = "READY" if result["ready"] else "NOT READY"
                    print(f"verdict: {verdict} ({result['passed']}/{result['total']} passed)")
                return 0 if result["ready"] else 1
            if args.sub == "list":
                result = models.list_models(root)
                print(f"{result['provider']} @ {result['base_url']}")
                for mid in result["models"]:
                    print(f"  {mid}")
                if not result["models"]:
                    print("  (none)")
                return 0
            if args.sub == "set":
                set_kwargs: dict = {
                    "provider": args.provider, "name": args.name,
                    "base_url": args.base_url or "", "api_key": args.key,
                    "api_key_env": args.key_env,
                    "block": "reviewer" if args.review else "model",
                    "input_price": args.input_price,
                    "output_price": args.output_price,
                    "call_timeout": args.call_timeout,
                    "context": getattr(args, "context", None),
                }
                if getattr(args, "max_tokens", None) is not None:
                    set_kwargs["max_tokens"] = args.max_tokens
                if getattr(args, "prompt_caching", None) is not None:
                    set_kwargs["prompt_caching"] = args.prompt_caching
                shown = models.set_model(root, **set_kwargs)
                if args.review:
                    print("reviewer model saved in stead.json (gitignored). "
                          "It falls back to the builder model when unset.")
                    return 0
                print("model saved in stead.json (gitignored). The key was not printed.")
            elif args.sub == "profiles":
                view = models.profiles_view(root)
                for role in models.MODEL_ROLES:
                    print(f"{role}: {view['roles'][role] or '(default)'}")
                for name, p in view["profiles"].items():
                    key = "set" if p["key_set"] else "not set"
                    print(f"profile {name}: {p['provider']} {p['name']} "
                          f"@ {p['base_url'] or '(preset)'} (key {key})")
                if not view["profiles"]:
                    print("(no saved profiles)")
                return 0
            elif args.sub == "add":
                add_kwargs: dict = {
                    "provider": args.provider, "name": args.name,
                    "base_url": args.base_url or "", "api_key": args.key,
                    "api_key_env": args.key_env,
                    "input_price": args.input_price,
                    "output_price": args.output_price,
                    "call_timeout": args.call_timeout,
                    "context": getattr(args, "context", None),
                }
                if getattr(args, "max_tokens", None) is not None:
                    add_kwargs["max_tokens"] = args.max_tokens
                if getattr(args, "prompt_caching", None) is not None:
                    add_kwargs["prompt_caching"] = args.prompt_caching
                models.add_model(root, args.profile, **add_kwargs)
                print(f"profile {args.profile} saved in stead.json (gitignored). "
                      "Bind it with `stead model role <job> <profile>`.")
                return 0
            elif args.sub == "remove":
                models.remove_model(root, args.profile)
                print(f"profile {args.profile} removed")
                return 0
            elif args.sub == "role":
                profile = "" if args.profile == "-" else args.profile
                models.set_role(root, args.role, profile)
                print(f"{args.role} -> {profile or '(default)'}")
                return 0
            else:
                shown = models.public_model(root)
        except models.ModelError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"provider: {shown['provider'] or '(none)'}")
        print(f"model: {shown['name'] or '(none)'}")
        print(f"base_url: {shown['base_url'] or '(none)'}")
        origin_raw = str(shown.get("key_from") or "")
        origin = "environment" if origin_raw == "environment" else ("file" if origin_raw == "file" else "")
        status_text = f"set ({origin})" if bool(shown.get("key_set")) else "not set"
        allowed_chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
        raw_var = str(shown.get("key_env") or "")
        env_var_label = "".join(allowed_chars[allowed_chars.index(ch)] for ch in raw_var if ch in allowed_chars)
        print(f"key: {status_text} via {env_var_label}")
        print(f"call timeout: {shown['call_timeout']}s")
        return 0
    dispatch_table = {
        "repo": handlers._handle_repo,
        "contribution": handlers._handle_contribution,
        "actor": handlers._handle_actor,
        "eval": handlers._handle_eval,
        "context": handlers._handle_context,
        "run": handlers._handle_run,
        "inbox": handlers._handle_inbox,
        "improve": handlers._handle_improve,
        "slop": handlers._handle_slop,
        "spec": handlers._handle_spec,
        "review": handlers._handle_review,
        "test-quality": handlers._handle_test_quality,
        "review-note": handlers._handle_review_note,
        "address": handlers._handle_address,
        "repair": handlers._handle_repair,
        "build": handlers._handle_build,
        "steer": handlers._handle_steer,
        "diff": handlers._handle_diff,
        "schedule": handlers._handle_schedule,
        "gc": handlers._handle_gc,
        "backup": handlers._handle_backup,
        "restore": handlers._handle_restore,
        "factory": handlers._handle_factory,
        "account": handlers._handle_account,
        "audit": handlers._handle_audit,
        "lock": handlers._handle_lock,
        "settings": handlers._handle_settings,
        "delete": handlers._handle_delete,
        "hook": handlers._handle_hook,
        "welcome": handlers._handle_welcome,
        "onboard": handlers._handle_onboard,
        "project": handlers._handle_project,
        "document": handlers._handle_document,
        "meeting": handlers._handle_meeting,
        "show": handlers._handle_show,
        "rename": handlers._handle_rename,
        "wiki": handlers._handle_wiki,
        "pr-triage": handlers._handle_pr_triage,
        "acp": handlers._handle_acp,
        "stack": handlers._handle_stack,
        "integrations": handlers._handle_integrations,
        "otel": handlers._handle_otel,
        "chatops": handlers._handle_chatops,
    }
    handler = dispatch_table.get(args.command)
    if handler is not None:
        return handler(args, root)
    raise SystemExit(f"unhandled command: {args.command}")


_COMPAT_EXPORTS: dict[str, str] = {
    "cmd_contribution_add": "ctx.commands",
    "cmd_contribution_set": "ctx.commands",
    "cmd_repo_add": "ctx.commands",
}


def __getattr__(name: str):
    mod_name = _COMPAT_EXPORTS.get(name)
    if mod_name is not None:
        return getattr(importlib.import_module(mod_name), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_COMPAT_EXPORTS))
