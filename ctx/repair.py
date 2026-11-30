"""Automated CI failure log fetching and repair helper (`stead repair`).

Reads failing PR check logs via the read-only ``gh`` CLI and feeds them into
the existing resumable build loop on the PR's build branch.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ctx import factory, objects, safety
from ctx.publish import PublishError, _run

_RUN_ID_RE = re.compile(r"/actions/runs/(\d+)")
MAX_CI_LOG_CHARS = 8000


class RepairError(Exception):
    pass


def fetch_failed_ci_logs(code: Path, branch: str, *, runner=None,
                         repo_meta: dict | None = None) -> dict:
    """Fetch failing CI check logs for the PR/MR on ``branch`` (read-only)."""
    run = safety.safe_runner(runner or _run)
    if repo_meta is not None:
        from ctx import forge
        adapter = forge.adapter_for_repo(repo_meta)
        if adapter.kind != "github":
            try:
                return adapter.fetch_ci_logs(code, branch=branch, runner=run)
            except (forge.ForgeError, PublishError) as exc:
                raise RepairError(str(exc)) from exc
    try:
        raw = run(["gh", "pr", "checks", branch, "--json", "name,state,bucket,link"], code)
        checks = json.loads(raw) if raw.strip() else []
    except (PublishError, json.JSONDecodeError) as exc:
        raise RepairError(f"could not read PR checks for {branch}: {exc}") from exc
    if not isinstance(checks, list):
        raise RepairError("unexpected PR checks payload")

    failed = [
        c for c in checks
        if isinstance(c, dict)
        and (str(c.get("bucket") or "").lower() == "fail"
             or str(c.get("state") or "").upper() in {"FAILURE", "ERROR", "TIMED_OUT"})
    ]
    if not failed:
        return {"failed_checks": [], "log": ""}

    run_ids: list[str] = []
    for item in failed:
        link = str(item.get("link") or "")
        match = _RUN_ID_RE.search(link)
        if match and match.group(1) not in run_ids:
            run_ids.append(match.group(1))

    chunks: list[str] = []
    for rid in run_ids[:3]:
        try:
            log_text = run(["gh", "run", "view", rid, "--log-failed"], code)
        except PublishError as exc:
            chunks.append(f"# Run {rid}: could not fetch log ({exc})")
            continue
        if log_text.strip():
            chunks.append(f"=== Run {rid} failed log ===\n{log_text.strip()}")

    combined = "\n\n".join(chunks)
    if len(combined) > MAX_CI_LOG_CHARS:
        combined = "...(truncated)...\n" + combined[-MAX_CI_LOG_CHARS:]
    return {
        "failed_checks": [str(c.get("name") or "check") for c in failed],
        "run_ids": run_ids,
        "log": combined,
    }


def repair_ci(root: Path, contribution_ref: str, *, push: bool = True,
              progress=None, runner=None) -> dict:
    """Fetch failing CI logs for ``contribution_ref`` and run a resumable repair build."""
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise RepairError(f"contribution not found: {contribution_ref}")
    _path, spec, _body = found
    repo_id = str(spec.get("repo") or "").strip()
    repo_found = objects.find(root, "repo", repo_id) if repo_id else None
    if repo_found is None:
        raise RepairError(f"repo not found for {contribution_ref}")
    _rpath, repo_meta, _rbody = repo_found
    code = Path(repo_meta.get("code_path") or "")
    if not repo_meta.get("code_path") or not code.is_dir():
        raise RepairError("set the repo code_path to a local checkout before repairing CI")
    code = code.resolve()
    branch = factory.branch_for(spec)

    if progress:
        progress(f"fetching failed CI logs for {branch}")
    ci_info = fetch_failed_ci_logs(code, branch, runner=runner, repo_meta=repo_meta)
    if not ci_info["failed_checks"]:
        return {
            "ok": True,
            "repaired": False,
            "contribution": spec["id"],
            "branch": branch,
            "failed_checks": [],
            "message": "no failing CI checks found",
        }

    # Write the fetched CI log to a local run artifact so the resumable build
    # can pick it up deterministically without mutating the spec's approved body.
    note_dir = root / "factories" / "feature-builder" / "runs"
    note_dir.mkdir(parents=True, exist_ok=True)
    log_file = note_dir / f"ci-repair-{spec['id']}.log"
    log_file.write_text(ci_info["log"] or "CI failed with no log output.", encoding="utf-8")

    from ctx import agent
    if progress:
        progress(f"found {len(ci_info['failed_checks'])} failing check(s); starting repair build")
    repair_ctx = (
        f"Failed checks: {', '.join(ci_info['failed_checks'])}\n\n"
        + (ci_info["log"] or "CI failed with no log output.")
    )
    result = agent.build(
        root, spec["id"], resume=True, publish=push, progress=progress,
        repair_context=repair_ctx,
    )
    from ctx import events as events_mod
    try:
        events_mod.record_event(
            root, "repair_completed", target=str(spec["id"]),
            repo=str(spec.get("repo") or ""),
            summary=f"repaired CI ({', '.join(ci_info['failed_checks'][:3])})",
        )
    except OSError:
        pass  # best-effort event log; repair already completed
    return {
        "ok": True,
        "repaired": True,
        "contribution": spec["id"],
        "branch": branch,
        "failed_checks": ci_info["failed_checks"],
        "log_file": log_file.relative_to(root).as_posix(),
        "build": result,
    }
