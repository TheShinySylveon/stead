"""Domain command handlers for ``ctx/cli.py``'s ``main()`` dispatch."""

from __future__ import annotations

import importlib
import json
import os
import secrets
import sys
from pathlib import Path

from ctx import db, factory, objects
from ctx.commands import (
    _info,
    _model_timeout,
    _rel,
    cmd_contribution_add,
    cmd_contribution_set,
    cmd_repo_add,
)


def _cli():
    return importlib.import_module("ctx.cli")


def _handle_repo(args, root: Path) -> int:
    if args.sub == "add":
        return cmd_repo_add(root, args.title, args.url, args.kind, args.status,
                            args.default_branch, args.contributing, args.notes)
    if args.sub == "list":
        return _cli().cmd_repo_list(root, args.kind, json=args.json)
    if args.sub == "set":
        from ctx.autonomy import AutonomyError, set_repo
        try:
            extra = {}
            for item in args.set:
                key, _sep, value = item.partition("=")
                key = key.strip()
                if not key or not _sep:
                    raise AutonomyError(f"--set needs KEY=VALUE, got {item!r}")
                raw = value.strip()
                if key == "worktree_setup":
                    extra[key] = raw
                elif raw.lower() in {"true", "false"}:
                    extra[key] = raw.lower() == "true"
                elif "," in raw:
                    extra[key] = [part.strip() for part in raw.split(",") if part.strip()]
                else:
                    extra[key] = raw
            if getattr(args, "detect_checks", False):
                from ctx import safety as _safety
                found_r = objects.find(root, "repo", args.id)
                raw_code = args.path or (found_r[1].get("code_path") if found_r else "") or ""
                if not raw_code:
                    raise AutonomyError("set --path or code_path on the repo before --detect-checks")
                det = _safety.detect_checks(Path(raw_code).expanduser())
                if not det["detected"]:
                    raise AutonomyError(f"could not auto-detect checks: {det['reason']}")
                extra["checks"] = det["command"]
                print(f"detected {det['stack']} checks ({det['reason']}): {det['command']}")
                if det.get("suggested_worktree_setup"):
                    print(f"suggested worktree_setup: {det['suggested_worktree_setup']}")
            policy = set_repo(root, args.id, trigger=args.trigger, reach=args.reach,
                              code_path=args.path, extra=extra)
        except AutonomyError as exc:
            raise SystemExit(str(exc)) from exc
        from ctx.autonomy import universal_label
        raw = policy["ceiling"]
        lbl = universal_label(raw)
        suffix = f" ({raw})" if raw not in lbl else ""
        print(f"{args.id}: trigger {policy['trigger']}, ceiling {lbl}{suffix}")
        if policy.get("detected_url"):
            print(f"detected remote url: {policy['detected_url']}")
        if policy.get("detected_branch"):
            print(f"detected default branch: {policy['detected_branch']}")
        if policy.get("imported_docs"):
            print(f"imported existing repo docs into wiki: {policy['imported_docs']}")
        if policy["ceiling"] == "merge":
            print("merge is explicit on this repo. It is not the install default.")
        from ctx import safety
        found = objects.find(root, "repo", args.id)
        if found is not None:
            meta = found[1]
            raw_code = str(meta.get("code_path") or "").strip()
            if raw_code and Path(raw_code).is_dir():
                for warning in safety.runner_warnings(Path(raw_code), meta):
                    print(f"warning: {warning}")
        print("nothing was pushed, opened, or merged")
        return 0
    raise SystemExit(f"unhandled repo subcommand: {args.sub}")


def _handle_contribution(args, root: Path) -> int:
    if args.sub == "add":
        return cmd_contribution_add(root, args.title, args.repo, args.kind,
                                    args.number, args.url, args.role,
                                    args.state, args.ci, args.review,
                                    args.method,
                                    profile=getattr(args, "profile", "standard"))
    if args.sub == "list":
        return _cli().cmd_contribution_list(root, args.repo, args.kind, args.role, args.state,
                                            json=bool(args.json), count=bool(args.count),
                                            ready=bool(getattr(args, "ready", False)))
    if args.sub == "set":
        return cmd_contribution_set(root, args.id, args.state, args.ci,
                                    args.review, args.role, args.method,
                                    acceptance=args.acceptance,
                                    depends_on=getattr(args, "depends_on", None),
                                    profile=getattr(args, "profile", None))
    if args.sub == "file":
        from ctx.issue_file import IssueFileError, file_issue
        try:
            res = file_issue(root, args.contribution, labels=args.label)
        except IssueFileError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"filed #{res['number']}: {res['url']}")
        return 0
    raise SystemExit(f"unhandled contribution subcommand: {args.sub}")


def _handle_actor(args, root: Path) -> int:
    from ctx.ui import UiError, add_actor
    if args.sub == "add":
        try:
            added = add_actor(root, args.title, args.kind)
        except UiError as exc:
            raise SystemExit(str(exc)) from exc
        _info(f"added {added['id']} [{added['kind']}]")
        return 0
    if args.sub == "use":
        from ctx.actors import ActorError, use
        try:
            chosen = use(root, args.id)
        except ActorError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"writing as {chosen}")
        return 0
    for _path, meta, _body in objects.iter_objects(root, "actor"):
        print(f"{meta.get('id')}  {meta.get('kind', 'human')}  {meta.get('title')}")
    return 0


def _handle_eval(args, root: Path) -> int:
    from ctx import models
    if args.sub == "run":
        checked = models.run_eval_checks(root, args.factory)
        if not checked["ok"]:
            for problem in checked["problems"]:
                print(problem)
            return 1
        gates = checked["spec_gates"]
        tail = (f", spec gates {gates['passed']}/{gates['cases']}"
                if gates["cases"] else "")
        print(f"eval files ok ({checked['cases']} cases{tail})")
        return 0
    if args.sub == "replay":
        from ctx.pipeline_eval import PipelineEvalError, run_pipeline_evals
        try:
            replay_kwargs: dict = {
                "case_id": args.case,
                "live": bool(getattr(args, "live", False)),
                "role": str(getattr(args, "role", "build") or "build"),
            }
            if getattr(args, "mode", "auto") != "auto":
                replay_kwargs["mode"] = args.mode
            report = run_pipeline_evals(root, args.factory, **replay_kwargs)
        except PipelineEvalError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"{report['factory']} pipeline evals: {report['passed']}/{report['total']} passed")
            for c in report["cases"]:
                status = "PASS" if c["passed"] else "FAIL"
                print(f"  [{status}] {c['id']}: checks={'pass' if c['checks_passed'] else 'fail'}, "
                      f"diff={c['diff_lines']}/{c['max_diff_lines']} lines, "
                      f"acceptance={c['human_acceptance']}")
            if report.get("history"):
                print(f"past build-records: {len(report['history'])}")
        return 0 if report["passed"] == report["total"] else 1
    try:
        if args.sub == "status":
            report = models.eval_status(root, args.factory, args.version)
            prev = report.get("previous_version")
            vs = f" vs {prev}" if prev else ""
            print(f"{report['factory']} · {report['version'] or 'no prompt version'}{vs}")
            for case in report["cases"]:
                evidence = (f"{case['passes']}/{case['runs']} passed ({case['pass_rate']:.1%})"
                            if case["runs"] else "no result")
                tail = ""
                if prev and case.get("previous"):
                    p = case["previous"]
                    prev_ev = (f"{p['passes']}/{p['runs']} ({p['pass_rate']:.1%})"
                               if p["runs"] else "no result")
                    tail = f" · vs {prev}: {prev_ev} [{case['outcome'].replace('_', ' ')}]"
                print(f"{case['id']}: {evidence}{tail}")
            return 0
        judged = models.judge(root, args.factory, args.case, args.output,
                              prompt_version=args.prompt_version, runs=args.runs)
    except (models.ModelError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
    print(f"{judged['verdict']}: {judged['reason']}")
    for record in judged.get("results", [judged]):
        print(f"recorded: {record['path']}")
    return 0 if judged["verdict"] == "pass" else 1


def _handle_context(args, root: Path) -> int:
    if args.sub == "bundle":
        from ctx.bundle import BundleError, assemble_bundle
        try:
            res = assemble_bundle(
                root, args.contribution,
                budget=int(args.budget),
                include_private=bool(args.include_private),
            )
        except BundleError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(res["markdown"])
        return 0
    if args.sub == "compact":
        from ctx.events import EventError, compact_quarter
        try:
            comp_kwargs: dict = {
                "dry_run": not bool(args.apply),
                "include_private": bool(args.include_private),
            }
            if getattr(args, "generate", False):
                comp_kwargs["generate"] = True
            res = compact_quarter(root, args.quarter, **comp_kwargs)
        except EventError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            verb = "preview" if res["dry_run"] else "wrote"
            print(f"{verb} {res['path']} ({res['event_count']} event(s))")
            if res["dry_run"]:
                print(res["markdown"])
        return 0
    if args.sub == "hydrate":
        from ctx.stead_publish import SteadPublishError, hydrate_stead_dir
        try:
            res = hydrate_stead_dir(root, getattr(args, "repo", "") or "")
        except SteadPublishError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"hydrated {res['imported_count']} object(s) from .stead/ ({res['skipped']} skipped)")
        return 0
    if args.sub == "search":
        from ctx import graph, search
        repos_arg = getattr(args, "repos", "") or ""
        global_mounts = bool(getattr(args, "global_mounts", False))
        try:
            if repos_arg or global_mounts:
                target_repos = repos_arg or (args.repo or "")
                results = graph.federated_search(
                    root, args.query, repos=target_repos or None, include_mounts=global_mounts,
                )
            else:
                results = search.search(root, args.query, repo=args.repo)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(results, indent=2))
        else:
            print(search.render(results, args.query))
        return 0
    if args.sub == "publish":
        from ctx.stead_publish import SteadPublishError, publish_stead_dir
        try:
            pub_kwargs: dict = {"target_dir": args.target_dir}
            if getattr(args, "dry_run", False):
                pub_kwargs["dry_run"] = True
            res = publish_stead_dir(root, args.repo, **pub_kwargs)
        except SteadPublishError as exc:
            raise SystemExit(str(exc)) from exc
        prefix = "[dry-run] would publish" if res.get("dry_run") else "published"
        print(f"{prefix} .stead/ to {res['dir']} ({res['specs']} specs, {res['docs']} opted-in docs)")
        return 0
    if args.sub == "timeline":
        from ctx import graph
        from ctx.stead_publish import timeline as build_timeline
        repos_arg = getattr(args, "repos", "") or ""
        global_mounts = bool(getattr(args, "global_mounts", False))
        if repos_arg or global_mounts:
            target_repos = repos_arg or (args.repo or "")
            entries = graph.federated_timeline(
                root, since=args.since, repos=target_repos or None, kind=args.kind,
                limit=args.limit, include_mounts=global_mounts,
            )
        else:
            entries = build_timeline(root, since=args.since, repo=args.repo,
                                     kind=args.kind, limit=args.limit)
        if args.json:
            print(json.dumps(entries, indent=2))
        else:
            for item in entries:
                status = f" [{item['status']}]" if item.get("status") else ""
                print(f"{item['when'][:10]:10s}  {item['type']:12s}  {item['title']}{status}  ({item['id']})")
            if not entries:
                print("(no timeline entries)")
        return 0
    if args.sub == "mount":
        from ctx.federation import FederationError, mount_stead
        try:
            res = mount_stead(root, args.repo, args.path)
        except FederationError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"mounted {res['repo']} -> {res['path']}")
        return 0
    if args.sub == "unmount":
        from ctx.federation import FederationError, unmount_stead
        try:
            removed = unmount_stead(root, args.repo)
        except FederationError as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps({"ok": True, "removed": removed, "repo": args.repo}, indent=2))
        elif removed:
            print(f"unmounted {args.repo}")
        else:
            print(f"mount not found: {args.repo}")
        return 0
    if args.sub == "mounts":
        from ctx.federation import list_mounts
        mounts = list_mounts(root)
        if args.json:
            print(json.dumps(mounts, indent=2))
        else:
            for m in mounts:
                kind_lbl = "auto" if m.get("auto") else "mounted"
                state_lbl = "" if m.get("exists") else " (missing)"
                print(f"{m['repo']:24s}  {kind_lbl:7s}  {m['path']}{state_lbl}")
            if not mounts:
                print("(no .stead/ mounts)")
        return 0
    if args.sub == "graph":
        from ctx import graph
        try:
            res = graph.traverse_relations(root, args.id, depth=args.depth)
        except (ValueError, PermissionError) as exc:
            raise SystemExit(str(exc)) from exc
        if args.json:
            print(json.dumps(res, indent=2))
            return 0
        cross = " (cross-repo)" if res["cross_repo"] else ""
        print(f"graph for {res['root_id']} (depth {res['depth']}, {len(res['nodes'])} nodes, "
              f"{len(res['edges'])} edges{cross})")
        for edge in res["edges"]:
            print(f"  {edge['src']} --[{edge['rel_type']}]--> {edge['dst']}")
        return 0
    if args.sub == "bench":
        from ctx.context_bench import ContextBenchError, run_bench
        raw_path = str(getattr(args, "path", "") or "").strip()
        try:
            res = run_bench(root, path=Path(raw_path) if raw_path else None)
        except ContextBenchError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0 if res["passed"] else 1
        print(
            f"context bench: {res['passed_count']}/{res['total']} passed "
            f"(recall={res['recall']:.2f}, leak_free={res['leak_free']}, "
            f"efficiency={res['token_efficiency']:.2f})"
        )
        for c in res.get("cases") or []:
            mark = "PASS" if c["passed"] else "FAIL"
            print(
                f"  [{mark}] {c['id']} ({c['contribution']}) "
                f"recall={c['recall']:.2f} used={c['used_chars']}/{c['budget']}"
            )
            if c.get("missing_include"):
                print(f"         missing: {', '.join(c['missing_include'])}")
            if c.get("leaked_exclude"):
                print(f"         leaked: {', '.join(c['leaked_exclude'])}")
        return 0 if res["passed"] else 1
    raise SystemExit(f"unhandled context subcommand: {args.sub}")


def _handle_run(args, root: Path) -> int:
    if args.sub == "log":
        return _cli().cmd_run_log(root, args.factory, args.task, args.prompt_version,
                                  args.output, args.verdict, args.project, args.mode)
    if args.sub == "file":
        from ctx.deliver import DeliveryError, file_run
        try:
            filed = file_run(root, args.run, args.title)
        except DeliveryError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"filed {filed['id']} -> {_rel(root, filed['path'])}")
        print("local document only. Nothing was posted, pushed, or merged.")
        return 0
    if args.sub == "cancel":
        from ctx.tasks import cancel_persisted_task
        snap = cancel_persisted_task(root, args.id)
        if snap is None:
            raise SystemExit(f"task not found: {args.id}")
        print(f"task {args.id}: {snap['status']}")
        return 0
    if args.sub == "tasks":
        from ctx.tasks import TaskRunner
        items = TaskRunner(root).list()[:max(1, int(getattr(args, "limit", 20)))]
        if getattr(args, "json", False):
            print(json.dumps({"tasks": items}, indent=2))
            return 0
        if not items:
            print("no background tasks recorded")
            return 0
        for item in items:
            m = item.get("metrics") or {}
            extra = []
            if m.get("step") is not None:
                extra.append(f"step={m['step']}/{m.get('max_steps', '?')}")
            if m.get("tokens"):
                extra.append(f"tokens={m['tokens']}")
            if m.get("cost_usd"):
                extra.append(f"cost=${m['cost_usd']:.4f}")
            tail = f" ({', '.join(extra)})" if extra else ""
            print(f"{item['id']}  {item['kind']}  {item['target']}  {item['status']}  {item['elapsed']}s{tail}")
        return 0
    if args.sub == "verdict":
        from ctx.ui import UiError, set_run_verdict
        try:
            updated = set_run_verdict(
                root, args.run, args.verdict, args.note,
                remember=bool(getattr(args, "remember", False)),
            )
        except UiError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"run #{updated['id']}: {updated['verdict']}")
        if updated.get("document_id"):
            print(f"remembered dead-end -> {updated['path']} ({updated['document_id']})")
        return 0
    if args.sub == "show":
        from ctx.ui import UiError, run_detail
        try:
            info = run_detail(root, args.id)
        except UiError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(info, indent=2))
            return 0
        print(f"run #{info['id']}  {info['factory']}  {info['prompt_version']}  [{info['mode']}]  verdict={info['verdict']}")
        print(f"task: {info.get('task_ref') or '(none)'}  created: {info.get('created') or ''}")
        if info.get("note"):
            print(f"note: {info['note']}")
        if info.get("draft"):
            print("\n" + str(info["draft"]).strip())
        return 0
    raise SystemExit(f"unhandled run subcommand: {args.sub}")


def _handle_inbox(args, root: Path) -> int:
    if args.sub == "import":
        from ctx.inbox_import import InboxImportError, import_file
        try:
            written = import_file(root, args.path)
        except InboxImportError as exc:
            raise SystemExit(str(exc)) from exc
        for item in written:
            print(f"inbox {item['name']}")
        print("triage into context/. Nothing was posted.")
        return 0
    if args.sub == "list":
        from ctx.inbox_import import list_notes
        status, rows = list_notes(root)
        if status == "missing":
            print("inbox not found")
            return 0
        if status == "empty":
            print("inbox is empty")
            return 0
        if args.kind:
            rows = [r for r in rows if r["kind"] == args.kind]
        if not rows:
            print(f"no {args.kind} notes")
            return 0
        for row in rows:
            print(f"{row['name']}  {row['kind']}  {row['title']}")
        return 0
    if args.sub in ("capture", "triage", "delete"):
        from ctx.ui import UiError, capture, delete_inbox, triage_inbox
        try:
            if args.sub == "capture":
                res = capture(root, args.title, args.body, source="the CLI", kind=getattr(args, "kind", "note") or "note")
                print(f"captured {res['name']} -> {res['path']}")
            elif args.sub == "triage":
                res = triage_inbox(root, args.name, args.type, args.project, args.title)
                print(f"triaged {args.name} -> {res['id']} ({res.get('type', args.type)})")
            else:
                delete_inbox(root, args.name)
                print(f"deleted inbox/{args.name}")
        except UiError as exc:
            raise SystemExit(str(exc)) from exc
        return 0
    raise SystemExit(f"unhandled inbox subcommand: {args.sub}")


def _handle_improve(args, root: Path) -> int:
    from ctx.writeback import (
        WritebackError,
        accept_improvement,
        edit_improvement,
        list_improvements,
        reject_improvement,
    )
    if args.sub == "list":
        rows = list_improvements(root)
        if not rows:
            print("no proposed improvements")
            return 0
        for row in rows:
            print(f"{row['name']}  [{row['improvement_type']}]  {row['title']}")
        return 0
    try:
        if args.sub == "accept":
            result = accept_improvement(root, args.name)
            print(f"accepted [{result['improvement_type']}]: {result['title']}")
            print(f"applied: {result['path']}")
            return 0
        if args.sub == "edit":
            result = edit_improvement(root, args.name, args.change)
            print(f"updated {result['name']}")
            return 0
        result = reject_improvement(root, args.name, args.reason)
        print(f"rejected {result['name']}")
        return 0
    except WritebackError as exc:
        raise SystemExit(str(exc)) from exc


def _handle_slop(args, root: Path) -> int:
    from ctx import slop

    try:
        if args.sub == "rules":
            res = slop.rules_view(root, repo=getattr(args, "repo", "") or "")
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            print(f"built-in rules ({len(res['builtin'])}):")
            for r in res["builtin"]:
                kind = "hard" if r["hard"] else "advisory"
                exts = ",".join(r["extensions"]) or "*"
                print(f"  {r['id']}  [{kind}]  ({exts})  {r['message']}")
            print(f"\ncustom rules ({len(res['custom'])}) [{res['rules_path']}]:")
            if not res["custom"]:
                print("  (none)")
            for r in res["custom"]:
                kind = "hard" if r["hard"] else "advisory"
                exts = ",".join(r["extensions"]) or "*"
                print(f"  {r['id']}  [{kind}]  ({exts})  {r['pattern']}  — {r['message']}")
            return 0
        if args.sub == "add":
            res = slop.add_rule_from_payload(root, {
                "id": args.id,
                "pattern": args.pattern,
                "message": args.message,
                "extensions": args.ext,
                "advisory": bool(args.advisory),
            })
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            r = res["rule"]
            kind = "hard" if r["hard"] else "advisory"
            print(f"saved {r['id']} [{kind}] -> {res['rules_path']}")
            return 0
        if args.sub == "remove":
            res = slop.remove_rule_by_id(root, args.id)
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            print(f"removed {res['id']} from {res['rules_path']}")
            return 0
        if args.sub in ("check", None):
            contribution = getattr(args, "contribution", "") or ""
            path = getattr(args, "path", "") or ""
            git_diff = getattr(args, "git_diff", "") or ""
            staged = bool(getattr(args, "staged", False))
            selected = sum(bool(x) for x in (contribution, path, git_diff, staged))
            if args.sub is None and selected == 0:
                raise ValueError(
                    "specify a subcommand (check, rules, add, remove) or "
                    "--diff / --staged / --path / --contribution"
                )
            if selected > 1:
                raise ValueError("specify only one of --contribution, --path, --diff, or --staged")
            res = slop.check_target(
                root,
                contribution=contribution,
                path=path,
                git_diff=git_diff,
                staged=staged,
                allow_arbitrary_path=True,
            )
            fmt = str(getattr(args, "format", "text") or "text").strip().lower()
            if fmt == "sarif":
                from ctx import sarif
                print(sarif.to_sarif_json("stead-slop", res["findings"]), end="")
                return 0 if res["ok"] else 1
            if getattr(args, "json", False) or fmt == "json":
                print(json.dumps(res, indent=2))
                return 0 if res["ok"] else 1
            findings = res["findings"]
            if getattr(args, "github_annotations", False):
                ann = slop.format_github_annotations(findings)
                if ann:
                    print(ann)
                return 0 if res["ok"] else 1
            if not findings:
                print(f"clean ({res['mode']})")
                return 0
            for f in findings:
                kind = "hard" if f["hard"] else "advisory"
                print(f"  [{kind}] {f['path']} {f['rule']} ({f['count']}x): {f['message']}")
            return 0 if res["ok"] else 1
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    raise SystemExit(f"unhandled slop subcommand: {args.sub}")


def _handle_spec(args, root: Path) -> int:
    if args.sub == "acceptance":
        from ctx.spec import SpecError, run_acceptance
        try:
            res = run_acceptance(root, args.contribution,
                                 code_path=Path(args.path) if args.path else None)
        except SpecError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0 if res["ok"] else 1
        print(f"acceptance ({res['mode']}): {'pass' if res['ok'] else 'fail'} — {res['command']}")
        if res.get("proof"):
            p = res["proof"]
            print(f"proof: {'verified' if p.get('ok') else 'failed'} "
                  f"(sha={p.get('command_sha')}, {p.get('duration_ms')}ms)")
        if res["output"]:
            print(res["output"].rstrip())
        return 0 if res["ok"] else 1
    if args.sub == "reject":
        from ctx.spec import SpecError, reject
        try:
            rejected = reject(root, args.contribution, args.reason)
        except SpecError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(rejected, indent=2))
            return 0
        print(f"rejected {rejected['contribution']}")
        print(f"dead-end memory -> {rejected['path']} ({rejected['document_id']})")
        return 0
    if args.sub == "split":
        from ctx.spec_split import split_spec_into_slices
        try:
            res = split_spec_into_slices(
                root,
                args.contribution,
                max_slices=args.max_slices,
                deterministic=bool(args.deterministic),
                dag=bool(getattr(args, "dag", False)),
                stack=bool(getattr(args, "stack", False)),
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0
        print(f"split {res['parent']} into {len(res['slices'])} slice(s):")
        for item in res["slices"]:
            deps = f" (depends_on: {', '.join(item['depends_on'])})" if item.get("depends_on") else ""
            base = f" [base_slice: {item['base_slice']}]" if item.get("base_slice") else ""
            print(f"  - {item['id']}: {item['title']}{deps}{base}")
        return 0
    if args.sub == "approve":
        from ctx.spec import SpecError, approve, source_changed_note
        found = objects.find(root, "contribution", args.contribution)
        if found is not None:
            print("--- approving this body ---")
            print(found[2].strip())
            print("----------------------------")
            note = source_changed_note(root, found[1])
            if note:
                print(note)
        try:
            approved = approve(root, args.contribution)
        except SpecError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"approved {approved['id']}")
        print(f"spec sha256: {approved['sha']}")
        print("any change to the body needs re-approval before a build")
        if getattr(args, "build", False):
            import types
            build_args = types.SimpleNamespace(
                contribution=approved["id"],
                publish=bool(getattr(args, "publish", False)),
                merge=bool(getattr(args, "merge", False)),
                resume=bool(getattr(args, "resume", False)),
                retry=bool(getattr(args, "retry", False)),
                wait=bool(getattr(args, "wait", False)),
                wait_minutes=int(getattr(args, "wait_minutes", 30) or 30),
                repair_rounds=int(getattr(args, "repair_rounds", 2) if getattr(args, "repair_rounds", None) is not None else 2),
                steps=int(getattr(args, "steps", 300) or 300),
                max_minutes=int(getattr(args, "max_minutes", 240) or 240),
                max_tokens=getattr(args, "max_tokens", None),
                max_cost=getattr(args, "max_cost", None),
                include_proof=bool(getattr(args, "include_proof", False)),
            )
            return _handle_build(build_args, root)
        return 0
    if args.sub == "draft":
        from ctx.models import ModelError
        from ctx.spec import SpecError, auto_draft, draft_spec
        if args.all:
            report = auto_draft(root)
            for id_ in report["drafted"]:
                print(f"drafted {id_}")
            for skip in report["skipped"]:
                print(f"skipped {skip['id']}: {skip['reason']}")
            print(f"{len(report['drafted'])} drafted, {len(report['skipped'])} skipped")
            print("never approves. Review and approve each with: "
                  "python -m stead spec approve --contribution ID")
            return 0
        if not args.contribution:
            raise SystemExit("spec draft needs --contribution ID or --all")
        try:
            drafted = draft_spec(root, args.contribution, redraft=args.redraft,
                                 profile=getattr(args, "profile", None))
        except (SpecError, ModelError) as exc:
            raise SystemExit(str(exc)) from exc
        except TimeoutError as exc:
            raise _model_timeout(root, "spec draft") from exc
        print(f"drafted {drafted['id']} -> {drafted['path']}")
        print(f"from {drafted['drafted_from']} (the source issue body is untouched)")
        for warning in drafted.get("warnings") or []:
            print(f"warning: {warning}. Fix the plan before approving.")
        print(f"review and approve it with: python -m stead spec approve "
              f"--contribution {drafted['id']}")
        return 0
    raise SystemExit(f"unhandled spec subcommand: {args.sub}")


def _handle_review(args, root: Path) -> int:
    from ctx.models import ModelError
    from ctx.review import ReviewError, review as run_review
    try:
        result = run_review(root, args.contribution,
                            require_independent=bool(args.require_independent),
                            walkthrough=bool(getattr(args, "walkthrough", True)))
    except (ReviewError, ModelError) as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return 0 if result["verdict"] == "approve" else 1
    print(f"verdict: {result['verdict']}")
    print(f"reason: {result['reason'] or '(none given)'}")
    if result.get("static_findings"):
        print(f"static findings: {len(result['static_findings'])}")
        for f in result["static_findings"]:
            print(f"  - [{f.get('severity')}] {f.get('rule')}: {f.get('detail')}")
    if result.get("criteria"):
        met = sum(1 for c in result["criteria"] if c.get("status") == "met")
        print(f"criteria: {met}/{len(result['criteria'])} met")
        for c in result["criteria"]:
            mark = "x" if c.get("status") == "met" else " "
            ev = f" ({c['evidence']})" if c.get("evidence") else ""
            print(f"  - [{mark}] {c.get('criterion')}{ev}")
    if result.get("walkthrough"):
        print("walkthrough:")
        for step in result["walkthrough"]:
            files_s = ", ".join(step.get("files") or [])
            print(f"  - [{step.get('layer')} | {step.get('risk')}] {step.get('title')} — {files_s}")
            if step.get("summary"):
                print(f"    {step['summary']}")
    if result.get("proof"):
        p = result["proof"]
        print(f"proof: {'verified' if p.get('ok') else 'failed'} "
              f"(sha={p.get('command_sha')}, {p.get('duration_ms')}ms)")
    if result.get("same_model"):
        print("note: reviewer ran on the same model as builder (`stead model set --review` for an independent model)")
    if result.get("record"):
        print(f"record: {result['record']['path']}")
    return 0 if result["verdict"] == "approve" else 1


def _handle_test_quality(args, root: Path) -> int:
    from ctx.test_quality import TestQualityError, format_findings, inspect_target
    try:
        result = inspect_target(
            root,
            path=getattr(args, "path", "") or "",
            contribution=getattr(args, "contribution", "") or "",
        )
    except TestQualityError as exc:
        raise SystemExit(str(exc)) from exc
    fmt = str(getattr(args, "format", "text") or "text").strip().lower()
    if fmt == "sarif":
        from ctx import sarif
        print(sarif.to_sarif_json("stead-test-quality", result["findings"]), end="")
        return 0 if result["ok"] else 1
    if getattr(args, "json", False) or fmt == "json":
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    target = result.get("path") or result.get("contribution") or ""
    if result["ok"]:
        print(f"test-quality: ok ({target})")
        return 0
    print(f"test-quality: {len(result['findings'])} finding(s) in {target}:")
    print(format_findings(result["findings"]))
    return 1


def _handle_repair(args, root: Path) -> int:
    from ctx.agent import BuildError
    from ctx.models import ModelError
    from ctx.repair import RepairError, repair_ci
    raw_retries = getattr(args, "flaky_retries", 1)
    flaky_retries = max(0, int(1 if raw_retries is None else raw_retries))
    try:
        result = repair_ci(
            root, args.contribution, push=not args.no_push,
            flaky_retries=flaky_retries,
            progress=lambda line: print(line, file=sys.stderr, flush=True),
        )
    except (RepairError, BuildError, ModelError) as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return 0
    if not result.get("repaired"):
        if result.get("flaky_quarantined"):
            print(f"flaky CI quarantined for {result['contribution']} on {result['branch']}: "
                  f"{result.get('message') or 'passed on retry without model repair'}")
        else:
            print(result.get("message") or "no failing CI checks found")
        return 0
    print(f"repaired {result['contribution']} on {result['branch']} "
          f"(failed checks: {', '.join(result.get('failed_checks') or [])})")
    return 0


def _handle_review_note(args, root: Path) -> int:
    from ctx.local_review import LocalReviewError, add_note, clear_notes, list_notes
    try:
        if args.sub == "add":
            note = add_note(
                root,
                args.contribution,
                path=args.path,
                line=args.line,
                body=args.body,
            )
            if getattr(args, "json", False):
                print(json.dumps(note, indent=2))
            else:
                print(f"added note {note['id']} on {note['path']}:{note['line']}")
            return 0
        if args.sub == "list":
            notes = list_notes(
                root,
                args.contribution,
                unresolved_only=bool(getattr(args, "unresolved", False)),
            )
            if getattr(args, "json", False):
                print(json.dumps(notes, indent=2))
                return 0
            if not notes:
                print("no local review notes")
                return 0
            for n in notes:
                status = "resolved" if n.get("resolved") else "open"
                commit_sfx = f" in {str(n['resolved_commit'])[:12]}" if n.get("resolved_commit") else ""
                print(f"{n['id']}  [{status}{commit_sfx}]  {n['path']}:{n['line']}  {n['body']}")
            return 0
        if args.sub == "clear":
            removed = clear_notes(
                root,
                args.contribution,
                note_id=getattr(args, "note_id", None),
            )
            if getattr(args, "json", False):
                print(json.dumps({"ok": True, "removed": removed}, indent=2))
            else:
                print(f"cleared {removed} local review note(s)")
            return 0
    except LocalReviewError as exc:
        raise SystemExit(str(exc)) from exc
    raise SystemExit(f"unhandled review-note subcommand: {args.sub}")


def _handle_address(args, root: Path) -> int:
    from ctx.agent import BuildError, address_review
    from ctx.models import ModelError
    local = bool(getattr(args, "local", False))
    push = False if local else (not args.no_push)
    try:
        result = address_review(root, args.contribution, push=push, local=local,
                                progress=lambda line: print(line, file=sys.stderr, flush=True))
    except (BuildError, ModelError) as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return 0
    addressed = result.get("addressed_comments") or []
    resolved = int(result.get("resolved") or 0)
    print(f"committed {result['commit'][:12]} on {result['branch']}"
          + (" and pushed" if result["pushed"] else " (not pushed)"))
    unit = "note" if local else "thread"
    print(f"addressed: {len(addressed)} comment{'s' if len(addressed) != 1 else ''}, "
          f"resolved: {resolved} {unit}{'s' if resolved != 1 else ''}")
    print(f"files: {', '.join(result['files']) or '(none)'}")
    if result.get("pr_url"):
        print(f"pr: {result['pr_url']}")
    elif local:
        print("mode: local pre-PR review notes")
    for item in addressed:
        loc = item.get("path") or "(general)"
        if item.get("line"):
            loc = f"{loc}:{item['line']}"
        summary = item.get("summary") or ""
        print(f"  - {loc}" + (f": {summary}" if summary else ""))
    return 0


def _handle_build(args, root: Path) -> int:
    from ctx.agent import (
        BUILD_TIMEOUT_FALLBACK,
        BuildError,
        BuildModelTimeout,
        build as run_build,
        failure_hint,
    )
    from ctx.autonomy import repo_auto_publish
    from ctx.models import ModelError
    do_publish = bool(args.publish) or repo_auto_publish(root, args.contribution)
    try:
        result = run_build(root, args.contribution, publish=do_publish,
                           merge=args.merge, resume=args.resume, retry=args.retry,
                           wait=args.wait,
                           wait_minutes=max(1, args.wait_minutes),
                           repair_rounds=max(0, args.repair_rounds),
                           max_steps=max(1, args.steps),
                           max_minutes=max(1, args.max_minutes),
                           max_tokens=args.max_tokens, max_cost=args.max_cost,
                           include_proof=bool(getattr(args, "include_proof", False)),
                           steer_note=str(getattr(args, "steer", "") or ""),
                           progress=lambda line: print(line, file=sys.stderr, flush=True))
    except BuildError as exc:
        reason = getattr(exc, "reason", "build") or "build"
        msg = str(exc)
        if not isinstance(exc, BuildModelTimeout) and reason != "precondition":
            hint = failure_hint(reason, args.contribution)
            if hint and hint not in msg:
                msg = f"{msg}\nHint: {hint}"
        raise SystemExit(msg) from exc
    except ModelError as exc:
        raise SystemExit(str(exc)) from exc
    except TimeoutError:
        raise SystemExit(BUILD_TIMEOUT_FALLBACK) from None
    print(f"plan: {result['plan']}")
    print(f"files: {', '.join(result['files'])}")
    print(f"branch: {result['branch']}  commit: {result['commit'][:12]}")
    if result.get("reach") == "ghost":
        print("checks: not run (ghost is purely spec, docs, and a code plan)")
        print(f"plan and docs: {result.get('run_dir', '')} (for approval)")
    elif result["checks"]:
        print(f"checks: passed ({result['checks']})")
    else:
        print("checks: none configured on the repo")
    if result["published"]:
        print(f"opened {result['pr_url']}")
        if result.get("comment"):
            if result["comment"].get("skipped"):
                print(f"issue comment skipped: {result['comment'].get('reason')}")
            else:
                print(f"commented on the issue: {result['comment'].get('url')}")
        if result.get("comment_error"):
            print(f"warning: issue comment failed: {result['comment_error']}")
        if result.get("merged"):
            print(f"merged {result['merged_url']}")
        elif args.merge:
            print("merge did not run. The checks may be pending or the repo moved.")
    elif result.get("reach") == "ghost":
        print("ghost run: no code was applied and nothing was pushed. "
              "Review the plan and docs, then raise the repo reach to build.")
    else:
        print("not pushed. Run with --publish, or:")
        print(f"  python -m stead factory publish --contribution {args.contribution}")
    if result.get("deleted"):
        print(f"deleted: {', '.join(result['deleted'])}")
    return 0


def _handle_steer(args, root: Path) -> int:
    from ctx.agent import (
        BUILD_TIMEOUT_FALLBACK,
        BuildError,
        BuildModelTimeout,
        build as run_build,
        failure_hint,
    )
    from ctx.models import ModelError
    from ctx.steer import SteerError, list_steers, queue_steer, steer_summary
    if getattr(args, "status", False):
        try:
            items = list_steers(root, args.contribution)
            summary = steer_summary(root, args.contribution) or {
                "contribution": args.contribution,
                "total": 0,
                "pending_count": 0,
                "consumed_count": 0,
                "latest": None,
            }
        except SteerError as exc:
            raise SystemExit(str(exc)) from exc
        payload = {"ok": True, **summary, "steers": items}
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2))
            return 0
        if not items:
            print(f"no steering notes for {args.contribution}")
            return 0
        print(f"steer receipts for {summary['contribution']}: {summary['pending_count']} queued, {summary['consumed_count']} applied")
        for item in items:
            state_lbl = (f"applied (step {item['consumed_step']})" if item.get("consumed_step") is not None else "applied") if item.get("consumed") else "queued"
            print(f"  [{state_lbl}] {item.get('id', '')} — {item.get('note', '')}")
        return 0
    if not str(getattr(args, "note", "") or "").strip():
        raise SystemExit("--note is required unless --status is passed")
    try:
        res = queue_steer(root, args.contribution, args.note)
    except SteerError as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "resume", False):
        try:
            build_res = run_build(
                root, res["contribution"], resume=True,
                progress=lambda line: print(line, file=sys.stderr, flush=True),
            )
        except BuildError as exc:
            reason = getattr(exc, "reason", "build") or "build"
            msg = str(exc)
            if not isinstance(exc, BuildModelTimeout) and reason != "precondition":
                hint = failure_hint(reason, res["contribution"])
                if hint and hint not in msg:
                    msg = f"{msg}\nHint: {hint}"
            raise SystemExit(msg) from exc
        except ModelError as exc:
            raise SystemExit(str(exc)) from exc
        except TimeoutError:
            raise SystemExit(BUILD_TIMEOUT_FALLBACK) from None
        res["resumed"] = True
        res["build"] = build_res
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0
    print(f"queued steer {res['steer_id']} for {res['contribution']} "
          f"(sha256 {res['note_sha'][:12]}, pending={res['pending_count']})")
    if res.get("build"):
        b = res["build"]
        print(f"resumed build on {b.get('branch')} ({str(b.get('commit') or '')[:12]})")
    return 0


def _handle_diff(args, root: Path) -> int:
    from ctx.agent import BuildError, build_diff
    file_path = getattr(args, "file_path", "") or None
    try:
        res = build_diff(root, args.contribution, file_path=file_path)
    except BuildError as exc:
        raise SystemExit(str(exc)) from exc
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"branch: {res['branch']} (base: {res['base']})")
    if res.get("file"):
        print(f"file: {res['file']}")
    if res["stat"]:
        print(res["stat"])
    else:
        print("(no committed changes ahead of base)")
    if not args.stat and res["diff"]:
        print()
        print(res["diff"].rstrip("\n"))
        if res["truncated"]:
            print("\n(diff truncated)")
    if getattr(args, "notes", False):
        notes = res.get("local_notes") or []
        print(f"\nlocal review notes ({len(notes)}):")
        if not notes:
            print("  (none)")
        for n in notes:
            status = "resolved" if n.get("resolved") else "open"
            commit_sfx = f" in {str(n['resolved_commit'])[:12]}" if n.get("resolved_commit") else ""
            print(f"  - [{n.get('id')}] {n.get('path')}:{n.get('line')} ({status}{commit_sfx}) — {n.get('body')}")
    return 0


def _handle_schedule(args, root: Path) -> int:
    from ctx.schedule import (
        ScheduleError,
        install,
        install_monitor,
        job_status,
        monitor_show,
        record_job_run,
        show,
        uninstall,
    )
    if args.sub == "uninstall" or (args.sub is None and getattr(args, "uninstall", False)):
        job = getattr(args, "job", "all") or "all"
        try:
            res = uninstall(root, job=job)
        except ScheduleError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0
        if res["removed"]:
            print(f"uninstalled {', '.join(res['removed'])} ({res['platform']})")
        else:
            print(f"no installed {job} schedules found ({res['platform']})")
        return 0
    if args.sub is None:
        raise SystemExit("specify a subcommand (show, install, uninstall, status, record) or --uninstall")
    if args.sub == "record":
        ok = bool(getattr(args, "ok", False)) and not bool(getattr(args, "failed", False))
        try:
            record_job_run(
                root, args.job, ok=ok,
                summary=str(getattr(args, "summary", "") or ""),
                error=str(getattr(args, "error", "") or ""),
            )
        except ScheduleError as exc:
            raise SystemExit(str(exc)) from exc
        return 0
    if args.sub == "status":
        status = job_status(root, limit=getattr(args, "limit", 20))
        if getattr(args, "json", False):
            print(json.dumps(status, indent=2))
            return 0
        state_word = "healthy" if status["healthy"] else "unhealthy"
        print(f"scheduled jobs: {state_word}")
        for name, info in status["jobs"].items():
            if not info["total_runs"]:
                print(f"  {name}: no runs recorded yet")
            else:
                outcome = "ok" if info["last_ok"] else f"FAILED (consecutive={info['consecutive_failures']})"
                extra = f" — {info['last_error']}" if info["last_error"] and not info["last_ok"] else ""
                print(f"  {name}: {outcome} · last={info['last_run']} · runs={info['total_runs']}{extra}")
        return 0
    interval = getattr(args, "interval", None)
    # The monitor cadence is sync + watch by definition; --watch only adds
    # the build to the weekly job.
    watch = args.watch or bool(interval)
    if args.sub == "show":
        if interval:
            print(monitor_show(root, interval=interval,
                               watch=watch, merge=args.merge))
        else:
            print(show(root, args.project, watch=watch, merge=args.merge))
        return 0
    try:
        if interval:
            name = install_monitor(root, interval=interval,
                                   watch=watch, merge=args.merge)
        else:
            name = install(root, project=args.project, watch=watch,
                           merge=args.merge)
    except ScheduleError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"installed {name}")
    if interval:
        print("Monitor cadence. Read-only sync + watched build. Nothing merges "
              "unless the repo says reach: merge.")
    else:
        print("Friday 16:00. Read-only sync, local drafts. Nothing is posted.")
    return 0


def _handle_gc(args, root: Path) -> int:
    from ctx.gc import GcError, collect_runs
    dry_run = not bool(getattr(args, "apply", False))
    prune_orphans = not bool(getattr(args, "no_orphans", False))
    try:
        result = collect_runs(
            root,
            older_than_days=int(getattr(args, "older_than", 30)),
            keep_last=int(getattr(args, "keep_last", 20)),
            factory=str(getattr(args, "factory", "") or ""),
            prune_orphans=prune_orphans,
            dry_run=dry_run,
        )
    except GcError as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return 0
    verb = "would prune" if dry_run else "pruned"
    kb = result["bytes_reclaimed"] / 1024.0
    orphan_note = (
        f" [{result['orphans_pruned']} orphaned sidecar(s)]"
        if result.get("orphans_pruned")
        else ""
    )
    print(f"{verb} {result['pruned_count']} run artifact(s){orphan_note} ({kb:.1f} KiB); "
          f"kept {result['kept_count']} (older_than={result['older_than_days']}d, "
          f"keep_last={result['keep_last']})")
    if dry_run and result["pruned_count"]:
        print("Run again with --apply to delete.")
    return 0


def _handle_backup(args, root: Path) -> int:
    from ctx.backup import BackupError, create_backup
    out_raw = str(getattr(args, "out", "") or "").strip()
    encrypt = bool(getattr(args, "encrypt", False))
    passphrase = ""
    if encrypt:
        env_name = str(getattr(args, "passphrase_env", "STEAD_BACKUP_PASSPHRASE") or "STEAD_BACKUP_PASSPHRASE").strip()
        passphrase = os.environ.get(env_name, "")
        if not passphrase:
            raise SystemExit(
                f"--encrypt requires environment variable {env_name} to hold a non-empty passphrase"
            )
    try:
        result = create_backup(
            root,
            out_path=Path(out_raw) if out_raw else None,
            include_private=not bool(getattr(args, "no_private", False)),
            passphrase=passphrase,
            include_private_config=bool(getattr(args, "include_private_config", False)),
        )
    except BackupError as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return 0
    kb = result["bytes"] / 1024.0
    enc_tag = " [encrypted]" if result.get("encrypted") else ""
    print(f"backup created: {result['path']}{enc_tag} ({result['file_count']} file(s), {kb:.1f} KiB)")
    return 0


def _handle_restore(args, root: Path) -> int:
    from ctx.backup import BackupError, restore_backup
    env_name = str(getattr(args, "passphrase_env", "STEAD_BACKUP_PASSPHRASE") or "STEAD_BACKUP_PASSPHRASE").strip()
    passphrase = os.environ.get(env_name, "")
    try:
        result = restore_backup(
            root,
            Path(str(args.archive)),
            force=bool(getattr(args, "force", False)),
            passphrase=passphrase,
            include_private_config=bool(getattr(args, "include_private_config", False)),
        )
    except BackupError as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
        return 0
    enc_tag = " [decrypted]" if result.get("encrypted") else ""
    print(f"restored {result['restored_files']} file(s){enc_tag} into {result['root']} "
          f"(db integrity: {'ok' if result['db_integrity'] else 'rebuilt'})")
    return 0


def _handle_factory(args, root: Path) -> int:
    if args.sub == "run":
        return _cli().cmd_factory_run(root, args.factory, args.project, live=args.live,
                                      contribution=args.contribution, generate=args.generate,
                                      reach=args.reach, repo=getattr(args, "repo", None))
    if args.sub == "new":
        from ctx.scaffold import ScaffoldError, scaffold
        try:
            folder = scaffold(
                root,
                args.name,
                args.title,
                input_kind=getattr(args, "input", "project"),
                template=getattr(args, "template", ""),
            )
        except ScaffoldError as exc:
            raise SystemExit(str(exc)) from exc
        db.index_new_factory(root, folder.name)
        print(f"scaffolded {folder.relative_to(root).as_posix()} (index updated)")
        return 0
    if args.sub == "delete":
        from ctx.scaffold import ScaffoldError, delete_factory
        try:
            removed = delete_factory(root, args.name, force=args.force)
        except ScaffoldError as exc:
            raise SystemExit(str(exc)) from exc
        db.forget_factory(root, removed["name"])
        print(f"deleted factory {removed['name']} (index updated)")
        return 0
    if args.sub == "publish":
        from ctx.publish import PublishError, publish
        try:
            opened = publish(root, args.contribution,
                             include_proof=bool(getattr(args, "include_proof", False)))
        except PublishError as exc:
            raise SystemExit(str(exc)) from exc
        from ctx import writeback
        writeback.mark_published(root, opened["repo"], opened["branch"], opened["url"])
        print(f"opened {opened['url']}")
        print(f"branch {opened['branch']} -> {opened['base']} [{opened['reach']}]")
        print("not merged. A person reviews.")
        return 0
    if args.sub == "merge":
        from ctx.merge import MergeError, merge
        try:
            opened = merge(root, args.contribution,
                           cleanup=bool(getattr(args, "cleanup", False)))
        except MergeError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"merged {opened['url']}")
        print(f"branch {opened['branch']} -> {opened['base']}")
        if opened.get("cleaned_branch"):
            print(f"deleted local branch {opened['cleaned_branch']}")
        print("branch protection was not bypassed.")
        return 0
    if args.sub == "comment":
        from ctx.comment import CommentError, comment
        from ctx import writeback
        pr_url = args.pr_url or writeback.contribution_pr_url(root, args.contribution)
        if not pr_url:
            raise SystemExit("no pull request URL to link; publish first or pass --pr-url")
        try:
            result = comment(root, args.contribution, pr_url)
        except CommentError as exc:
            raise SystemExit(str(exc)) from exc
        writeback.mark_commented(root, args.contribution)
        if result.get("skipped"):
            print(f"skipped: {result.get('reason')}")
            return 0
        verb = "updated" if result.get("updated") else "created"
        print(f"{verb} {result['url']}")
        return 0
    if args.sub == "watch":
        report = factory.watch_specs(root, build=args.build,
                                     publish=args.publish, merge=args.merge,
                                     workers=int(getattr(args, "workers", 1) or 1))
        if report.get("stopped"):
            print(f"stopped: {report.get('reason')}")
            return 0
        if not report["ran"] and not report["skipped"]:
            print("no watched feature specs. Set a repo to --trigger watch,")
            print("and tag an open authored issue feature-spec.")
            return 0
        for item in report["ran"]:
            if item.get("remote") == "built":
                state = "merged" if item.get("merged") else ("published" if item.get("published") else "committed")
                print(f"built {item['id']} on {item.get('branch')} [{state}]")
                continue
            print(f"assembled {item['id']} reach {item['reach']} -> {item['run_dir']}")
            if item.get("remote") == "not-implemented":
                print("  assembled only. To open a pull request from an isolated branch:")
                print(f"  python -m stead factory publish --contribution {item['id']}")
        for item in report["skipped"]:
            print(f"skipped {item['id']}: {item['reason']}")
        return 0
    if args.sub in ("stop", "start"):
        from ctx import safety
        state = safety.set_stopped(root, args.sub == "stop")
        if state["stopped"]:
            print("stopped. Builds and watched runs halt between steps.")
            print("existing processes finish their current step. Run "
                  "`python -m stead factory start` to resume.")
        else:
            print("started. Builds and watched runs may run again.")
        return 0
    if args.sub == "defaults":
        from ctx.autonomy import AutonomyError, factory_defaults, set_defaults
        try:
            if (args.trigger or args.reach or args.max_builds_per_day is not None
                    or args.build_minutes is not None
                    or args.max_tokens_per_build is not None
                    or args.max_cost_per_build is not None
                    or args.max_spend_per_day is not None
                    or args.max_spend_per_month is not None):
                shown = set_defaults(
                    root, trigger=args.trigger, reach=args.reach,
                    max_builds_per_day=args.max_builds_per_day,
                    build_minutes=args.build_minutes,
                    max_tokens_per_build=args.max_tokens_per_build,
                    max_cost_per_build_usd=args.max_cost_per_build,
                    max_spend_per_day_usd=args.max_spend_per_day,
                    max_spend_per_month_usd=args.max_spend_per_month)
                print("install default saved in stead.json (gitignored)")
            else:
                shown = factory_defaults(root)
        except AutonomyError as exc:
            raise SystemExit(str(exc)) from exc
        from ctx import spend as spend_ledger
        summary = spend_ledger.summarize_spend(root)
        print(f"trigger: {shown['trigger']}")
        from ctx.autonomy import universal_label
        raw = shown["reach"]
        lbl = universal_label(raw)
        suffix = f" ({raw})" if raw not in lbl else ""
        print(f"autonomy: {lbl}{suffix}")
        print(f"max builds per day: {shown['max_builds_per_day']}")
        print(f"minutes per build: {shown['build_minutes']}")
        print(f"tokens per build: {shown['max_tokens_per_build'] or 'off'}")
        print(f"cost per build (USD): {shown['max_cost_per_build_usd'] or 'off'}")
        print(f"max spend per day (USD): {shown['max_spend_per_day_usd'] or 'off'} "
              f"(today: ${summary['day_usd']:.4f})")
        print(f"max spend per month (USD): {shown['max_spend_per_month_usd'] or 'off'} "
              f"(this month: ${summary['month_usd']:.4f})")
        print("merge is not an install default. Set it on the repo.")
        return 0
    raise SystemExit(f"unhandled factory subcommand: {args.sub}")


def _handle_account(args, root: Path) -> int:
    import getpass
    from ctx import sessions as session_store
    from ctx.accounts import (
        AccountError, add, change_password, delete, public_list, reset,
        set_allowed_repos, set_disabled, set_role,
    )
    try:
        if args.sub == "add":
            if args.password:
                add(root, args.name, args.actor, args.password, role=args.role)
                print(f"account {args.name.strip().lower()} -> {args.actor} ({args.role})")
                print("password was not printed.")
            else:
                one_time = secrets.token_urlsafe(18)
                add(root, args.name, args.actor, one_time, role=args.role)
                print(f"account {args.name.strip().lower()} -> {args.actor} ({args.role})")
                print(f"initial one-time code, shown once: {one_time}")
            print("stored as a hash in private/accounts.json")
            return 0
        if args.sub == "reset":
            shown = reset(root, args.name)
            session_store.revoke_account_sessions(root, args.name)
            print(f"password for {args.name.strip().lower()}, shown once: {shown}")
            return 0
        if args.sub == "role":
            updated = set_role(root, args.name, args.role)
            session_store.revoke_account_sessions(root, updated["name"])
            print(f"account {updated['name']} role set to {updated['role']}")
            return 0
        if args.sub == "delete":
            removed = delete(root, args.name)
            revoked = session_store.revoke_account_sessions(root, removed["name"])
            print(f"account {removed['name']} deleted (revoked {revoked} session(s))")
            return 0
        if args.sub == "disable":
            disabled = not bool(args.enable)
            updated = set_disabled(root, args.name, disabled)
            revoked = session_store.revoke_account_sessions(root, updated["name"]) if disabled else 0
            state_lbl = "disabled" if disabled else "enabled"
            extra = f" (revoked {revoked} session(s))" if disabled else ""
            print(f"account {updated['name']} {state_lbl}{extra}")
            return 0
        if args.sub == "password":
            cur_pw = args.current or getpass.getpass("Current password: ")
            new_pw = args.new_password or getpass.getpass("New password (min 12 chars): ")
            acct_name = args.name.strip().lower()
            change_password(root, acct_name, cur_pw, new_pw)
            session_store.revoke_account_sessions(root, acct_name)
            print(f"password updated for {acct_name}")
            return 0
        if args.sub == "sessions":
            if args.revoke_all:
                revoked = session_store.revoke_all_sessions(root)
                if args.json:
                    print(json.dumps({"ok": True, "revoked": revoked, "scope": "all"}))
                else:
                    print(f"revoked {revoked} session(s)")
                return 0
            if args.revoke:
                revoked = session_store.revoke_session_id(root, args.revoke)
                if args.json:
                    print(json.dumps({"ok": True, "revoked": revoked, "scope": "session"}))
                else:
                    print(f"revoked {revoked} session(s)")
                return 0
            if args.name and not args.json:
                rows = session_store.list_sessions(root, account_name=args.name)
            else:
                rows = session_store.list_sessions(root, account_name=args.name)
            if args.json:
                print(json.dumps(rows, indent=2))
                return 0
            if not rows:
                print("no active sessions")
                return 0
            for s in rows:
                print(f"{s['id']}  {s['account_name']}  {s['actor']}  last={s['last_seen']}  exp={s['expires']}")
            return 0
        if args.sub == "repos":
            repos_val = [] if args.all_repos else args.repos
            updated = set_allowed_repos(root, args.name, repos_val)
            scope = ", ".join(updated["allowed_repos"]) if updated["allowed_repos"] else "all repos"
            print(f"account {updated['name']} repo scope set to: {scope}")
            return 0
    except AccountError as exc:
        raise SystemExit(str(exc)) from exc
    for item in public_list(root):
        suffix = "  [disabled]" if item.get("disabled") else ""
        if item.get("allowed_repos"):
            suffix += f"  repos={','.join(item['allowed_repos'])}"
        print(f"{item['name']}  {item['actor']}  {item.get('role', 'admin')}{suffix}")
    return 0


def _handle_audit(args, root: Path) -> int:
    from ctx.audit import read_audit
    rows = read_audit(root, limit=args.limit, account=args.account, path_prefix=args.path)
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no audit entries")
        return 0
    for r in rows:
        tgt = f"  target={r['target']}" if r.get("target") else ""
        print(f"{r.get('ts', '')}  {r.get('status', '')}  {r.get('account') or r.get('actor') or '-'}  "
              f"{r.get('method', '')} {r.get('path', '')}{tgt}")
    return 0


def _handle_lock(args, root: Path) -> int:
    from ctx.ui import UiError, build_lock, clear_build_lock
    try:
        if args.clear:
            res = clear_build_lock(root, args.contribution, force=args.force)
            print(f"lock cleared: {res.get('removed', False)}")
        else:
            res = build_lock(root, args.contribution)
            if not res.get("exists"):
                print("not locked")
            else:
                print(f"locked pid={res.get('pid')} host={res.get('host')} stale={res.get('reclaimable')}")
    except UiError as exc:
        raise SystemExit(str(exc)) from exc
    return 0


def _handle_settings(args, root: Path) -> int:
    from ctx.config import (
        ConfigError, choose, onboarding_dismissed, rotate_token,
        save_onboarding_dismissed, save_ui_mode, save_ui_theme, ui_mode, ui_theme,
    )
    try:
        if args.sub == "deployment":
            res = choose(root, args.mode)
            print(f"deployment: {res['deployment']} ({res['bind']}:{res['port']})")
            if res.get("access_token"):
                print(f"access token, shown once: {res['access_token']}")
        elif args.sub == "ui":
            mode = save_ui_mode(root, args.mode) if getattr(args, "mode", None) else ui_mode(root)
            print(f"ui mode: {mode}")
        elif args.sub == "theme":
            theme = save_ui_theme(root, args.mode) if getattr(args, "mode", None) else ui_theme(root)
            print(f"ui theme: {theme}")
        elif args.sub == "onboarding":
            if getattr(args, "dismiss", False):
                val = save_onboarding_dismissed(root, True)
            elif getattr(args, "show", False):
                val = save_onboarding_dismissed(root, False)
            else:
                val = onboarding_dismissed(root)
            print(f"onboarding checklist: {'dismissed' if val else 'shown'}")
        else:
            token = rotate_token(root)
            print(f"access token, shown once: {token}")
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    return 0


def _handle_delete(args, root: Path) -> int:
    from ctx.ui import UiError, delete_object
    try:
        removed = delete_object(root, args.type, args.id, args.force)
    except UiError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"deleted {removed['type']} {removed['id']}")
    print("git history keeps the old text.")
    return 0


def _handle_hook(args, root: Path) -> int:
    from ctx.config import clear_hook_token, hook_token, set_hook_token
    if args.sub == "set":
        token = set_hook_token(root)
        print("webhook token, shown once:")
        print(token)
        print("stored in stead.json. POST /hook with X-Stead-Hook, X-Hub-Signature-256, or X-Gitlab-Token.")
        print("It only writes inbox/ and events.jsonl. It does not run a factory.")
        return 0
    if args.sub == "revoke":
        had = clear_hook_token(root)
        print("webhook token revoked." if had else "webhook token was already unset.")
        return 0
    print("webhook token: set" if hook_token(root) else "webhook token: not set")
    return 0


def _handle_welcome(args, root: Path) -> int:
    from ctx.onboard import OnboardError, welcome as run_welcome
    try:
        result = run_welcome(root, args.title, url=args.url)
    except OnboardError as exc:
        raise SystemExit(str(exc)) from exc
    from ctx.config import ConfigError, choose, save_default_workspace
    try:
        chosen = choose(root, args.deployment)
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"welcome {result['project']}")
    print(f"repo: {result['repo']}")
    print(f"deployment: {chosen['deployment']}")
    if getattr(args, "save_default", False):
        try:
            saved = save_default_workspace(root)
        except ConfigError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"default workspace saved: {saved}")
    if chosen.get("access_token"):
        print("access token (shown once, not saved in git):")
        print(chosen["access_token"])
        print("Shared server: set STEAD_ACCESS_TOKEN to that value, then")
        print("  docker compose up --build")
        print("This computer stays loopback until you start that container.")
    else:
        print(f"context/ is yours now. Open the cockpit with: {_cli()._cli_prog()} ui")
    return 0


def _handle_sync_context(args, root: Path) -> int:
    from ctx.context_sync import ContextSyncError, sync_context
    try:
        res = sync_context(root, push=bool(args.push), message=args.message or "")
    except ContextSyncError as exc:
        raise SystemExit(str(exc)) from exc
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    parts = []
    if res["committed"]:
        n = len(res["files"])
        parts.append(f"committed {n} file{'s' if n != 1 else ''} ({res['commit']})")
    else:
        parts.append("no local context/inbox changes")
    if res["remote"]:
        parts.append("pulled" if res["pulled"] else "not pulled")
        if res["pushed"]:
            parts.append("pushed")
    else:
        parts.append("no remote tracking branch")
    print("context sync: " + ", ".join(parts))
    return 0


def _handle_sync_tracker(args, root: Path) -> int:
    from ctx.tracker import TrackerError, sync_tracker
    try:
        res = sync_tracker(
            root,
            repo_ref=(getattr(args, "repo", "") or "").strip() or None,
            limit=int(getattr(args, "limit", 50) or 50),
        )
    except TrackerError as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    else:
        print(
            f"tracker sync: {res['fetched']} fetched "
            f"({res['new']} new, {res['updated']} updated) across {len(res['repos'])} repo(s)"
        )
    return 0


def _handle_onboard(args, root: Path) -> int:
    from ctx.onboard import OnboardError, onboard
    try:
        result = onboard(root, args.title, kind=args.kind, url=args.url,
                         code_path=args.path, method=args.method,
                         integration=args.integration,
                         run_specify_init=not args.no_specify,
                         import_docs=not bool(getattr(args, "no_import_docs", False)))
    except OnboardError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"onboarded {result['project']}")
    print(f"repo: {result['repo']} [{result['kind']}]")
    print(f"constitution: {result['constitution']}")
    print(f"method: {result['method']}")
    if result["code_path"]:
        print(f"code path: {result['code_path']}")
    if result.get("detected_url"):
        print(f"detected remote url: {result['detected_url']}")
    if result.get("detected_branch"):
        print(f"detected default branch: {result['detected_branch']}")
    if result.get("imported_docs"):
        print(f"imported existing repo docs into wiki: {result['imported_docs']}")
    print(f"specify: {result['specify']}")
    if result["specify_detail"]:
        print(result["specify_detail"])
    if result["specify_command"] and result["specify"] != "ran":
        print(f"command: {result['specify_command']}")
    print("no push, no pull request")
    return 0


def _handle_project(args, root: Path) -> int:
    from ctx.ui import UiError, create_object, set_project_status
    try:
        if args.sub == "add":
            created = create_object(root, {
                "type": "project",
                "title": args.title,
                "status": args.status,
                "body": args.body,
            })
            print(f"created {created['id']} -> {created['path']}")
            return 0
        if args.sub == "set":
            updated = set_project_status(root, args.id, args.status)
            print(f"project {updated['id']}: {updated['status']}")
            return 0
        rows = []
        for path, meta, _body in objects.iter_objects(root, "project"):
            if args.status and meta.get("status") != args.status:
                continue
            rows.append({
                "id": meta.get("id", path.stem),
                "title": meta.get("title", path.stem),
                "status": meta.get("status", "active"),
                "updated": str(meta.get("updated", "")),
                "path": _rel(root, path),
            })
        if args.json:
            print(json.dumps(rows, indent=2))
            return 0
        if not rows:
            print("(no projects)")
            return 0
        for row in rows:
            print(f"{row['id']}  [{row['status']}]  {row['title']}")
        return 0
    except UiError as exc:
        raise SystemExit(str(exc)) from exc


def _handle_document(args, root: Path) -> int:
    from ctx.ui import UiError, create_object
    try:
        if args.sub == "add":
            created = create_object(root, {
                "type": "document",
                "title": args.title,
                "project": args.project,
                "repo": args.repo,
                "visibility": args.visibility,
                "tags": args.tags,
                "body": args.body,
            })
            print(f"created {created['id']} -> {created['path']}")
            return 0
        proj_ref = ""
        if args.project:
            found_p = objects.find(root, "project", args.project)
            proj_ref = found_p[1]["id"] if found_p else args.project
        repo_ref = ""
        if args.repo:
            found_r = objects.find(root, "repo", args.repo)
            repo_ref = found_r[1]["id"] if found_r else args.repo
        rows = []
        for path, meta, _body in objects.iter_objects(root, "document"):
            if proj_ref and meta.get("project") != proj_ref:
                continue
            if repo_ref and meta.get("repo") != repo_ref:
                continue
            rows.append({
                "id": meta.get("id", path.stem),
                "title": meta.get("title", path.stem),
                "project": str(meta.get("project") or ""),
                "repo": str(meta.get("repo") or ""),
                "visibility": str(meta.get("visibility") or "private"),
                "updated": str(meta.get("updated") or ""),
                "path": _rel(root, path),
            })
        if args.json:
            print(json.dumps(rows, indent=2))
            return 0
        if not rows:
            print("(no documents)")
            return 0
        for row in rows:
            scope = row["repo"] or row["project"] or "-"
            print(f"{row['id']}  [{row['visibility']}]  {scope}  {row['title']}")
        return 0
    except UiError as exc:
        raise SystemExit(str(exc)) from exc


def _handle_meeting(args, root: Path) -> int:
    from ctx.ui import UiError, create_object
    try:
        if args.sub == "add":
            created = create_object(root, {
                "type": "meeting",
                "title": args.title,
                "project": args.project,
                "date": args.date,
                "body": args.body,
            })
            print(f"created {created['id']} -> {created['path']}")
            return 0
        proj_ref = ""
        if args.project:
            found_p = objects.find(root, "project", args.project)
            proj_ref = found_p[1]["id"] if found_p else args.project
        rows = []
        for path, meta, _body in objects.iter_objects(root, "meeting"):
            if proj_ref and meta.get("project") != proj_ref:
                continue
            rows.append({
                "id": meta.get("id", path.stem),
                "title": meta.get("title", path.stem),
                "project": str(meta.get("project") or ""),
                "date": str(meta.get("date") or meta.get("created") or ""),
                "updated": str(meta.get("updated") or ""),
                "path": _rel(root, path),
            })
        if args.json:
            print(json.dumps(rows, indent=2))
            return 0
        if not rows:
            print("(no meetings)")
            return 0
        for row in rows:
            print(f"{row['id']}  {row['date']:10s}  {row['title']}")
        return 0
    except UiError as exc:
        raise SystemExit(str(exc)) from exc


def _handle_show(args, root: Path) -> int:
    from ctx.ui import UiError, object_detail
    try:
        detail = object_detail(root, args.type, args.id)
    except UiError as exc:
        raise SystemExit(str(exc)) from exc
    if args.json:
        print(json.dumps(detail, indent=2))
        return 0
    print(f"{detail['type']} {detail['id']} — {detail['title']}")
    print(f"path: {detail['path']}")
    for k, v in (detail.get("meta") or {}).items():
        if k == "id":
            continue
        print(f"  {k}: {v}")
    if detail.get("body"):
        print("\n" + str(detail["body"]).strip())
    return 0


def _handle_rename(args, root: Path) -> int:
    from ctx.ui import UiError, set_title
    try:
        updated = set_title(root, args.type, args.id, args.title)
    except UiError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"renamed {args.type} {updated['id']} -> {updated['title']}")
    return 0


def _handle_wiki(args, root: Path) -> int:
    from ctx.ui import UiError, wiki_action, wiki_view
    try:
        if args.sub == "show":
            data = wiki_view(root, args.repo, args.page or "")
            if args.json:
                print(json.dumps(data, indent=2))
                return 0
            if args.page:
                print(f"# {data.get('title') or args.page} ({data.get('path') or args.page})")
                if data.get("summary"):
                    print(data["summary"])
                if data.get("body"):
                    print("\n" + str(data["body"]).strip())
            else:
                repo = data.get("repo") or {}
                print(f"Wiki: {repo.get('title') or args.repo} ({repo.get('id') or args.repo})")
                for node in data.get("tree") or []:
                    print(f"  {node['path']}  {node['title']}")
                    for child in node.get("children") or []:
                        print(f"    {child['path']}  {child['title']}")
            return 0
        if args.sub == "pin":
            wiki_action(root, "pin", {
                "repo": args.repo,
                "path": args.page,
                "pinned": not bool(args.unpin),
            })
            verb = "unpinned" if args.unpin else "pinned"
            print(f"{verb} {args.page} in {args.repo}")
            return 0
        if args.sub == "move":
            wiki_action(root, "move", {
                "repo": args.repo,
                "path": args.page,
                "direction": args.direction,
            })
            print(f"moved {args.page} {args.direction} in {args.repo}")
            return 0
        if args.sub == "request":
            created = wiki_action(root, "request", {
                "repo": args.repo,
                "page": args.page,
                "title": args.title,
                "text": args.text,
            })
            print(f"filed wiki request {created.get('id', '')} -> {created.get('path', '')}")
            return 0
        if args.sub == "sync":
            from ctx import wiki_sync
            try:
                inc_arch = False if getattr(args, "no_architecture", False) else None
                if getattr(args, "project", "") or getattr(args, "repo", ""):
                    res = wiki_sync.sync_space(
                        root,
                        project_ref=getattr(args, "project", "") or "",
                        repo_ref=getattr(args, "repo", "") or "",
                        include_architecture=inc_arch,
                        dry_run=bool(getattr(args, "dry_run", False)),
                    )
                else:
                    res = wiki_sync.sync_all(
                        root,
                        include_architecture=inc_arch,
                        dry_run=bool(getattr(args, "dry_run", False)),
                    )
            except wiki_sync.WikiSyncError as exc:
                raise SystemExit(str(exc)) from exc
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            prefix = "wiki sync (dry-run)" if res.get("dry_run") else "wiki sync"
            print(
                f"{prefix}: {len(res['spaces'])} space(s), "
                f"{res['created_count']} created, {res['updated_count']} updated, {res['pruned_count']} pruned"
            )
            mir = res.get("obsidian_mirror") or {}
            if mir.get("mirrored"):
                print(f"obsidian mirror: {mir.get('dest')} ({mir.get('copied', 0)} copied, {mir.get('pruned', 0)} pruned)")
            elif mir.get("error"):
                print(f"obsidian mirror warning: {mir['error']}")
            return 0
        if args.sub == "auto":
            from ctx import config as _cfg, wiki_sync
            has_update = (
                bool(getattr(args, "enable", False))
                or bool(getattr(args, "disable", False))
                or getattr(args, "obsidian_vault", None) is not None
                or bool(getattr(args, "clear_obsidian_vault", False))
                or getattr(args, "vault_name", None) is not None
                or getattr(args, "architecture_map", None) is not None
            )
            sync_res = None
            if has_update:
                auto_val = True if args.enable else (False if args.disable else None)
                try:
                    _cfg.save_wiki_config(
                        root,
                        auto_sync=auto_val,
                        obsidian_vault=getattr(args, "obsidian_vault", None),
                        clear_obsidian_vault=bool(getattr(args, "clear_obsidian_vault", False)),
                        obsidian_vault_name=getattr(args, "vault_name", None),
                        architecture_map=getattr(args, "architecture_map", None),
                    )
                except _cfg.ConfigError as exc:
                    raise SystemExit(str(exc)) from exc
                if auto_val is True or getattr(args, "obsidian_vault", None):
                    sync_res = wiki_sync.sync_all(root)
            st = wiki_sync.wiki_sync_status(root)
            if sync_res is not None:
                st["sync"] = sync_res
            if getattr(args, "json", False):
                print(json.dumps(st, indent=2))
                return 0
            cfg = st["config"]
            print(f"wiki auto-sync: {'enabled' if cfg['auto_sync'] else 'disabled'}")
            print(f"wiki folder:    {st['wiki_dir']} ({st['total_pages']} page(s) across {st['space_count']} space(s))")
            print(f"architecture:   {'enabled' if cfg['architecture_map'] else 'disabled'}")
            print(f"obsidian vault: {cfg['obsidian_vault'] or '(in-workspace context/wiki/ only)'}")
            return 0
        if args.sub == "enrich":
            from ctx import wiki_sync
            if not (getattr(args, "project", "") or getattr(args, "repo", "")):
                raise SystemExit("wiki enrich requires --project ID or --repo ID")
            try:
                res = wiki_sync.enrich_space(
                    root,
                    project_ref=getattr(args, "project", "") or "",
                    repo_ref=getattr(args, "repo", "") or "",
                )
            except wiki_sync.WikiSyncError as exc:
                raise SystemExit(str(exc)) from exc
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            print(f"enriched {res['title']} -> {res['path']} ({res['status']}, {res['chars']} chars)")
            return 0
        if args.sub == "import":
            from ctx import wiki_sync
            if not (getattr(args, "project", "") or getattr(args, "repo", "")):
                raise SystemExit("wiki import requires --project ID or --repo ID")
            try:
                res = wiki_sync.import_wiki(
                    root,
                    project_ref=getattr(args, "project", "") or "",
                    repo_ref=getattr(args, "repo", "") or "",
                    source=getattr(args, "source", "") or None,
                    overwrite=bool(getattr(args, "overwrite", False)),
                    max_files=int(getattr(args, "max_files", 100) or 100),
                    dry_run=bool(getattr(args, "dry_run", False)),
                )
            except wiki_sync.WikiSyncError as exc:
                raise SystemExit(str(exc)) from exc
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            prefix = "wiki import (dry-run)" if res.get("dry_run") else "wiki import"
            print(
                f"{prefix} [{res['title']}]: {res['imported_count']} imported, "
                f"{res['updated_count']} updated, {res['unchanged_count']} unchanged, "
                f"{res['conflict_count']} conflict(s)"
            )
            return 0
        if args.sub == "create":
            from ctx import wiki_sync
            try:
                res = wiki_sync.create_or_import_wiki(
                    root,
                    title=getattr(args, "title", "") or "",
                    project_ref=getattr(args, "project", "") or "",
                    repo_ref=getattr(args, "repo", "") or "",
                    source=getattr(args, "source", "") or None,
                    overwrite=bool(getattr(args, "overwrite", False)),
                    max_files=int(getattr(args, "max_files", 100) or 100),
                    dry_run=bool(getattr(args, "dry_run", False)),
                )
            except wiki_sync.WikiSyncError as exc:
                raise SystemExit(str(exc)) from exc
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2))
                return 0
            if res.get("mode") == "import":
                print(
                    f"wiki created & imported [{res['title']}]: {res.get('imported_count', 0)} imported, "
                    f"{res.get('updated_count', 0)} updated"
                )
            else:
                print(f"wiki ready [{res['title']}]: {res.get('home', '')}")
            return 0
    except UiError as exc:
        raise SystemExit(str(exc)) from exc
    raise SystemExit(f"unhandled wiki subcommand: {args.sub}")


def _handle_mcp(args, root: Path) -> int:
    from ctx.mcp_server import generate_client_config, run_self_test, serve_stdio

    sub = getattr(args, "mcp_sub", None)
    public_only = bool(getattr(args, "public_only", False))
    allow_writes = bool(getattr(args, "allow_writes", False))

    if sub in (None, "serve"):
        return serve_stdio(root, public_only=public_only, allow_writes=allow_writes)
    if sub == "config":
        try:
            res = generate_client_config(
                root,
                client=str(getattr(args, "client", "claude-code") or "claude-code"),
                public_only=public_only,
                allow_writes=allow_writes,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(res["snippet"], end="" if res["snippet"].endswith("\n") else "\n")
        return 0
    if sub == "export":
        from ctx.agent_exports import check_export_drift, export_to_directory, render_target
        target = str(getattr(args, "target", "") or getattr(args, "kind", "") or "agents").strip().lower()
        repo_id = str(getattr(args, "repo", "") or "").strip()
        out_raw = str(getattr(args, "out", "") or "").strip()
        if getattr(args, "check_drift", False):
            dest_dir = Path(out_raw).expanduser().resolve() if out_raw else Path.cwd()
            try:
                drifted = check_export_drift(root, dest_dir, repo_id=repo_id, target=target)
            except ValueError as exc:
                raise SystemExit(str(exc)) from exc
            if getattr(args, "json", False):
                print(json.dumps({"ok": not drifted, "target": target, "drifted": drifted}, indent=2))
                return 0 if not drifted else 1
            if not drifted:
                print(f"no export drift ({target})")
                return 0
            for item in drifted:
                print(f"  [{item['status']}] {item['path']}: {item['reason']}")
            return 1
        try:
            rendered = render_target(root, target, repo_id=repo_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if out_raw:
            out_path = Path(out_raw).expanduser().resolve()
            if len(rendered) > 1 or out_path.is_dir() or target in ("all", "cursor"):
                try:
                    res = export_to_directory(root, out_path, repo_id=repo_id, target=target)
                except ValueError as exc:
                    raise SystemExit(str(exc)) from exc
                if getattr(args, "json", False):
                    print(json.dumps(res, indent=2))
                else:
                    print(f"exported {len(res['written'])} file(s) to {res['dest_dir']} (target={target})")
                    for rel in res["written"]:
                        print(f"  - {rel}")
                return 0
            content = next(iter(rendered.values()))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(content, encoding="utf-8")
            if getattr(args, "json", False):
                print(json.dumps({"ok": True, "target": target, "path": str(out_path)}, indent=2))
            else:
                print(f"wrote {out_path}")
            return 0
        if getattr(args, "json", False):
            print(json.dumps({"ok": True, "target": target, "repo": repo_id, "files": rendered}, indent=2))
            return 0
        if len(rendered) == 1:
            content = next(iter(rendered.values()))
            print(content, end="" if content.endswith("\n") else "\n")
        else:
            for rel, content in rendered.items():
                print(f"<!-- {rel} -->")
                print(content, end="" if content.endswith("\n") else "\n")
                print()
        return 0
    if sub == "check":
        res = run_self_test(root, public_only=public_only, allow_writes=allow_writes)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            status = "ok" if res["ok"] else "failed"
            print(
                f"MCP self-test {status}: protocol={res['protocol_version']} "
                f"tools={res['tool_count']} resources={res['resource_count']} "
                f"doctor_checked={res['doctor_checked']} "
                f"public_only={res['public_only']} allow_writes={res['allow_writes']}"
            )
        return 0 if res["ok"] else 1
    raise SystemExit(f"unhandled mcp subcommand: {sub}")


def _handle_pr_triage(args, root: Path) -> int:
    from ctx.pr_triage import PrTriageError, format_triage_markdown, triage_repo_prs
    db.require_db(root)
    try:
        report = triage_repo_prs(root, args.repo)
    except PrTriageError as exc:
        raise SystemExit(str(exc)) from exc
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2))
    else:
        print(format_triage_markdown(report))
    return 0


def _handle_acp(args, root: Path) -> int:
    from ctx.acp_server import generate_client_config, run_acp_self_test, serve_stdio

    sub = getattr(args, "acp_sub", None)
    public_only = bool(getattr(args, "public_only", False))
    use_model = bool(getattr(args, "use_model", False))

    if sub in (None, "serve"):
        return serve_stdio(root, public_only=public_only, use_model=use_model)
    if sub == "config":
        try:
            res = generate_client_config(
                root,
                client=str(getattr(args, "client", "zed") or "zed"),
                public_only=public_only,
                use_model=use_model,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(res["snippet"], end="" if res["snippet"].endswith("\n") else "\n")
        return 0
    if sub == "check":
        res = run_acp_self_test(root, public_only=public_only)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            status = "ok" if res.get("ok") else "failed"
            print(
                f"ACP self-test {status}: protocol={res.get('protocol_version', '')} "
                f"session={res.get('session_id', '')} "
                f"updates={res.get('notification_count', 0)} "
                f"public_only={res.get('public_only', public_only)}"
            )
        return 0 if res.get("ok") else 1
    raise SystemExit(f"unhandled acp subcommand: {sub}")


def _handle_stack(args, root: Path) -> int:
    from ctx.stack import StackError, restack_branches, stack_graph

    sub = getattr(args, "stack_sub", None)
    repo_ref = str(getattr(args, "repo", "") or "").strip()
    want_json = bool(getattr(args, "json", False))

    if sub in (None, "status"):
        res = stack_graph(root, repo_ref=repo_ref)
        if want_json:
            print(json.dumps(res, indent=2))
            return 0
        chains = res.get("chains") or []
        if not chains:
            print("(no stacked contributions)")
            return 0
        for idx, chain in enumerate(chains, 1):
            print(f"stack #{idx} ({len(chain)} slice(s)):")
            for item in chain:
                deps = f" <- {', '.join(item['depends_on'])}" if item.get("depends_on") else ""
                print(
                    f"  {item['position']}. {item['id']} [{item.get('state', 'open')}] "
                    f"branch={item.get('branch', '')}{deps}"
                )
        if res.get("cycle"):
            print(f"warning: dependency cycle detected: {' -> '.join(res['cycle'])}")
        return 0
    if sub == "restack":
        try:
            res = restack_branches(root, repo_ref, dry_run=bool(getattr(args, "dry_run", False)))
        except StackError as exc:
            raise SystemExit(str(exc)) from exc
        if want_json:
            print(json.dumps(res, indent=2))
            return 0 if res.get("ok") else 1
        mode = "dry-run" if res.get("dry_run") else "restack"
        print(
            f"stack {mode} ({res.get('repo', repo_ref)}): "
            f"{len(res.get('rebased') or [])} rebased, "
            f"{len(res.get('up_to_date') or [])} up-to-date, "
            f"{len(res.get('conflicts') or [])} conflict(s), "
            f"{len(res.get('skipped') or [])} skipped"
        )
        for c in res.get("conflicts") or []:
            print(f"  CONFLICT: {c.get('id')} ({c.get('branch')}) — {c.get('reason', '')}")
        return 0 if res.get("ok") else 1
    raise SystemExit(f"unhandled stack subcommand: {sub}")


def _handle_integrations(args, root: Path) -> int:
    from ctx.integrations import (
        render_raycast_capture_script,
        render_raycast_search_script,
        render_web_clipper_bookmarklet,
        watchfiles_available,
    )

    sub = getattr(args, "int_sub", None)
    want_json = bool(getattr(args, "json", False))

    if sub == "raycast":
        kind = str(getattr(args, "kind", "all") or "all").strip().lower()
        cap = render_raycast_capture_script(root)
        srch = render_raycast_search_script(root)
        if want_json:
            payload = {"ok": True, "kind": kind}
            if kind in ("capture", "all"):
                payload["capture"] = cap
            if kind in ("search", "all"):
                payload["search"] = srch
            print(json.dumps(payload, indent=2))
            return 0
        if kind in ("capture", "all"):
            print(cap, end="" if cap.endswith("\n") else "\n")
        if kind == "all":
            print()
        if kind in ("search", "all"):
            print(srch, end="" if srch.endswith("\n") else "\n")
        return 0
    if sub == "bookmarklet":
        origin = str(getattr(args, "origin", "http://127.0.0.1:8765") or "http://127.0.0.1:8765").strip()
        try:
            bm = render_web_clipper_bookmarklet(origin)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if want_json:
            print(json.dumps({"ok": True, "origin": origin, "bookmarklet": bm}, indent=2))
        else:
            print(bm)
        return 0
    # Default: show both Raycast & Web Clipper summary
    cap = render_raycast_capture_script(root)
    srch = render_raycast_search_script(root)
    bm = render_web_clipper_bookmarklet("http://127.0.0.1:8765")
    if want_json:
        print(json.dumps({
            "ok": True,
            "raycast_capture": cap,
            "raycast_search": srch,
            "bookmarklet": bm,
            "watchfiles_available": watchfiles_available(),
        }, indent=2))
        return 0
    print("# Raycast Quick Capture\n" + cap)
    print("# Raycast Context Search\n" + srch)
    print("# Web Clipper Bookmarklet\n" + bm)
    return 0


def _handle_otel(args, root: Path) -> int:
    from ctx.otel import OtelError, public_otel_config, save_otel_config

    sub = getattr(args, "otel_sub", None)
    want_json = bool(getattr(args, "json", False))

    if sub in (None, "show"):
        info = public_otel_config(root)
        if want_json:
            print(json.dumps(info, indent=2))
            return 0
        print(f"enabled:         {'on' if info['enabled'] else 'off'}")
        print(f"endpoint:        {info['endpoint'] or '(not set)'}")
        print(f"service_name:    {info['service_name']}")
        hdr_state = "set" if info["headers_set"] else "not set"
        hdr_label = f"{info['headers_env']} ({hdr_state})" if info["headers_env"] else "(not set)"
        print(f"headers_env:     {hdr_label}")
        print(f"include_prompts: {'on' if info['include_prompts'] else 'off'}")
        return 0

    if sub == "set":
        en = (
            True if getattr(args, "enable", False)
            else (False if getattr(args, "disable", False) else None)
        )
        try:
            saved = save_otel_config(
                root,
                enabled=en,
                endpoint=getattr(args, "endpoint", None),
                headers_env=getattr(args, "headers_env", None),
                service_name=getattr(args, "service_name", None),
                include_prompts=getattr(args, "include_prompts", None),
            )
        except OtelError as exc:
            raise SystemExit(str(exc)) from exc
        if want_json:
            print(json.dumps(saved, indent=2))
            return 0
        print(
            f"otel saved (enabled={'on' if saved['enabled'] else 'off'}, "
            f"service={saved['service_name']}, "
            f"endpoint={saved['endpoint'] or '(not set)'}, "
            f"include_prompts={'on' if saved['include_prompts'] else 'off'})"
        )
        return 0
    raise SystemExit(f"unhandled otel subcommand: {sub}")


def _handle_chatops(args, root: Path) -> int:
    from ctx.chatops import chatops_status, save_chatops_config

    sub = getattr(args, "chatops_sub", None)
    want_json = bool(getattr(args, "json", False))
    tls_ok = bool(
        (os.environ.get("STEAD_TLS_CERT") or "").strip()
        and (os.environ.get("STEAD_TLS_KEY") or "").strip()
    )

    if sub in (None, "show"):
        info = chatops_status(root, tls_enabled=tls_ok)
        if want_json:
            print(json.dumps(info, indent=2))
            return 0
        print(f"enabled:           {'on' if info['enabled'] else 'off'}")
        print(f"tls_enabled:       {'yes' if info['tls_enabled'] else 'no'}")
        print(f"slack_configured:  {'yes' if info['slack_configured'] else 'no'}")
        print(f"telegram_configured: {'yes' if info['telegram_configured'] else 'no'}")
        print(f"discord_configured:  {'yes' if info['discord_configured'] else 'no'} "
              f"(crypto={'available' if info['discord_crypto_available'] else 'missing'})")
        print(f"socket_mode:       {'available' if info['socket_mode_available'] else 'unavailable'}")
        return 0

    if sub == "set":
        en = (
            True if getattr(args, "enable", False)
            else (False if getattr(args, "disable", False) else None)
        )
        save_chatops_config(root, enabled=en)
        info = chatops_status(root, tls_enabled=tls_ok)
        if want_json:
            print(json.dumps(info, indent=2))
            return 0
        print(f"chatops saved (enabled={'on' if info['enabled'] else 'off'})")
        return 0
    raise SystemExit(f"unhandled chatops subcommand: {sub}")
