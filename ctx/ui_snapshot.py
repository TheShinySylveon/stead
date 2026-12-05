"""Read-only view builders and snapshot serialization for the cockpit.

Separated from ``ctx/ui.py`` so read-only projections (snapshot, pipeline flow,
attention, inbox preview, wiki, metrics, doctor, search) live independently
from mutation handlers and HTTP transport.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

from ctx import autonomy, commands, db, objects


def _ui():
    from ctx import ui
    return ui


def _tags(meta: dict) -> list[str]:
    tags = meta.get("tags") or []
    return tags if isinstance(tags, list) else [str(tags)]


def _unresolved_count(meta: dict | None) -> int:
    """Non-negative integer count of unresolved PR review comments/threads."""
    if not isinstance(meta, dict):
        return 0
    for key in ("unresolved_comments", "unresolved_threads", "review_comments"):
        raw = meta.get(key)
        if raw not in (None, ""):
            try:
                return max(0, int(str(raw).strip()))
            except ValueError:
                return 0
    return 0


def _last_address(record: dict | None) -> dict | None:
    """Parse a persisted ``last_address`` JSON summary from a build record."""
    if not isinstance(record, dict):
        return None
    raw = record.get("last_address")
    if isinstance(raw, dict):
        return raw if raw.get("commit") else None
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        if isinstance(parsed, dict) and parsed.get("commit"):
            return parsed
    return None


def _summary(root: Path, otype: str, path: Path, meta: dict) -> dict:
    ui = _ui()
    item = {
        "type": otype,
        "id": meta.get("id", path.stem),
        "title": meta.get("title", path.stem),
        "updated": meta.get("updated", ""),
        "path": ui._rel(root, path),
    }
    for key in ("status", "project", "repo", "kind", "url", "role", "state",
                "ci", "review", "method", "profile", "number", "trigger", "reach",
                "code_path", "default_branch", "drafted_from", "parent_spec",
                "spec_sha", "checks_runtime", "forge",
                "auto_publish", "require_tests", "slop_gate"):
        if meta.get(key) not in (None, ""):
            item[key] = meta[key]
    if otype == "contribution" and any(
        meta.get(k) not in (None, "")
        for k in ("unresolved_comments", "unresolved_threads", "review_comments")
    ):
        item["unresolved_comments"] = _unresolved_count(meta)
    if otype == "repo":
        if not ui.shared_server(root):
            from ctx.safety import truthy
            default_true = getattr(ui, "REPO_DEFAULT_TRUE_BOOLEANS", ("require_tests", "slop_gate"))
            item.update({key: meta[key] for key in ui.REPO_SAFETY_FIELDS if key in meta})
            item.update({
                key: (
                    True
                    if key in default_true and meta.get(key) in (None, "")
                    else truthy(meta.get(key))
                )
                for key in ui.REPO_SAFETY_BOOLEANS
            })
        from ctx.autonomy import effective
        policy = effective(root, meta)
        item["factory_trigger"] = policy["trigger"]
        item["factory_reach"] = policy["ceiling"]
        item["merge_explicit"] = policy["merge_explicit"]
    tags = _tags(meta)
    if tags:
        item["tags"] = tags
    return item


def _list(root: Path, otype: str) -> list[dict]:
    return [_summary(root, otype, path, meta)
            for path, meta, _body in objects.iter_objects(root, otype)]


_FLOW_ACTIONS = {
    "draft": ("Draft spec", "primary"),
    "approve": ("Approve spec", "primary"),
    "build": ("Build", "primary"),
    "publish": ("Publish PR", "primary"),
    "comment": ("Comment on issue", "quiet"),
    "address": ("Address review", "quiet"),
    "merge": ("Merge", "quiet"),
}


def _flow(stage: str, label: str, act_id: str, keys: list[str]) -> dict:
    """A pipeline stage plus the actions reachable from it (usually one)."""
    return {"stage": stage, "stage_label": label, "act_id": act_id,
            "actions": [{"key": k, "label": _FLOW_ACTIONS[k][0],
                         "tone": _FLOW_ACTIONS[k][1]} for k in keys]}


def _extract_record_error(body: str) -> str:
    """Pull a concise error snippet from a failed build record body."""
    match = re.search(r"```[^\n]*\n(.*?)```", body or "", flags=re.DOTALL)
    if not match:
        return ""
    snippet = " ".join(line.strip() for line in match.group(1).splitlines() if line.strip())
    return snippet[:240]


def _failure_recovery(record: dict | None, cid: str) -> dict | None:
    """Map a failed build record to plain-English guidance and recovery actions."""
    if not record or str(record.get("outcome") or "").lower() != "failed":
        return None
    from ctx.agent import failure_hint, failure_recovery_info
    reason = str(record.get("reason") or "build").strip().lower() or "build"
    guidance, actions = failure_recovery_info(reason)
    error = str(record.get("error") or record.get("error_class") or "").strip()[:240]
    return {
        "reason": reason,
        "error": error,
        "guidance": guidance,
        "cli_hint": failure_hint(reason, cid),
        "recovery_actions": actions,
        "record_id": str(record.get("id") or ""),
    }


def _build_records(root: Path) -> dict[str, dict]:
    """The newest build record per contribution id."""
    records: dict[str, dict] = {}
    for _path, meta, body in objects.iter_objects(root, "document"):
        if "build-record" not in {str(t).lower() for t in _tags(meta)}:
            continue
        cid = str(meta.get("contribution") or "")
        if not cid:
            continue
        prev = records.get(cid)
        cur_key = (str(meta.get("updated") or ""), str(meta.get("id") or ""))
        prev_key = (str(prev.get("updated") or ""), str(prev.get("id") or "")) if prev else ("", "")
        if prev is None or cur_key >= prev_key:
            entry = dict(meta)
            if str(entry.get("outcome") or "").lower() == "failed" and not entry.get("error"):
                extracted = _extract_record_error(body)
                if extracted:
                    entry["error"] = extracted
            records[cid] = entry
    return records


def _prs_by_url(objs: list) -> dict[str, dict]:
    prs: dict[str, dict] = {}
    for _path, meta, _body in objs:
        if str(meta.get("kind") or "") != "pr":
            continue
        url = str(meta.get("url") or "").strip().rstrip("/")
        if url:
            prs[url] = meta
    return prs


def _model_configured(root: Path, role: str = "build") -> bool:
    from ctx.models import ModelError, resolve
    try:
        resolve(root, role)
        return True
    except (ModelError, ValueError):
        return False


def _readiness(root: Path, stage: str, meta: dict, body: str, *,
               shared: bool | None = None,
               model_cache: dict[str, bool] | None = None) -> dict:
    """Lightweight pre-flight check for the next pipeline action on one card."""
    if stage in ("merged", "closed", "pr", "published"):
        return {"ready": True, "missing": [], "hint": "", "fix_action": ""}
    is_shared = _ui().shared_server(root) if shared is None else shared

    def _has_model(role: str) -> bool:
        if model_cache is not None and role in model_cache:
            return model_cache[role]
        ok = _model_configured(root, role)
        if model_cache is not None:
            model_cache[role] = ok
        return ok

    missing: list[str] = []
    hints: list[str] = []
    fix_action = ""
    repo_meta = _repo_for(root, meta) if stage in ("approved", "built") else None

    if stage == "drafted":
        from ctx import spec as specmod
        if meta.get("spec_sha") and not specmod.is_approved(meta, body):
            missing.append("stale_approval")
            hints.append("Spec edited since approval — re-approve to build")
            fix_action = "approve"

    if stage in ("approved", "built"):
        raw_code = str((repo_meta or {}).get("code_path") or "").strip()
        if not raw_code:
            missing.append("code_path")
            hints.append(
                "Set repo code_path before building"
                if stage == "approved" else "Set repo code_path before publishing"
            )
            if not fix_action:
                fix_action = "repo-settings"
        elif not Path(raw_code).expanduser().is_dir():
            missing.append("code_path")
            hints.append("Repo code_path directory not found")
            if not fix_action:
                fix_action = "repo-settings"

    uses_cli_executor = (
        stage == "approved"
        and str((repo_meta or {}).get("executor") or "").strip().lower() == "cli"
    )
    if stage in ("draft", "approved") and not is_shared and not uses_cli_executor:
        role = "draft" if stage == "draft" else "build"
        if not _has_model(role):
            missing.append("model")
            hints.append(
                "Configure a model to draft specs"
                if stage == "draft" else "Configure a model before building"
            )
            if not fix_action:
                fix_action = "settings-model"

    return {
        "ready": not missing,
        "missing": missing,
        "hint": " · ".join(hints),
        "fix_action": fix_action,
    }


def _spec_summary(root: Path, meta: dict, body: str) -> dict | None:
    """Compact spec approval & gate summary for the reader drawer."""
    if str(meta.get("kind") or "") != "issue":
        return None
    if not (meta.get("drafted_from") or _is_authored_spec(meta) or meta.get("spec_sha")):
        return None
    from ctx import factory, spec as specmod
    profile = str(meta.get("profile") or factory.DEFAULT_SPEC_PROFILE).strip().lower()
    if profile not in factory.SPEC_PROFILES:
        profile = factory.DEFAULT_SPEC_PROFILE
    description, criteria = factory.split_spec(body)
    plan = factory.spec_plan(body)
    warnings = list(factory.spec_flags(description, criteria, plan=plan, profile=profile))
    if plan and specmod._PLAN_FLAG.search(plan):
        repo_meta = _repo_for(root, meta)
        raw_code = str((repo_meta or {}).get("code_path") or "").strip()
        if raw_code:
            code = Path(raw_code).expanduser()
            if code.is_dir():
                warnings.extend(specmod.plan_flag_warnings(plan, code))
    approved = specmod.is_approved(meta, body)
    stale = bool(meta.get("spec_sha")) and not approved
    return {
        "profile": profile,
        "criteria_count": len(criteria),
        "gate_warnings": warnings,
        "approved": approved,
        "stale_approval": stale,
        "approved_date": str(meta.get("spec_approved") or "") if approved else "",
    }


def _pipeline_contribs(root: Path) -> list[dict]:
    """One flow card per build target (a source issue, an authored spec, or a
    PR), with the drafted spec collapsed into its source issue and a Stead PR
    collapsed onto the spec it delivered."""
    records = _build_records(root)
    objs = list(objects.iter_objects(root, "contribution"))
    drafts = {str(meta["drafted_from"]): (meta, body)
              for _path, meta, body in objs if meta.get("drafted_from")}
    prs_by_url = _prs_by_url(objs)
    shared = _ui().shared_server(root)
    model_cache: dict[str, bool] = {}
    out = []
    for path, meta, body in objs:
        if meta.get("drafted_from"):
            continue
        # A PR that collapses onto a spec (via its build record's pr_url) is
        # already represented by that spec's card; don't show it twice.
        if str(meta.get("kind") or "") == "pr" and _spec_for_pr(meta, records):
            continue
        summary = _summary(root, "contribution", path, meta)
        summary.update(_flow_for(root, meta, body, drafts, records, prs_by_url,
                                 shared=shared, model_cache=model_cache))
        out.append(summary)
    return out


def _contribution_flow(root: Path, cid: str) -> dict:
    records = _build_records(root)
    objs = list(objects.iter_objects(root, "contribution"))
    drafts = {str(meta["drafted_from"]): (meta, body)
              for _path, meta, body in objs if meta.get("drafted_from")}
    prs_by_url = _prs_by_url(objs)
    for _path, meta, body in objs:
        if str(meta.get("id") or "") == cid:
            return _flow_for(root, meta, body, drafts, records, prs_by_url)
    return {}


def _flow_for(root: Path, meta: dict, body: str, drafts: dict,
              records: dict, prs_by_url: dict | None = None, *,
              shared: bool | None = None,
              model_cache: dict[str, bool] | None = None) -> dict:
    """The flow for one contribution, collapsing a source issue onto its draft
    and a Stead PR onto its build spec."""
    kind = str(meta.get("kind") or "")
    state = str(meta.get("state") or "").lower()
    cid = str(meta.get("id") or "")

    def _with_readiness(flow: dict, target_meta: dict, target_body: str) -> dict:
        from ctx import plan_paths
        flow["readiness"] = _readiness(
            root, flow["stage"], target_meta, target_body,
            shared=shared, model_cache=model_cache,
        )
        deps = plan_paths.normalize_depends_on(target_meta.get("depends_on") or meta.get("depends_on"))
        unmet = plan_paths.unmet_dependencies(root, {"depends_on": deps})
        flow["depends_on"] = deps
        flow["unmet_dependencies"] = unmet
        flow["ready"] = not unmet
        if not shared and (root / "private" / "steer").is_dir():
            from ctx.steer import SteerError, steer_summary
            try:
                st = steer_summary(root, flow.get("act_id") or cid)
            except SteerError:
                st = None
            if st:
                flow["steer_status"] = st
        return flow

    if meta.get("drafted_from"):
        return _with_readiness(_active_flow(root, meta, body, records, prs_by_url), meta, body)

    if kind == "pr":
        spec_id = _spec_for_pr(meta, records)
        if spec_id:
            found = objects.find(root, "contribution", spec_id)
            if found is not None:
                return _with_readiness(
                    _active_flow(root, found[1], found[2], records, prs_by_url), found[1], found[2])
        if state == "merged":
            return _with_readiness(_flow("merged", "Merged", cid, []), meta, body)
        if state == "closed":
            return _with_readiness(_flow("closed", "Closed", cid, []), meta, body)
        return _with_readiness(_flow("pr", "PR open", cid, []), meta, body)

    # A draft's terminal state (merged/closed) wins, but otherwise the source
    # issue's own terminal state wins: a source closed by hand must not keep
    # offering Build through its still-open draft.
    draft = drafts.get(cid)
    if draft is not None and str(draft[0].get("state") or "").lower() in ("merged", "closed"):
        return _with_readiness(_active_flow(root, draft[0], draft[1], records, prs_by_url), draft[0], draft[1])
    if state == "merged":
        return _with_readiness(_flow("merged", "Merged", cid, []), meta, body)
    if state == "closed":
        return _with_readiness(_flow("closed", "Closed", cid, []), meta, body)
    if draft is not None:
        return _with_readiness(_active_flow(root, draft[0], draft[1], records, prs_by_url), draft[0], draft[1])
    if _is_authored_spec(meta):
        return _with_readiness(_active_flow(root, meta, body, records, prs_by_url), meta, body)
    return _with_readiness(_flow("draft", "Ready to draft", cid, ["draft"]), meta, body)


def _active_flow(root: Path, meta: dict, body: str, records: dict,
                 prs_by_url: dict | None = None) -> dict:
    """The flow for an active spec (a draft or an authored spec)."""
    from ctx import spec as specmod
    cid = str(meta.get("id") or "")
    state = str(meta.get("state") or "").lower()
    if state == "merged":
        return _flow("merged", "Merged", cid, [])
    if state == "closed":
        return _flow("closed", "Closed", cid, [])
    record = records.get(cid)
    if not specmod.is_approved(meta, body):
        flow = _flow("drafted", "Drafted", cid, ["approve"])
        failure = _failure_recovery(record, cid)
        if failure:
            flow["last_failure"] = failure
        return flow
    if _valid_build(record, meta):
        if record.get("pr_url"):
            return _published_flow(root, meta, record, prs_by_url)
        if record.get("branch"):
            return _flow("built", "Built", cid, ["publish"])
    flow = _flow("approved", "Approved", cid, ["build"])
    failure = _failure_recovery(record, cid)
    if failure:
        flow["last_failure"] = failure
    return flow


def _published_flow(root: Path, meta: dict, record: dict,
                    prs_by_url: dict | None = None) -> dict:
    cid = str(meta.get("id") or "")
    outcome = str(record.get("outcome") or "") if record else ""
    if outcome == "merged":
        return _flow("merged", "Merged", cid, [])
    if outcome == "closed":
        return _flow("closed", "Closed", cid, [])
    actions = []
    if _merge_eligible(root, meta):
        actions.append("merge")
    if _comment_eligible(root, meta) and not _is_commented(record):
        actions.append("comment")
    actions.append("address")
    flow = _flow("published", "PR opened", cid, actions)
    pr_url = str(record.get("pr_url") or "").strip().rstrip("/") if record else ""
    pr_meta = (prs_by_url or {}).get(pr_url) if pr_url else None
    unresolved = _unresolved_count(pr_meta) if pr_meta is not None else _unresolved_count(meta)
    flow["unresolved_comments"] = unresolved
    if unresolved > 0:
        label = f"Address {unresolved} comment" if unresolved == 1 else f"Address {unresolved} comments"
        for action in flow["actions"]:
            if action["key"] == "address":
                action["label"] = label
    last_addr = _last_address(record)
    if last_addr is not None:
        flow["last_address"] = last_addr
    return flow


def _is_commented(record: dict | None) -> bool:
    return bool(record) and str(record.get("commented") or "").lower() == "true"


def _is_authored_spec(meta: dict) -> bool:
    return "feature-spec" in {str(t).lower() for t in _tags(meta)}


def _valid_build(record: dict | None, meta: dict) -> bool:
    """A build only advances the stage when it is a successful record for the
    currently approved text (a failed build, or one for an older hash, does
    not count as built)."""
    if not record:
        return False
    if str(record.get("outcome") or "") == "failed":
        return False
    return str(record.get("spec_sha") or "") == str(meta.get("spec_sha") or "")


def _spec_for_pr(meta: dict, records: dict) -> str | None:
    pr_url = str(meta.get("url") or "")
    if not pr_url:
        return None
    for cid, record in records.items():
        if str(record.get("pr_url") or "") == pr_url:
            return cid
    return None


def _repo_for(root: Path, meta: dict) -> dict | None:
    found = objects.find(root, "repo", str(meta.get("repo") or ""))
    return found[1] if found else None


def _merge_eligible(root: Path, meta: dict) -> bool:
    repo_meta = _repo_for(root, meta)
    if repo_meta is None:
        return False
    return bool(autonomy.effective(root, repo_meta).get("merge_explicit"))


def _comment_eligible(root: Path, meta: dict) -> bool:
    repo_meta = _repo_for(root, meta)
    if repo_meta is None:
        return False
    if str(repo_meta.get("kind") or "") != "own":
        return False
    from ctx import safety
    if not safety.truthy(repo_meta.get("allow_comment")):
        return False
    # The comment posts on the spec's source issue number; without one it fails.
    return bool(meta.get("number"))


def _inbox_preview(path: Path, title: str) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read(1024)
    except OSError:
        return ""
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if lines and lines[0].startswith("#"):
        heading = lines[0].lstrip("#").strip()
        if heading.lower() == title.strip().lower():
            lines = lines[1:]
    text = " ".join(lines)
    if len(text) > 160:
        return text[:157].rstrip() + "…"
    return text


def list_inbox(root: Path) -> list[dict]:
    ui = _ui()
    from ctx.inbox_import import list_notes
    status, rows = list_notes(root)
    if status != "ok":
        return []
    items = []
    for row in rows:
        path = root / "inbox" / row["name"]
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append({
            "name": row["name"],
            "kind": row["kind"],
            "title": row["title"],
            "preview": _inbox_preview(path, row["title"]),
            "path": ui._rel(root, path),
            "updated": date.fromtimestamp(stat.st_mtime).isoformat(),
            "bytes": stat.st_size,
        })
    return items


def _attention(tasks: list[dict], contribs: list[dict], inbox: list[dict]) -> list[dict]:
    """One row per object. Several reasons become several labels."""
    rows: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []

    def add(otype: str, item: dict, tone: str, label: str) -> None:
        key = (otype, item.get("id") or item.get("name") or "")
        if key not in rows:
            rows[key] = {
                "tone": tone, "label": label,
                "title": item.get("title") or item.get("name") or "",
                "type": otype, "id": key[1], "labels": [(label, tone)],
            }
            order.append(key)
            return
        rows[key]["labels"].append((label, tone))
        if rows[key]["tone"] != "fail":
            rows[key]["tone"] = tone
            rows[key]["label"] = label

    for task in tasks:
        if task.get("status") == "doing":
            add("task", task, "doing", "In progress")
        elif task.get("status") == "blocked":
            add("task", task, "blocked", "Blocked")
    for contrib in contribs:
        if contrib.get("review") == "requested":
            add("contribution", contrib, "review", "Review requested")
        if contrib.get("ci") == "fail":
            add("contribution", contrib, "fail", "CI failing")
    for item in inbox:
        add("inbox", item, "inbox", "Needs triage")
    return [rows[key] for key in order]


def _factories(root: Path, runs: list[dict]) -> list[dict]:
    ui = _ui()
    from ctx.scaffold import INPUTS, _shipped_factories, factory_meta
    folder = root / "factories"
    if not folder.is_dir():
        return []
    shipped = _shipped_factories()
    out = []
    for fdir in sorted(p for p in folder.iterdir() if p.is_dir()):
        prompts = []
        pdir = fdir / "prompts"
        if pdir.is_dir():
            for path in sorted(pdir.glob("v*.md")):
                prompts.append({"version": path.stem, "path": ui._rel(root, path)})
        evals = len(list((fdir / "evals").glob("*.json"))) if (fdir / "evals").is_dir() else 0
        recent = [r for r in runs if r["factory"] == fdir.name][:5]
        meta = factory_meta(root, fdir.name)
        declared = str(meta.get("input") or "")
        out.append({
            "name": fdir.name,
            "needs": declared if declared in INPUTS else ui.FACTORY_NEEDS.get(fdir.name, "project"),
            "blurb": str(meta.get("title") or ""),
            "template": str(meta.get("template") or ""),
            "shipped": fdir.name in shipped,
            "prompts": prompts,
            "evals": evals,
            "recent_runs": recent,
        })
    return out


def _prompt_status(root: Path) -> dict[tuple[str, str], str]:
    if not db.db_path(root).exists():
        return {}
    conn = db.connect(root)
    try:
        rows = conn.execute("SELECT factory, version, status FROM prompt_versions").fetchall()
    except Exception:
        return {}
    finally:
        conn.close()
    return {(r["factory"], r["version"]): r["status"] for r in rows}


def _runs(root: Path) -> list[dict]:
    if not db.db_path(root).exists():
        return []
    conn = db.connect(root)
    try:
        _ensure_note_column(conn)
        rows = conn.execute(
            "SELECT id, factory, task_ref, project, prompt_version, mode, verdict, "
            "created, bundle_path, note FROM runs ORDER BY id DESC LIMIT 200"
        ).fetchall()
    except Exception:
        return []
    finally:
        conn.close()
    return [{
        "id": r["id"],
        "factory": r["factory"],
        "task_ref": r["task_ref"],
        "project": r["project"],
        "prompt_version": r["prompt_version"],
        "mode": r["mode"],
        "verdict": r["verdict"],
        "created": r["created"],
        "bundle_path": r["bundle_path"],
        "note": r["note"] or "",
    } for r in rows]


def _ensure_note_column(conn) -> None:
    """Older state.db files lack runs.note. Add it instead of demanding init."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    if "note" not in columns:
        conn.execute("ALTER TABLE runs ADD COLUMN note TEXT")
        conn.commit()


def run_detail(root: Path, run_id: object) -> dict:
    """One run, with the draft and the local bundle text the page may show."""
    ui = _ui()
    if not db.db_path(root).exists():
        raise ui.UiError("state.db not found — run stead init first", 404)
    try:
        rid = int(run_id)
    except (TypeError, ValueError) as exc:
        raise ui.UiError("run id must be a number") from exc
    conn = db.connect(root)
    try:
        _ensure_note_column(conn)
        row = conn.execute(
            "SELECT id, factory, task_ref, project, prompt_version, mode, verdict, "
            "created, bundle_path, output, note FROM runs WHERE id = ?", (rid,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ui.UiError(f"run not found: {rid}", 404)
    detail = {key: row[key] for key in row.keys()}
    folder = root / (row["bundle_path"] or "")
    for label, name in (("bundle", "bundle.md"), ("prompt", "prompt.md"),
                        ("draft", "output.md")):
        path = folder / name
        try:
            detail[label] = path.read_text(encoding="utf-8")[:ui.MAX_NOTE] if path.is_file() else ""
        except OSError:
            detail[label] = ""
    if not detail.get("draft"):
        detail["draft"] = row["output"] or ""
    return detail


def _needs_welcome(root: Path) -> bool:
    from ctx.onboard import needs_welcome
    return needs_welcome(root)


def _model_providers() -> list[dict]:
    from ctx.models import PROVIDER_LABELS, PROVIDERS
    return [{"id": key, "label": PROVIDER_LABELS[key]} for key in PROVIDERS]


def _hook_set(root: Path) -> bool:
    from ctx.config import hook_token
    return bool(hook_token(root))


def _accounts(root: Path) -> list[dict]:
    from ctx.accounts import AccountError, public_list
    try:
        return public_list(root)
    except AccountError:
        return []


def _current_actor(root: Path) -> str:
    from ctx.actors import current
    return current(root)


def _factory_defaults(root: Path) -> dict:
    from ctx.autonomy import factory_defaults
    return factory_defaults(root)


def _model_view(root: Path) -> dict:
    from ctx.models import public_model
    try:
        return public_model(root)
    except Exception:
        return {"configured": False, "provider": "", "name": "", "base_url": "",
                "key_set": False, "key_from": "", "key_env": "STEAD_MODEL_API_KEY"}


def _profiles_view(root: Path) -> dict:
    from ctx.models import MODEL_ROLES, profiles_view
    try:
        return profiles_view(root)
    except Exception:
        return {"profiles": {}, "roles": {r: "" for r in MODEL_ROLES},
                "legacy_build": False, "legacy_reviewer": False}


def _deployment_view(root: Path, port: int | None = None) -> dict:
    from ctx.config import ConfigError, public_view
    try:
        view = public_view(root)
    except ConfigError:
        view = {"deployment": "single", "bind": "127.0.0.1", "port": 8765, "token_set": False}
    if port:
        view["port"] = port
    return view


def _version() -> str:
    from ctx import __version__
    return __version__


def _item_repo_refs(item: dict) -> set[str]:
    """Collect repo IDs referenced by frontmatter/summary ``repo`` or ``repo:<id>`` tags."""
    refs: set[str] = set()
    raw_repo = item.get("repo")
    vals = raw_repo if isinstance(raw_repo, list) else ([raw_repo] if raw_repo else [])
    for val in vals:
        s = str(val or "").strip()
        if s:
            refs.add(s)
    for tag in _tags(item):
        t = str(tag or "").strip()
        if t.lower().startswith("repo:") and len(t) > 5:
            refs.add(t[5:].strip())
    return refs


def _project_repo_map(root: Path) -> dict[str, set[str]]:
    """Map project IDs to their linked repo IDs (from project or repo frontmatter)."""
    mapping: dict[str, set[str]] = {}
    for _path, meta, _body in objects.iter_objects(root, "project"):
        pid = str(meta.get("id") or "").strip()
        if pid:
            refs = _item_repo_refs(meta)
            if refs:
                mapping.setdefault(pid, set()).update(refs)
    for _path, meta, _body in objects.iter_objects(root, "repo"):
        rid = str(meta.get("id") or "").strip()
        proj = meta.get("project")
        projs = proj if isinstance(proj, list) else ([proj] if proj else [])
        for p in projs:
            pid = str(p or "").strip()
            if pid and rid:
                mapping.setdefault(pid, set()).add(rid)
    return mapping


def _object_visible(
    otype: str,
    item: dict,
    allowed_repos: set[str] | None,
    proj_repos: dict[str, set[str]],
) -> bool:
    """Return True when ``item`` is accessible under ``allowed_repos`` ACL."""
    if allowed_repos is None:
        return True
    if otype == "repo":
        return str(item.get("id") or "") in allowed_repos
    if otype == "actor":
        return True
    refs = _item_repo_refs(item)
    proj = item.get("project")
    projs = proj if isinstance(proj, list) else ([proj] if proj else [])
    for p in projs:
        pid = str(p or "").strip()
        if pid and pid in proj_repos:
            refs.update(proj_repos[pid])
    if otype == "project":
        pid = str(item.get("id") or "").strip()
        if pid in proj_repos:
            refs.update(proj_repos[pid])
    if refs:
        return bool(refs & allowed_repos)
    # Private unlinked documents/meetings/tasks are hidden from repo-scoped accounts;
    # explicitly public unlinked objects remain readable.
    vis = str(item.get("visibility") or "private").strip().lower()
    if otype in ("document", "meeting", "task", "project"):
        return vis == "public"
    return False


def snapshot(root: Path, port: int | None = None, session_actor: str = "", *,
             session_role: str = "admin", tls_enabled: bool = False,
             allowed_repos: set[str] | None = None) -> dict:
    """Everything the page needs, except object bodies (loaded on open)."""
    ui = _ui()
    shared = ui.shared_server(root)
    role = (session_role or "admin").strip().lower() if shared else "admin"
    proj_repos = _project_repo_map(root) if allowed_repos is not None else {}

    def _keep(otype: str, items: list[dict]) -> list[dict]:
        if allowed_repos is None:
            return items
        return [it for it in items if _object_visible(otype, it, allowed_repos, proj_repos)]

    tasks = _keep("task", _list(root, "task"))
    contribs = _keep("contribution", _list(root, "contribution"))
    pipeline = _keep("contribution", _pipeline_contribs(root))
    documents = _keep("document", _list(root, "document"))
    meetings = _keep("meeting", _list(root, "meeting"))
    repos = _keep("repo", _list(root, "repo"))
    inbox = [] if allowed_repos is not None else list_inbox(root)
    from ctx import safety, slop, writeback
    improvements = [] if allowed_repos is not None else writeback.list_improvements(root)
    slop_rules = [] if allowed_repos is not None else slop.load_custom_rules(root)
    runs = _runs(root)
    projects = _keep("project", _list(root, "project"))
    by_project: dict[str, dict[str, int]] = {}
    for task in tasks:
        bucket = by_project.setdefault(task.get("project") or "", {s: 0 for s in commands.TASK_STATUSES})
        status = task.get("status", "to-do")
        bucket[status] = bucket.get(status, 0) + 1
    for project in projects:
        project["counts"] = by_project.get(project["id"], {s: 0 for s in commands.TASK_STATUSES})

    statuses = _prompt_status(root)
    factories = _factories(root, runs)
    for item in factories:
        for prompt in item["prompts"]:
            prompt["status"] = statuses.get((item["name"], prompt["version"]), "unindexed")

    raw_timeline = __import__("ctx.stead_publish", fromlist=["timeline"]).timeline(root, limit=30)
    if allowed_repos is not None:
        raw_timeline = [
            e for e in raw_timeline
            if str(e.get("repo") or "") in allowed_repos
        ]

    from ctx import chatops, federation, onboard, otel
    mounts = [] if shared else federation.list_mounts(root)
    attention = _attention(tasks, contribs, inbox)
    open_tasks = sum(1 for t in tasks if t.get("status") != "done")
    pending = sum(1 for r in runs if r["verdict"] == "pending")
    tls_configured = bool(
        tls_enabled
        or ((os.environ.get("STEAD_TLS_CERT") or "").strip()
            and (os.environ.get("STEAD_TLS_KEY") or "").strip())
    )
    return {
        "today": date.today().isoformat(),
        "version": _version(),
        "first_run": _needs_welcome(root),
        "deployment": _deployment_view(root, port),
        "shared_server": shared,
        "session_role": role,
        "model": _model_view(root),
        "model_profiles": _profiles_view(root),
        "factory": _factory_defaults(root),
        "spend": __import__("ctx.spend", fromlist=["summarize_spend"]).summarize_spend(root),
        "factory_stopped": safety.stopped(root),
        "tls_configured": tls_configured,
        "trusted_proxies": [
            p.strip() for p in (os.environ.get("STEAD_TRUSTED_PROXIES") or "").split(",") if p.strip()
        ],
        "timeline": raw_timeline,
        "actor": _current_actor(root),
        "signed_in": session_actor,
        "actors": _list(root, "actor"),
        "accounts": _accounts(root),
        "hook": {"set": _hook_set(root)},
        "schedule": {"project": "", "platform": "windows" if sys.platform == "win32" else sys.platform},
        "counts": {
            "open_tasks": open_tasks,
            "attention": len(attention),
            "inbox": len(inbox),
            "improvements": len(improvements),
            "pending_runs": pending,
        },
        "attention": attention,
        "projects": projects,
        "tasks": tasks,
        "documents": documents,
        "meetings": meetings,
        "repos": repos,
        "contributions": contribs,
        "pipeline": pipeline,
        "inbox": inbox,
        "improvements": improvements,
        "slop_rules": slop_rules,
        "mounts": mounts,
        "factories": factories,
        "runs": runs,
        "schedule_health": _schedule_health(root),
        "ui_mode": _ui_mode(root),
        "ui_theme": _ui_theme(root),
        "demo_mode": _demo_mode(root),
        "onboarding_dismissed": _onboarding_dismissed(root),
        "onboarding_checklist": _onboarding_checklist(
            root, projects=projects, repos=repos, pipeline=pipeline,
            documents=documents, model_view=_model_view(root),
        ),
        "workspace": _workspace_info(root, shared=shared),
        "notify": __import__("ctx.notify", fromlist=["public_notify_config"]).public_notify_config(root),
        "embeddings": __import__("ctx.semantic", fromlist=["public_embeddings_config"]).public_embeddings_config(root),
        "otel": otel.public_otel_config(root),
        "chatops": chatops.chatops_status(root, tls_enabled=tls_configured),
        "optional_packs": onboard.probe_optional_packs(),
        "wiki_sync": _wiki_sync_summary(root, shared=shared),
        "backups": _list_backups(root, shared=shared, role=role),
        "choices": {
            "task_status": list(commands.TASK_STATUSES),
            "contrib_state": list(commands.CONTRIB_STATES),
            "contrib_ci": list(commands.CONTRIB_CI),
            "contrib_review": list(commands.CONTRIB_REVIEW),
            "contrib_role": list(commands.CONTRIB_ROLES),
            "method": list(commands.CONTRIB_METHODS),
            "spec_profile": list(commands.SPEC_PROFILES),
            "contrib_kind": list(commands.CONTRIB_KINDS),
            "project_status": list(ui.PROJECT_STATUSES),
            "repo_kind": list(commands.REPO_KINDS),
            "repo_status": list(commands.REPO_STATUSES),
            "forge": list(__import__("ctx.forge", fromlist=["FORGES"]).FORGES),
            "factory_trigger": ["on-demand", "watch"],
            "factory_reach": list(autonomy.REACHES),
            "factory_reach_install": list(autonomy.INSTALL_REACHES),
            "factory_input": list(__import__("ctx.scaffold", fromlist=["INPUTS"]).INPUTS),
            "factory_template": list(__import__("ctx.scaffold", fromlist=["TEMPLATES"]).TEMPLATES),
            "checks_isolation": list(__import__("ctx.isolation", fromlist=["ISOLATION_MODES"]).ISOLATION_MODES),
            "model_provider": _model_providers(),
        },
    }


def _wiki_sync_summary(root: Path, *, shared: bool = False) -> dict:
    from ctx import wiki_sync
    st = wiki_sync.wiki_sync_status(root)
    if shared:
        st["abs_wiki_dir"] = ""
        st["config"] = {**st["config"], "obsidian_vault": ""}
        for sp in st.get("spaces") or []:
            sp["abs_home_path"] = ""
    return st


def _list_backups(root: Path, *, shared: bool = False, role: str = "admin", limit: int = 20) -> list[dict]:
    """List verified backup archives in ``private/backups/`` newest-first (local/admin only)."""
    if shared or role != "admin":
        return []
    folder = root / "private" / "backups"
    if not folder.is_dir() or folder.is_symlink():
        return []
    try:
        children = list(folder.iterdir())
    except OSError:
        return []
    entries: list[tuple[float, dict]] = []
    for child in children:
        if child.is_symlink() or not child.is_file():
            continue
        name = child.name
        if not (name.endswith(".zip") or name.endswith(".zip.enc")):
            continue
        try:
            st = child.stat()
        except OSError:
            continue
        entries.append((
            st.st_mtime,
            {
                "name": name,
                "bytes": st.st_size,
                "encrypted": name.endswith(".zip.enc"),
                "modified": date.fromtimestamp(st.st_mtime).isoformat(),
            },
        ))
    entries.sort(key=lambda item: (item[0], item[1]["name"]), reverse=True)
    return [item[1] for item in entries[:limit]]


def _ui_mode(root: Path) -> str:
    from ctx.config import ui_mode
    return ui_mode(root)


def _ui_theme(root: Path) -> str:
    from ctx.config import ui_theme
    return ui_theme(root)


def _demo_mode(root: Path) -> bool:
    from ctx.config import demo_state
    return bool(demo_state(root).get("enabled"))


def _onboarding_dismissed(root: Path) -> bool:
    from ctx.config import onboarding_dismissed
    return onboarding_dismissed(root)


def _workspace_info(root: Path, *, shared: bool = False) -> dict:
    if shared:
        return {
            "root": "",
            "default_root": "",
            "is_default": False,
            "recent_roots": [],
            "is_source_checkout": False,
        }
    from ctx.config import default_workspace_path, recent_workspaces
    from ctx.onboard import is_stead_source_checkout
    resolved = root.resolve()
    saved = default_workspace_path()
    return {
        "root": str(resolved),
        "default_root": str(saved) if saved else "",
        "is_default": bool(saved and saved == resolved),
        "recent_roots": recent_workspaces(),
        "is_source_checkout": is_stead_source_checkout(resolved),
    }


def _onboarding_checklist(
    root: Path,
    *,
    projects: list[dict],
    repos: list[dict],
    pipeline: list[dict],
    documents: list[dict],
    model_view: dict,
) -> list[dict]:
    """Live onboarding progress items derived from actual workspace state."""
    has_project = bool(projects)
    has_repo_linked = any(str(r.get("code_path") or "").strip() for r in repos)
    has_spec = bool(pipeline)
    has_wiki_content = bool(repos) and (bool(documents) or bool(pipeline))
    has_executor = any(
        str(r.get("executor") or "builtin").strip() not in ("", "builtin")
        for r in repos
    )
    has_model = bool(model_view.get("configured")) or has_executor
    return [
        {
            "id": "workspace",
            "title": "Create workspace",
            "detail": "Markdown store and local SQLite index ready.",
            "done": has_project,
            "action": "home",
            "optional": False,
        },
        {
            "id": "repo",
            "title": "Link a local repo & detect checks",
            "detail": "Point a repo at its local checkout so Stead can run your tests.",
            "done": has_repo_linked,
            "action": "repos",
            "optional": False,
        },
        {
            "id": "spec",
            "title": "Open or author a feature spec",
            "detail": "Specs keep planning before code — inspect or create one in Pipeline.",
            "done": has_spec,
            "action": "pipeline",
            "optional": False,
        },
        {
            "id": "wiki",
            "title": "Browse your repo Wiki",
            "detail": "Specs, ADRs, and glossary rendered automatically from Markdown.",
            "done": has_wiki_content,
            "action": "wiki",
            "optional": False,
        },
        {
            "id": "mcp",
            "title": "Connect your IDE via MCP",
            "detail": "Copy a 1-click config for Claude Code, Cursor, Codex, or Antigravity.",
            "done": False,
            "action": "mcp",
            "optional": True,
        },
        {
            "id": "model",
            "title": "Connect a model or agent",
            "detail": "Configure an API/local model or bind a CLI agent harness.",
            "done": has_model,
            "action": "models",
            "optional": True,
        },
    ]


def _schedule_health(root: Path) -> dict:
    from ctx.schedule import job_status
    return job_status(root, limit=10)


def object_detail(root: Path, otype: str, ref: str, *,
                  allowed_repos: set[str] | None = None) -> dict:
    ui = _ui()
    if otype not in objects.TYPE_DIRS:
        raise ui.UiError("unknown object type", 404)
    found = objects.find(root, otype, ref)
    if found is None:
        raise ui.UiError(f"{otype} not found: {ref}", 404)
    path, meta, body = found
    if allowed_repos is not None:
        proj_repos = _project_repo_map(root)
        if not _object_visible(otype, meta, allowed_repos, proj_repos):
            raise ui.UiError("access denied for this repository", 403)
    detail = {
        "type": otype,
        "id": meta.get("id", path.stem),
        "title": meta.get("title", path.stem),
        "path": ui._rel(root, path),
        "updated": str(meta.get("updated") or ""),
        "content_sha": ui._content_sha(path),
        "meta": {k: v for k, v in meta.items() if k != "title"},
        "body": body,
    }
    if otype == "project":
        detail["rollup"] = _project_rollup(root, meta.get("id", path.stem))
    if otype == "contribution":
        flow = _contribution_flow(root, detail["id"])
        detail["flow"] = flow
        if flow.get("last_failure"):
            detail["last_failure"] = flow["last_failure"]
        spec_summary = _spec_summary(root, meta, body)
        if spec_summary is not None:
            detail["spec_summary"] = spec_summary
        from ctx import proof as proof_mod
        detail["proof"] = proof_mod.load_proof(root, detail["id"])
    return detail


def _project_rollup(root: Path, project_id: str) -> dict:
    counts = {status: 0 for status in commands.TASK_STATUSES}
    for _path, meta, _body in objects.iter_objects(root, "task"):
        if meta.get("project") == project_id:
            status = meta.get("status", "to-do")
            counts[status] = counts.get(status, 0) + 1
    docs = sum(1 for _p, m, _b in objects.iter_objects(root, "document")
               if m.get("project") == project_id)
    meetings = sum(1 for _p, m, _b in objects.iter_objects(root, "meeting")
                   if m.get("project") == project_id)
    runs = []
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            runs = [dict(row) for row in conn.execute(
                "SELECT id, factory, prompt_version, mode, verdict, created FROM runs "
                "WHERE project = ? ORDER BY id DESC LIMIT 5", (project_id,)).fetchall()]
        finally:
            conn.close()
    return {"counts": counts, "documents": docs, "meetings": meetings, "runs": runs}


def wiki_view(root: Path, repo: str, page: str = "", *,
              allowed_repos: set[str] | None = None) -> dict:
    ui = _ui()
    if allowed_repos is not None:
        found_repo = objects.find(root, "repo", repo or "")
        rid = str(found_repo[1].get("id") or "") if found_repo else (repo or "")
        if rid and rid not in allowed_repos:
            raise ui.UiError("access denied for this repository", 403)
    from ctx.wiki import WikiError, index, page as wiki_page
    try:
        return wiki_page(root, repo, page) if page else index(root, repo)
    except WikiError as exc:
        raise ui.UiError(str(exc)) from exc


def metrics_report(root: Path, repo: str = "", since: str = "") -> dict:
    ui = _ui()
    from ctx import metrics
    try:
        return metrics.collect(root, repo=repo or None, since=since or None)
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc


def doctor_report(root: Path, *, drift: bool = False, repo: str = "") -> dict:
    from ctx import doctor
    return doctor.run(root, drift=drift, repo=repo or None)


def search_objects(root: Path, query: str, repo: str = "", *,
                   allowed_repos: set[str] | None = None) -> list[dict]:
    ui = _ui()
    from ctx import search
    if allowed_repos is not None and repo:
        found_repo = objects.find(root, "repo", repo)
        rid = str(found_repo[1].get("id") or repo) if found_repo else repo
        if rid not in allowed_repos:
            return []
    try:
        hits = search.search(root, query, repo=repo or None)
    except ValueError as exc:
        raise ui.UiError(str(exc)) from exc
    if allowed_repos is None:
        return hits
    proj_repos = _project_repo_map(root)
    filtered: list[dict] = []
    for hit in hits:
        otype = str(hit.get("type") or "")
        oid = str(hit.get("id") or "")
        found = objects.find(root, otype, oid) if otype in objects.TYPE_DIRS else None
        meta = found[1] if found else hit
        if _object_visible(otype, meta, allowed_repos, proj_repos):
            filtered.append(hit)
    return filtered
