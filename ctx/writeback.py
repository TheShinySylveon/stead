"""Close the loop: a delivered build updates the context it came from.

Two kinds of write-back, deliberately separated:

- **Facts** (this module): on a successful build, record the outcome as a
  versioned ``build-record`` document, mark the contribution merged when it
  merged, and close tasks that point at it. These need no review.
- **Interpretation** (decisions, glossary): the build may only *propose* these
  as inbox notes. A person triages them into documents. An agent never quietly
  rewrites the context later builds depend on.

The record is a normal markdown object, so git versions it and the wiki and the
next bundle can read it. The SQLite ``runs`` table stays a rebuildable index.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, datetime, UTC
from pathlib import Path

from ctx import db, frontmatter, objects

RECORD_TAG = "build-record"
REVIEW_TAG = "review-record"


class WritebackError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _repo_of(root: Path, contribution_ref: str):
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise WritebackError(f"contribution not found: {contribution_ref}")
    _path, meta, _body = found
    repo = objects.find(root, "repo", meta.get("repo") or "")
    return meta, (repo[1] if repo else {})


def spec_sha_of(root: Path, contribution_ref: str) -> str:
    """The approval hash of the contribution body, if the contribution exists.

    Build records carry this so attempt gating can key on *approved content*
    (re-approval changes the hash and grants a fresh attempt), not on the
    contribution id."""
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        return ""
    from ctx import spec as spec_approval
    return spec_approval.body_hash(
        found[2],
        str(found[1].get("acceptance") or ""),
        profile=str(found[1].get("profile") or "standard").strip().lower(),
    )


def _max_step(result: dict, key: str) -> int:
    """The largest per-step value (e.g. prompt_chars) in a build result, or 0.
    A spike in the prompt size is the early sign of context truncation."""
    logs = result.get("step_logs") or []
    return max((int(s.get(key) or 0) for s in logs if isinstance(s, dict)),
               default=0)


def record_delivery(root: Path, contribution_ref: str, result: dict,
                    run_id: object = None) -> dict:
    """Write the factual record and update linked statuses. Returns the doc id."""
    contrib, repo_meta = _repo_of(root, contribution_ref)
    repo_id = str(repo_meta.get("id") or contrib.get("repo") or "repo")
    merged = bool(result.get("merged"))
    today = date.today().isoformat()
    updated: list[str] = []
    if merged:
        updated = _apply_merged(root, contribution_ref)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-z0-9]+", "-",
                  (contrib.get("title") or contribution_ref).lower()).strip("-") or "build"
    folder = root / "context" / "documents"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"build-{slug[:40]}-{stamp}"
    path = folder / f"{name}.md"
    n = 2
    while path.exists():
        path = folder / f"{name}-{n}.md"
        n += 1
    doc_id = f"document-{path.stem}"
    outcome = "merged" if merged else ("published" if result.get("published") else "committed")
    title = f"Build: {contrib.get('title') or contribution_ref} ({outcome})"
    meta = {
        "id": doc_id, "type": "document", "title": title[:200],
        "created": today, "updated": today, "status": "active",
        "tags": [RECORD_TAG, f"repo:{repo_id}"],
        "outcome": outcome,
        # "committed" is mechanical; "correct" is the hand-checked rubric verdict
        # (criteria actually satisfied). Unset until a person marks it, so a
        # build that merely committed reads as unverified, not a success.
        "correct": "unverified",
        "contribution": str(contrib.get("id") or contribution_ref),
        "spec_sha": spec_sha_of(root, contribution_ref),
        "checks_mode": str(result.get("checks_mode") or "none"),
        "elapsed_seconds": str(result.get("elapsed_seconds") or 0),
        "repair_rounds": str(result.get("repair_rounds") or 0),
        "chars_sent": str(result.get("chars_sent") or 0),
        "chars_received": str(result.get("chars_received") or 0),
        "latency_ms": str(result.get("latency_ms") or 0),
        "max_prompt_chars": str(_max_step(result, "prompt_chars")),
        "max_reply_chars": str(_max_step(result, "reply_chars")),
        "tokens_in": str(result.get("tokens_in") or 0),
        "tokens_out": str(result.get("tokens_out") or 0),
        "cost_usd": str(result.get("cost_usd") or 0),
        "diff_lines": str(result.get("diff_lines") or 0),
        "files": list(result.get("files") or []),
        "leftovers": list(result.get("leftovers") or []),
        "tests_touched": list(result.get("tests_touched") or []),
        "tests_deleted": list(result.get("tests_deleted") or []),
    }
    if result.get("branch"):
        meta["branch"] = result["branch"]
    if result.get("commit"):
        meta["commit"] = result["commit"]
    if result.get("prompt_version"):
        meta["prompt_version"] = str(result["prompt_version"])
    if result.get("steer_count"):
        meta["steer_count"] = str(int(result["steer_count"]))
    if result.get("amended_spec_sha"):
        meta["amended_spec_sha"] = str(result["amended_spec_sha"])
    if result.get("pr_url"):
        meta["pr_url"] = result["pr_url"]
    if result.get("pr_checks_error"):
        meta["pr_checks_error"] = str(result["pr_checks_error"]).splitlines()[0][:200]
    if result.get("comment") and isinstance(result["comment"], dict):
        meta["comment_url"] = result["comment"].get("url") or ""
        if result["comment"].get("skipped"):
            meta["comment_skipped"] = str(result["comment"].get("reason") or "")[:200]
    if result.get("comment_error"):
        meta["comment_error"] = str(result["comment_error"])[:500]
    if repo_meta.get("project"):
        meta["project"] = repo_meta["project"]
    if run_id is not None:
        meta["source_run"] = str(run_id)
    from ctx.actors import stamp as actor_stamp
    actor_stamp(root, meta)
    body = _record_body(contrib, result, outcome)
    objects.write_object(root, "document", path, meta, body)
    return {"id": doc_id, "path": path.relative_to(root).as_posix(),
            "outcome": outcome, "updated": updated}


def _record_body(contrib: dict, result: dict, outcome: str) -> str:
    lines = [f"# Build record: {contrib.get('title') or contrib.get('id')}", "",
             f"Outcome: **{outcome}**.", ""]
    if result.get("branch"):
        lines.append(f"- branch: `{result['branch']}`")
    if result.get("commit"):
        lines.append(f"- commit: `{result['commit']}`")
    if result.get("pr_url"):
        lines.append(f"- pull request: {result['pr_url']}")
    if result.get("merged_url"):
        lines.append(f"- merged: {result['merged_url']}")
    if result.get("pr_checks_error"):
        lines.append("- PR checks did not go green during the wait. Check the pull request for current status.")
    if result.get("checks"):
        lines.append(f"- local checks: `{result['checks']}` ({result.get('checks_mode', 'host')})")
    if result.get("files"):
        lines.append("- files: " + ", ".join(f"`{p}`" for p in result["files"]))
    if result.get("deleted"):
        lines.append("- deleted: " + ", ".join(f"`{p}`" for p in result["deleted"]))
    if result.get("leftovers"):
        lines.append("- removed untracked leftovers: "
                     + ", ".join(f"`{p}`" for p in result["leftovers"]))
    if result.get("tests_touched"):
        lines.append("- tests touched: " + ", ".join(f"`{p}`" for p in result["tests_touched"]))
    if result.get("tests_deleted"):
        lines.append("- tests deleted: " + ", ".join(f"`{p}`" for p in result["tests_deleted"]))
    if result.get("steer_count"):
        lines.append(f"- operator steers applied: {result['steer_count']}")
    if result.get("amended_spec_sha"):
        lines.append(f"- amended_spec_sha: `{result['amended_spec_sha']}`")
    if result.get("summary"):
        lines += ["", "## Summary (model)", "", str(result["summary"]).strip()]
    lines += [
        "",
        "Factual record written by Stead on delivery. Interpretive notes "
        + "(decisions, glossary) are proposed to the inbox for a person to triage.",
        "",
    ]
    return "\n".join(lines)


def record_failure(root: Path, contribution_ref: str, error, *,
                   branch: str = "", elapsed: float = 0.0,
                   checks_mode: str = "none", reason: str = "build") -> dict:
    """A failed build writes a record too, so metrics has a failure rate and
    the watch loop can tell a delivered branch from a failed one."""
    contrib, repo_meta = _repo_of(root, contribution_ref)
    repo_id = str(repo_meta.get("id") or contrib.get("repo") or "repo")
    today = date.today().isoformat()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-z0-9]+", "-",
                  (contrib.get("title") or contribution_ref).lower()).strip("-") or "build"
    folder = root / "context" / "documents"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"build-{slug[:40]}-{stamp}"
    path = folder / f"{name}.md"
    n = 2
    while path.exists():
        path = folder / f"{name}-{n}.md"
        n += 1
    doc_id = f"document-{path.stem}"
    title = f"Build: {contrib.get('title') or contribution_ref} (failed)"
    meta = {
        "id": doc_id, "type": "document", "title": title[:200],
        "created": today, "updated": today, "status": "active",
        "tags": [RECORD_TAG, f"repo:{repo_id}"],
        "outcome": "failed",
        "contribution": str(contrib.get("id") or contribution_ref),
        "spec_sha": spec_sha_of(root, contribution_ref),
        "error_class": type(error).__name__,
        "reason": reason,
        "checks_mode": str(checks_mode or "none"),
        "elapsed_seconds": str(elapsed or 0),
    }
    if branch:
        meta["branch"] = branch
    if repo_meta.get("project"):
        meta["project"] = repo_meta["project"]
    from ctx.actors import stamp as actor_stamp
    actor_stamp(root, meta)
    body = (f"# Build record: {contrib.get('title') or contrib.get('id')}\n\n"
            f"Outcome: **failed** ({reason}).\n\n"
            f"```\n{str(error)[:2000]}\n```\n\n"
            "The model's work in progress, if any, was committed to the build "
            "branch and the checkout returned to the default branch. The full "
            "transcript is in the run directory under factories/feature-builder/runs/.\n")
    objects.write_object(root, "document", path, meta, body)
    return {"id": doc_id, "path": path.relative_to(root).as_posix(),
            "outcome": "failed"}


def record_review(root: Path, contribution_ref: str, result: dict) -> dict:
    """Write the independent reviewer's verdict as a versioned document."""
    contrib, repo_meta = _repo_of(root, contribution_ref)
    repo_id = str(repo_meta.get("id") or contrib.get("repo") or "repo")
    today = date.today().isoformat()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-z0-9]+", "-",
                  (contrib.get("title") or contribution_ref).lower()).strip("-") or "review"
    folder = root / "context" / "documents"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"review-{slug[:40]}-{stamp}"
    path = folder / f"{name}.md"
    n = 2
    while path.exists():
        path = folder / f"{name}-{n}.md"
        n += 1
    doc_id = f"document-{path.stem}"
    verdict = str(result.get("verdict") or "reject")
    title = f"Review: {contrib.get('title') or contribution_ref} ({verdict})"
    criteria_items = result.get("criteria") or []
    static_items = result.get("static_findings") or []
    met_count = sum(1 for c in criteria_items if isinstance(c, dict) and c.get("status") == "met")
    meta = {
        "id": doc_id, "type": "document", "title": title[:200],
        "created": today, "updated": today, "status": "active",
        "tags": [REVIEW_TAG, f"repo:{repo_id}"],
        "verdict": verdict,
        "contribution": str(contrib.get("id") or contribution_ref),
        "reason": str(result.get("reason") or "")[:500],
        "reviewer_model": str(result.get("model") or ""),
        "reviewer_independent": "true" if result.get("independent") else "false",
        "same_model": "true" if result.get("same_model") else "false",
        "criteria_met": str(met_count),
        "criteria_total": str(len(criteria_items)),
        "static_findings": str(len(static_items)),
        "truncated": "true" if result.get("truncated") else "false",
    }
    if repo_meta.get("project"):
        meta["project"] = repo_meta["project"]
    from ctx.actors import stamp as actor_stamp
    actor_stamp(root, meta)
    note = ("A separate model invocation reviewed the approved spec against the\n"
            "branch diff. It is an independent pass, not a guarantee.\n")
    if result.get("model") == "static-check":
        note = "Deterministic static diff checks rejected this change before calling a model.\n"
    elif not result.get("independent") or result.get("same_model"):
        note = ("The review ran on the builder's model: no distinct reviewer\n"
                "endpoint is configured (`stead model set --review`). It is a\n"
                "fresh context, not an independent model.\n")
    sections = [
        f"# Independent review: {contrib.get('title') or contrib.get('id')}\n",
        f"Verdict: **{verdict}**.\n",
        f"{str(result.get('reason') or '').strip()}\n",
    ]
    if static_items:
        s_lines = [f"- [{f.get('severity', 'advisory')}] `{f.get('rule', '')}`: {f.get('detail', '')}"
                   for f in static_items if isinstance(f, dict)]
        if s_lines:
            sections.append("## Static diff checks\n\n" + "\n".join(s_lines) + "\n")
    if criteria_items:
        c_lines = [
            f"- [{'x' if c.get('status') == 'met' else ' '}] {c.get('criterion', '')}"
            + (f" — {c.get('evidence')}" if c.get("evidence") else "")
            for c in criteria_items if isinstance(c, dict)
        ]
        if c_lines:
            sections.append("## Acceptance criteria check\n\n" + "\n".join(c_lines) + "\n")
    walkthrough_items = result.get("walkthrough") or []
    if walkthrough_items:
        w_lines = []
        for step in walkthrough_items:
            if not isinstance(step, dict):
                continue
            layer = str(step.get("layer") or "core")
            risk = str(step.get("risk") or "low")
            w_title = str(step.get("title") or layer)
            w_summary = str(step.get("summary") or "").strip()
            w_files = ", ".join(f"`{f}`" for f in (step.get("files") or []) if f)
            line = f"- **[{layer} | {risk}] {w_title}**"
            if w_files:
                line += f" ({w_files})"
            if w_summary:
                line += f": {w_summary}"
            w_lines.append(line)
        if w_lines:
            sections.append("## Walkthrough\n\n" + "\n".join(w_lines) + "\n")
    sections.append(note)
    body = "\n".join(sections)
    objects.write_object(root, "document", path, meta, body)
    return {"id": doc_id, "path": path.relative_to(root).as_posix(),
            "verdict": verdict}


def latest_review_record(root: Path, contribution_ref: str):
    """The newest review-record document for one contribution, or None."""
    wanted = _canonical_contribution_id(root, contribution_ref)
    candidates = {wanted, str(contribution_ref or "")}
    found = []
    for path, meta, body in objects.iter_objects(root, "document"):
        raw_tags = meta.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = [raw_tags]
        tags = {str(t).lower() for t in raw_tags}
        if REVIEW_TAG not in tags:
            continue
        if str(meta.get("contribution") or "") not in candidates:
            continue
        found.append((path, meta, body))
    found.sort(key=lambda item: (str(item[1].get("created") or ""),
                                 _record_order(item[0])), reverse=True)
    return found[0] if found else None


def latest_review_walkthrough(root: Path, contribution_ref: str) -> str:
    """Return the ``## Walkthrough`` section bullets from the latest review-record, or ''."""
    latest = latest_review_record(root, contribution_ref)
    if latest is None:
        return ""
    _path, _meta, body = latest
    lines = (body or "").splitlines()
    out: list[str] = []
    active = False
    for line in lines:
        stripped = line.strip()
        if not active:
            if stripped.lower() == "## walkthrough":
                active = True
            continue
        if stripped.startswith("## "):
            break
        if out and stripped and not stripped.startswith(("-", "*")):
            break
        if out or stripped:
            if stripped.startswith(("-", "*")):
                out.append(line)
    return "\n".join(out).strip()


_STAMP_RE = re.compile(r"(\d{8}T\d{6}Z)(?:-(\d+))?$")


def _record_order(path: Path) -> tuple[str, int]:
    """Sort key for build records: the UTC stamp in the file name, then the
    same-second collision counter (`-2`, `-3`). `created` is only a date, so
    two records from one day would tie on it."""
    match = _STAMP_RE.search(path.stem)
    if match is None:
        return ("", 0)
    return (match.group(1), int(match.group(2) or 1))


def _records_for_branch(root: Path, repo_id: str, branch: str) -> list[dict]:
    """Every build record for one branch, oldest first."""
    found = []
    for path, meta, _body in objects.iter_objects(root, "document"):
        tags = {str(t).lower() for t in (meta.get("tags") or [])}
        if RECORD_TAG not in tags or f"repo:{repo_id}".lower() not in tags:
            continue
        if meta.get("branch") != branch:
            continue
        found.append((_record_order(path), meta))
    found.sort(key=lambda item: item[0])
    return [meta for _order, meta in found]


def record_for_branch(root: Path, repo_id: str, branch: str) -> dict | None:
    """The newest build record for one branch, whatever its outcome.

    Branch names are deterministic per spec, so one name can carry several
    attempts: a delivered build, then a rebuild that failed or was killed. The
    branch holds the latest attempt, so the latest record is the one that
    describes it. The watch loop and the build use this to tell 'already
    built' from 'failed here'."""
    records = _records_for_branch(root, repo_id, branch)
    return records[-1] if records else None


def delivered_record_for_branch(root: Path, repo_id: str,
                                branch: str) -> dict | None:
    """The newest delivered (not failed) build record for one branch. Merge
    pins to its commit, so a later failed attempt never unpins a merge."""
    for meta in reversed(_records_for_branch(root, repo_id, branch)):
        if str(meta.get("outcome") or "") != "failed":
            return meta
    return None


def _apply_merged(root: Path, contribution_ref: str) -> list[str]:
    """Mark the contribution merged and close linked tasks. Returns what changed."""
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        return []
    _path, contrib, _body = found
    updated: list[str] = []
    if contrib.get("state") != "merged":
        _patch(root, "contribution", contribution_ref, {"state": "merged"})
        updated.append(contribution_ref)
    # A drafted spec merges; the raw issue it came from closes. On an own repo
    # the PR said "Closes #N", so GitHub closed it too, and sync (which fetches
    # open issues only) would never see that. Elsewhere the PR only tracks the
    # issue, so it stays open.
    linked = {contribution_ref, str(contrib.get("id") or "")}
    source_ref = str(contrib.get("drafted_from") or "")
    if source_ref:
        linked.add(source_ref)
        source = objects.find(root, "contribution", source_ref)
        repo = objects.find(root, "repo", str(contrib.get("repo") or ""))
        own = repo is not None and repo[1].get("kind") == "own"
        if source is not None and own and source[1].get("state") == "open":
            _patch(root, "contribution", source_ref, {"state": "closed"})
            updated.append(source_ref)
    for path, meta, _body in objects.iter_objects(root, "task"):
        related = meta.get("related") or []
        if isinstance(related, str):
            related = [related]
        if linked & {str(r) for r in related}:
            if meta.get("status") != "done":
                _patch(root, "task", meta.get("id") or path.stem, {"status": "done"})
                updated.append(str(meta.get("id") or path.stem))
    return updated


def _canonical_contribution_id(root: Path, contribution_ref: str) -> str:
    found = objects.find(root, "contribution", contribution_ref)
    if found is not None:
        return str(found[1].get("id") or contribution_ref)
    return str(contribution_ref or "")


def _latest_record(root: Path, contribution_ref: str, *, delivered_only: bool = False):
    """The newest build record for one contribution."""
    wanted = _canonical_contribution_id(root, contribution_ref)
    candidates = {wanted, str(contribution_ref or "")}
    found = []
    for path, meta, body in objects.iter_objects(root, "document"):
        raw_tags = meta.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = [raw_tags]
        tags = {str(t).lower() for t in raw_tags}
        if RECORD_TAG not in tags:
            continue
        if str(meta.get("contribution") or "") not in candidates:
            continue
        if delivered_only and str(meta.get("outcome") or "") == "failed":
            continue
        found.append((path, meta, body))
    found.sort(key=lambda item: (str(item[1].get("created") or ""),
                                 _record_order(item[0])), reverse=True)
    return found[0] if found else None


def mark_merged(root: Path, contribution_ref: str, *, url: str = "",
                head_sha: str = "") -> dict:
    """`stead factory merge` updates the existing build record to merged (it
    does not write a second one) and applies the linked statuses. A human
    merge is reconciled later by sync, not here."""
    updated = _apply_merged(root, contribution_ref)
    latest = (_latest_record(root, contribution_ref, delivered_only=True)
              or _latest_record(root, contribution_ref))
    if latest is not None:
        path, meta, _body = latest
        fields = {"outcome": "merged"}
        if url:
            fields["merged_url"] = url
        recorded = str(meta.get("commit") or "")
        if head_sha and recorded:
            fields["human_edits"] = human_edits(root, meta, head_sha)
        _patch(root, "document", meta.get("id") or path.stem, fields)
    return {"outcome": "merged", "updated": updated}


def mark_published(root: Path, repo_id: str, branch: str, url: str) -> dict | None:
    """`stead factory publish` (run on its own, after a build) points the
    branch's delivered record at the pull request, so `sync github` can
    reconcile the merge later. `build --publish` writes the url into the new
    record itself and does not come through here."""
    meta = delivered_record_for_branch(root, repo_id, branch)
    if meta is None or not url:
        return None
    fields = {"pr_url": url}
    if str(meta.get("outcome") or "") == "committed":
        fields["outcome"] = "published"
    _patch(root, "document", str(meta.get("id") or ""), fields)
    return {"id": meta.get("id"), **fields}


def mark_commented(root: Path, contribution_ref: str) -> None:
    """Mark the newest delivered build record for a spec as commented, so the
    cockpit pipeline stops offering the (idempotent) comment action."""
    latest = (_latest_record(root, contribution_ref, delivered_only=True)
              or _latest_record(root, contribution_ref))
    if latest is not None:
        _patch(root, "document", str(latest[1].get("id") or latest[0].stem),
               {"commented": "true"})


def record_address(root: Path, contribution_ref: str, result: dict) -> dict | None:
    """Persist a compact post-address summary on the newest build record.

    Also decrements any cached ``unresolved_comments`` count on the matching
    PR contribution when threads were resolved and pushed, so the cockpit
    badge updates immediately before the next ``sync github``."""
    summary = {
        "commit": str(result.get("commit") or ""),
        "branch": str(result.get("branch") or ""),
        "pushed": bool(result.get("pushed")),
        "resolved": int(result.get("resolved") or 0),
        "files": [str(f) for f in (result.get("files") or [])][:20],
        "pr_url": str(result.get("pr_url") or ""),
        "addressed_comments": [
            {
                "path": str(c.get("path") or ""),
                "line": c.get("line") if c.get("line") not in (None, "") else "",
                "summary": str(c.get("summary") or "")[:120],
            }
            for c in (result.get("addressed_comments") or [])[:10]
            if isinstance(c, dict)
        ],
    }
    latest = (_latest_record(root, contribution_ref, delivered_only=True)
              or _latest_record(root, contribution_ref))
    if latest is not None:
        _patch(root, "document", str(latest[1].get("id") or latest[0].stem),
               {"last_address": json.dumps(summary, separators=(",", ":"))})
    pr_url = summary["pr_url"].strip().rstrip("/")
    if summary["pushed"] and summary["resolved"] > 0 and pr_url:
        for path, meta, _body in objects.iter_objects(root, "contribution"):
            if str(meta.get("kind") or "") != "pr":
                continue
            if str(meta.get("url") or "").strip().rstrip("/") != pr_url:
                continue
            raw = meta.get("unresolved_comments")
            if raw not in (None, ""):
                try:
                    prev = max(0, int(str(raw).strip()))
                except ValueError:
                    prev = 0
                _patch(root, "contribution", str(meta.get("id") or path.stem),
                       {"unresolved_comments": str(max(0, prev - summary["resolved"]))})
            break
    return summary


def contribution_pr_url(root: Path, contribution_ref: str) -> str:
    """The PR URL on the newest delivered build record for a contribution, or ""."""
    latest = _latest_record(root, contribution_ref, delivered_only=True)
    if latest is not None and latest[1].get("pr_url"):
        return str(latest[1].get("pr_url") or "")
    any_rec = _latest_record(root, contribution_ref)
    return str(any_rec[1].get("pr_url") or "") if any_rec else ""


def _git_out(code: Path, args: list[str], stdin: str | None = None) -> str | None:
    """stdout of one local git command with hooks/fsmonitor disabled, or None."""
    from ctx import safety
    try:
        with safety.hooks_disabled() as hooks_dir:
            argv = safety.disable_hooks(["git", *args], hooks_dir)
            done = subprocess.run(argv, cwd=code, input=stdin,
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _patch_id(code: Path, old: str, new: str) -> str | None:
    """A stable id for the change from ``old`` to ``new`` that ignores line
    numbers, so the same change on a newer base gets the same id."""
    diff = _git_out(code, ["diff", "--no-color", "--no-ext-diff", old, new])
    if diff is None:
        return None
    if not diff.strip():
        return ""
    out = _git_out(code, ["patch-id", "--stable"], stdin=diff)
    return out.split()[0] if out and out.split() else None


def only_base_merges(code: Path, recorded: str, head: str) -> bool | None:
    """Whether every commit between the build's commit and the PR head is a
    clean merge of the base branch (GitHub's "Update branch").

    True: the branch only took in the base, so its own change is still the
    build's. False: a commit on the branch line added or changed something, a
    merge resolved a conflict differently, or history was rewritten. None:
    it can't be told from the local checkout (missing objects, git error).

    The PR head may exist only on GitHub, so its objects are fetched first
    (best effort, objects only; nothing is pushed)."""
    _git_out(code, ["fetch", "-q", "origin", head])
    for sha in (recorded, head):
        if _git_out(code, ["cat-file", "-e", f"{sha}^{{commit}}"]) is None:
            return None
    if _git_out(code, ["merge-base", "--is-ancestor", recorded, head]) is None:
        return False
    rows = _git_out(code, ["rev-list", "--first-parent", "--parents", f"{recorded}..{head}"])
    if rows is None:
        return None
    for row in rows.splitlines():
        shas = row.split()
        if not shas:
            continue
        commit, parents = shas[0], shas[1:]
        if len(parents) != 2:
            return False  # a commit made on the branch itself
        branch_side, base_side = parents
        fork = _git_out(code, ["merge-base", branch_side, base_side])
        if fork is None:
            return None
        before = _patch_id(code, fork.strip(), branch_side)
        after = _patch_id(code, base_side, commit)
        if before is None or after is None:
            return None
        if before != after:
            return False
    return True


def _code_for(root: Path, meta: dict) -> Path | None:
    for tag in meta.get("tags") or []:
        text = str(tag)
        if not text.lower().startswith("repo:"):
            continue
        found = objects.find(root, "repo", text[len("repo:"):])
        if found is None:
            continue
        code_path = str(found[1].get("code_path") or "")
        if code_path and Path(code_path).is_dir():
            return Path(code_path)
    return None


def human_edits(root: Path, meta: dict, head: str) -> str:
    """Return "true" when the merged PR head carries changes the build did not make.

    A different head SHA alone is not enough: under a strict up-to-date rule
    nearly every PR is updated from the base before merge, and that merge is
    not an edit. When the local checkout can't tell, a different head counts
    as an edit, as before."""
    recorded = str(meta.get("commit") or "")
    if not head or not recorded or head == recorded:
        return "false"
    code = _code_for(root, meta)
    clean = only_base_merges(code, recorded, head) if code is not None else None
    return "false" if clean else "true"


def mark_correct(root: Path, record_ref: str, correct: bool, rule: str = "") -> dict:
    """Record the hand-check verdict for one build record.

    ``committed`` is mechanical (a change was produced); ``correct`` is the
    correctness-rubric verdict — every acceptance criterion actually satisfied,
    fail-before/pass-after holds, CI green. It is set by a person, never by the
    build, so an unmarked build cannot masquerade as a success.

    When ``rule`` is given (a description of the deterministic check that would
    have caught the failure), it is proposed to the inbox as a candidate
    anti-slop rule for a person to triage — the "mistake becomes a check" loop.
    """
    found = objects.find(root, "document", record_ref)
    if found is None:
        raise WritebackError(f"build record not found: {record_ref}")
    path, meta, _body = found
    tags = {str(t).lower() for t in (meta.get("tags") or [])}
    if RECORD_TAG not in tags:
        raise WritebackError(f"{record_ref} is not a build record")
    verdict = "true" if correct else "false"
    _patch(root, "document", meta.get("id") or path.stem, {"correct": verdict})
    result = {"id": meta.get("id") or path.stem, "correct": verdict}
    if rule and rule.strip():
        rec_id = str(meta.get("id") or path.stem)
        raw_rule = rule.strip()
        note = propose_note(
            root, "rule",
            f"Anti-slop rule from {rec_id}",
            raw_rule, source=rec_id)
        result["rule_note"] = note["path"]
        try:
            _parse_slop_rule_change(
                raw_rule, title=f"Anti-slop rule from {rec_id}", source=rec_id)
            change_text = raw_rule
        except WritebackError:
            change_text = (
                "# Fill in a regex pattern before accepting\n"
                f"pattern: \nextensions: *\nhard: true\nmessage: {raw_rule}\n"
            )
        imp = propose_improvement(
            root, "slop-rule",
            f"Anti-slop rule from {rec_id}",
            raw_rule,
            change_text,
            source=rec_id,
        )
        result["improvement_path"] = imp["path"]
    return result


def reconcile_records(root: Path, view_pr) -> dict:
    """Reconcile build records against live PR state. READ-ONLY: view_pr(url)
    returns the gh pr view JSON ({state, headRefOid, ...}) or None. A merged PR
    updates the record's outcome and flags human edits (the head carries
    changes beyond the recorded commit; merges of the base branch don't
    count); a closed-unmerged PR becomes 'closed'. This is how a human merge
    under the pr ceiling reaches the ledger."""
    reconciled: list[str] = []
    for path, meta, _body in objects.iter_objects(root, "document"):
        tags = {str(t).lower() for t in (meta.get("tags") or [])}
        if RECORD_TAG not in tags:
            continue
        pr_url = meta.get("pr_url")
        if not pr_url:
            continue
        if str(meta.get("outcome") or "") in ("merged", "closed", "failed"):
            continue
        try:
            data = view_pr(pr_url)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        state = str(data.get("state") or "").upper()
        fields: dict = {}
        if state == "MERGED":
            fields["outcome"] = "merged"
            fields["human_edits"] = human_edits(root, meta, str(data.get("headRefOid") or ""))
            if data.get("mergedAt"):
                fields["merged_at"] = str(data.get("mergedAt"))
            contrib_ref = str(meta.get("contribution") or "")
            if contrib_ref:
                _apply_merged(root, contrib_ref)
        elif state == "CLOSED":
            fields["outcome"] = "closed"
        else:
            continue  # still open; nothing to reconcile yet
        _patch(root, "document", meta.get("id") or path.stem, fields)
        reconciled.append(str(meta.get("id") or path.stem))
    return {"reconciled": len(reconciled), "ids": reconciled}


def reconcile_pr_state(root: Path, view_pr, repos: list[str] | None = None) -> dict:
    """Reconcile cached open PR contributions against live PR state. READ-ONLY:
    view_pr(url) returns the gh pr view JSON ({state, ...}) or None. A merged or
    closed PR stops showing as open, so the contribution list stays honest.

    ``repos`` (OWNER/NAME, the resolved sync scope) limits which cached PRs are
    checked; an empty/None scope means every repo."""
    scope = {n.lower() for n in (repos or [])}
    reconciled: list[str] = []
    for path, meta, _body in objects.iter_objects(root, "contribution"):
        if str(meta.get("kind") or "") != "pr":
            continue
        if str(meta.get("state") or "") != "open":
            continue
        pr_url = str(meta.get("url") or "")
        if not pr_url:
            continue
        if scope and _pr_owner_name(pr_url).lower() not in scope:
            continue
        try:
            data = view_pr(pr_url)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        state = str(data.get("state") or "").upper()
        if state == "MERGED":
            new_state = "merged"
        elif state == "CLOSED":
            new_state = "closed"
        else:
            continue
        _patch(root, "contribution", meta.get("id") or path.stem, {"state": new_state})
        reconciled.append(str(meta.get("id") or path.stem))
    return {"reconciled": len(reconciled), "ids": reconciled}


def _pr_owner_name(url: str) -> str:
    """OWNER/NAME from a GitHub PR/issue url, or "" when it can't be read."""
    url = (url or "").rstrip("/")
    for prefix in ("https://github.com/", "http://github.com/", "github.com/"):
        if url.startswith(prefix):
            parts = url[len(prefix):].split("/")
            if len(parts) >= 2:
                return f"{parts[0]}/{parts[1]}"
    return ""


def issue_started(root: Path, issue_id: str) -> bool:
    """Whether a cached issue has local work: a drafted spec, an approval, or a
    build record. A 'started' issue is kept (and flagged) when GitHub closes it;
    an unstarted one is safe to drop from the cache."""
    found = objects.find(root, "contribution", issue_id)
    if found is not None and found[1].get("spec_sha"):
        return True
    draft_ids: list[str] = []
    for _path, meta, _body in objects.iter_objects(root, "contribution"):
        if str(meta.get("drafted_from") or "") == issue_id:
            draft_ids.append(str(meta.get("id") or ""))
            if meta.get("spec_sha"):
                return True
    if draft_ids:
        return True
    linked = {issue_id, *draft_ids}
    for _path, meta, _body in objects.iter_objects(root, "document"):
        tags = {str(t).lower() for t in (meta.get("tags") or [])}
        if RECORD_TAG in tags and str(meta.get("contribution") or "") in linked:
            return True
    return False


def reconcile_issue_state(root: Path, view_issue, repos: list[str] | None = None) -> dict:
    """Reconcile cached open issues against live GitHub state. READ-ONLY:
    ``view_issue(url)`` returns ``gh issue view --json state`` or None.

    An issue GitHub closed is dropped from the cache when it was never started
    (no draft, approval, or build record). A started issue is marked closed so it
    stays visible and can be deleted deliberately. ``repos`` limits the scope
    exactly like reconcile_pr_state."""
    scope = {n.lower() for n in (repos or [])}
    removed: list[str] = []
    closed: list[str] = []
    for path, meta, _body in objects.iter_objects(root, "contribution"):
        if str(meta.get("kind") or "") != "issue":
            continue
        tags = {str(t).lower() for t in (meta.get("tags") or [])}
        if meta.get("drafted_from") or "feature-spec" in tags:
            continue  # a local spec (authored or drafted), not a cached GitHub issue
        if str(meta.get("state") or "") != "open":
            continue
        url = str(meta.get("url") or "")
        if not url:
            continue
        if scope and _pr_owner_name(url).lower() not in scope:
            continue
        try:
            data = view_issue(url)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if str(data.get("state") or "").upper() != "CLOSED":
            continue
        issue_id = str(meta.get("id") or path.stem)
        if issue_started(root, issue_id):
            _patch(root, "contribution", issue_id, {"state": "closed"})
            closed.append(issue_id)
        else:
            path.unlink(missing_ok=True)
            removed.append(issue_id)
    return {"removed": removed, "closed": closed}


def _patch(root: Path, otype: str, ref: str, fields: dict) -> None:
    found = objects.find(root, otype, ref)
    if found is None:
        return
    path, meta, body = found
    meta.update(fields)
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    objects.write_object(root, str(meta.get("type") or "document"), path, meta, body)


def prior_records(root: Path, repo_id: str, limit: int = 5) -> list[tuple[Path, dict, str]]:
    """Recent *delivered* build records for one repo, newest first. Failed
    records are excluded: their raw error and check output must not become
    trusted-looking context for the next build."""
    found = []
    for path, meta, body in objects.iter_objects(root, "document"):
        tags = {str(t).lower() for t in (meta.get("tags") or [])}
        if RECORD_TAG not in tags or f"repo:{repo_id}".lower() not in tags:
            continue
        if str(meta.get("outcome") or "") == "failed":
            continue
        found.append((path, meta, body))
    found.sort(key=lambda item: str(item[1].get("created") or ""), reverse=True)
    return found[:limit]


def build_failure_attempts(root: Path, repo_id: str, spec_sha: str) -> int:
    """How many build-class failures exist for one approved spec hash.

    A build-class failure (protocol, gate, checks, budget, tamper, build)
    consumes the spec's single automatic attempt; an infrastructure failure
    (the model was down or timed out) does not. Keyed on the approval hash, so
    re-approval grants a fresh attempt."""
    count = 0
    for _path, meta, _body in objects.iter_objects(root, "document"):
        tags = {str(t).lower() for t in (meta.get("tags") or [])}
        if RECORD_TAG not in tags or f"repo:{repo_id}".lower() not in tags:
            continue
        if str(meta.get("outcome") or "") != "failed":
            continue
        if str(meta.get("reason") or "build") == "infrastructure":
            continue
        if spec_sha and str(meta.get("spec_sha") or "") == spec_sha:
            count += 1
    return count


def propose_note(root: Path, kind: str, title: str, text: str,
                 source: str = "") -> dict:
    """An interpretive proposal goes to the inbox, not into context/."""
    kind = (kind or "decision").strip().lower()
    if kind not in {"decision", "glossary", "rule"}:
        raise WritebackError("propose kind must be decision, glossary, or rule")
    title = (title or "").strip()
    text = (text or "").strip()
    if not title or not text:
        raise WritebackError("a proposal needs a title and text")
    folder = root / "inbox"
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or kind
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"propose-{kind}-{slug[:40]}-{stamp}.md"
    n = 2
    while path.exists():
        path = folder / f"propose-{kind}-{slug[:40]}-{stamp}-{n}.md"
        n += 1
    body = (f"# Proposed {kind}: {title}\n\n{text}\n\n"
            f"Proposed by a build{(' from ' + source) if source else ''}. "
            "Triage into context/documents/ if it is worth keeping.\n")
    path.write_text(body, encoding="utf-8")
    return {"path": path.relative_to(root).as_posix(), "kind": kind, "title": title}


# --- improvements ------------------------------------------------------------
# A first-class "propose an improvement" channel: the model proposes a concrete
# change (an eval case, a prompt, or a code change), and a person accepts
# (applies it), rejects, or edits it in the cockpit's Improvements tab. Data
# types (eval-case, prompt) are applied directly; code is filed as a task so it
# goes through the normal build/PR containment. Nothing is applied without a
# person.

IMPROVEMENT_TYPES = ("eval-case", "pipeline-eval", "prompt", "code", "slop-rule")


def _safe_component(value: str, label: str) -> str:
    """A single safe path component. ``re.sub`` rewrites anything outside
    ``[A-Za-z0-9._-]`` to ``-`` (the same transform the existing slugifiers use,
    and what CodeQL recognizes as a sanitizer); if that changes the value, or it
    is empty or ``.``/``..``, it is refused. The sanitized form is returned, so a
    proposal name, factory, or slug cannot escape the store."""
    value = (value or "").strip()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", value)
    if not value or value in {".", ".."} or safe != value:
        raise WritebackError(f"{label} is not a safe name: {value!r}")
    return safe


def propose_improvement(root: Path, improvement_type: str, title: str,
                        rationale: str, change: str, source: str = "",
                        factory: str = "feature-builder") -> dict:
    """Write a structured improvement proposal to inbox/ for a person to accept,
    reject, or edit. Never writes into context/ or the checkout on its own."""
    improvement_type = (improvement_type or "").strip().lower()
    if improvement_type not in IMPROVEMENT_TYPES:
        raise WritebackError(
            f"improvement type must be one of {', '.join(IMPROVEMENT_TYPES)}")
    title = (title or "").strip()
    change = (change or "").strip()
    if not title or not change:
        raise WritebackError("an improvement needs a title and a change")
    folder = root / "inbox"
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "improvement"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"propose-improvement-{slug[:40]}-{stamp}.md"
    n = 2
    while path.exists():
        path = folder / f"propose-improvement-{slug[:40]}-{stamp}-{n}.md"
        n += 1
    meta = {"kind": "improvement", "improvement_type": improvement_type,
            "factory": factory, "status": "proposed", "title": title}
    if source:
        meta["source"] = source
    body = (f"# {title}\n\n## Rationale\n\n{(rationale or '').strip()}\n\n"
            f"## Change\n\n{change}\n")
    path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
    return {"path": path.relative_to(root).as_posix(), "kind": "improvement",
            "improvement_type": improvement_type, "title": title}


def _improvement_section(body: str, heading: str) -> str:
    """The text under a ``## Heading`` in a proposal body, or ``''``.

    ``## Change`` is always the final section in a proposal, so capture through
    EOF without stopping at nested ``## `` headings inside a proposed prompt."""
    lines = (body or "").splitlines()
    target = f"## {heading.lower()}"
    is_final = heading.lower() == "change"
    out: list[str] = []
    active = False
    for line in lines:
        stripped = line.strip().lower()
        if not active:
            if stripped == target:
                active = True
            continue
        if not is_final and stripped.startswith("## "):
            break
        out.append(line)
    return "\n".join(out).strip()


def list_improvements(root: Path) -> list[dict]:
    """Structured rows for every improvement proposal in inbox/."""
    folder = root / "inbox"
    if not folder.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(folder.glob("propose-improvement-*.md")):
        try:
            meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append({
            "name": path.name,
            "improvement_type": meta.get("improvement_type") or "code",
            "factory": meta.get("factory") or "feature-builder",
            "status": meta.get("status") or "proposed",
            "source": meta.get("source") or "",
            "title": meta.get("title") or path.stem,
            "rationale": _improvement_section(body, "rationale"),
            "change": _improvement_section(body, "change"),
        })
    return rows


def _load_improvement(root: Path, name: str) -> tuple[Path, dict, str]:
    name = _safe_component(name, "improvement name")
    path = root / "inbox" / name
    if not path.is_file() or not name.startswith("propose-improvement-"):
        raise WritebackError(f"improvement not found: {name}")
    meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
    return path, meta, body


def accept_improvement(root: Path, name: str) -> dict:
    """Apply one proposal: eval-case writes an eval JSON, prompt writes a new
    prompt version, code files a task. The proposal note is then removed."""
    path, meta, body = _load_improvement(root, name)
    itype = meta.get("improvement_type") or "code"
    title = meta.get("title") or path.stem
    rationale = _improvement_section(body, "rationale")
    change = _improvement_section(body, "change")
    factory = _safe_component(meta.get("factory") or "feature-builder", "factory")
    result: dict = {"name": name, "improvement_type": itype, "title": title}
    if itype == "pipeline-eval":
        result["path"] = _write_pipeline_eval(root, factory, title, rationale, change)
    elif itype == "eval-case":
        pipeline_payload = _parse_pipeline_eval_json(change)
        if pipeline_payload is not None:
            result["path"] = _write_pipeline_eval(root, factory, title, rationale, change)
        else:
            result["path"] = _write_eval_case(root, factory, title, rationale, change)
    elif itype == "slop-rule":
        from ctx import slop
        rule_obj = _parse_slop_rule_change(
            change,
            title=title,
            rationale=rationale,
            source=str(meta.get("source") or ""),
        )
        saved = slop.add_custom_rule(root, rule_obj)
        result["path"] = slop.rules_path(root).relative_to(root).as_posix()
        result["rule"] = saved
    elif itype == "prompt":
        result["path"] = _write_prompt(root, factory, change)
        from ctx import models as models_mod
        try:
            result["eval_check"] = models_mod.check_eval_files(root, factory)
        except Exception:
            result["eval_check"] = None
    else:  # code (and any future code-adjacent type) -> a task for the human
        result["path"] = _file_improvement_task(root, title, rationale, change,
                                                meta.get("source") or "")
    path.unlink()
    try:
        from ctx import events as events_mod
        events_mod.record_event(
            root, "improvement_accepted",
            target=str(result.get("path") or name),
            summary=f"accepted {itype} improvement: {title}",
            visibility="private",
        )
    except OSError:
        pass  # best-effort event log; improvement already applied
    return result


def reject_improvement(root: Path, name: str, reason: str = "") -> dict:
    """Dismiss a proposal. The reason is recorded in the return for the UI."""
    path, meta, _body = _load_improvement(root, name)
    title = str(meta.get("title") or path.stem)
    itype = str(meta.get("improvement_type") or "code")
    clean_reason = (reason or "").strip()[:500]
    path.unlink()
    try:
        from ctx import events as events_mod
        events_mod.record_event(
            root, "improvement_rejected",
            target=name,
            summary=f"rejected {itype} improvement: {title}" + (f" ({clean_reason})" if clean_reason else ""),
            visibility="private",
        )
    except OSError:
        pass  # best-effort event log; proposal already removed
    return {"name": name, "rejected": True, "reason": clean_reason}


def edit_improvement(root: Path, name: str, change: str) -> dict:
    """Replace the ``## Change`` section of a proposal (the cockpit Edit button)."""
    path, meta, body = _load_improvement(root, name)
    title = meta.get("title") or path.stem
    rationale = _improvement_section(body, "rationale")
    new_body = (f"# {title}\n\n## Rationale\n\n{rationale}\n\n"
                f"## Change\n\n{(change or '').strip()}\n")
    path.write_text(frontmatter.dumps(meta, new_body), encoding="utf-8")
    return {"name": name, "change": (change or "").strip()}


def _parse_slop_rule_change(change: str, *, title: str = "", rationale: str = "",
                            source: str = "") -> dict:
    from ctx import slop
    text = (change or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "custom-rule").lower()).strip("-")
    if len(slug) < 2 or not slug[0].isalnum():
        slug = "custom-rule"
    default_id = slug[:64].rstrip("-_") or "custom-rule"
    if len(default_id) < 2:
        default_id = "custom-rule"
    payload: dict | None = None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WritebackError(f"invalid slop-rule JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise WritebackError("slop-rule JSON must be an object")
        payload = dict(parsed)
    else:
        kv: dict[str, str] = {}
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or ":" not in stripped:
                continue
            key, val = stripped.split(":", 1)
            k = key.strip().lower()
            if k in {"id", "pattern", "extensions", "message", "hard", "source"}:
                kv[k] = val.strip()
        if kv.get("pattern"):
            payload = {}
            if kv.get("id"):
                payload["id"] = kv["id"]
            payload["pattern"] = kv["pattern"]
            if kv.get("message"):
                payload["message"] = kv["message"]
            if "extensions" in kv:
                raw_ext = kv["extensions"].strip()
                if not raw_ext or raw_ext == "*":
                    payload["extensions"] = ["*"]
                else:
                    payload["extensions"] = [e.strip() for e in raw_ext.split(",") if e.strip()]
            if "hard" in kv:
                hv = kv["hard"].strip().lower()
                if hv in {"true", "1", "yes", "on"}:
                    payload["hard"] = True
                elif hv in {"false", "0", "no", "off"}:
                    payload["hard"] = False
                else:
                    raise WritebackError(f"invalid slop-rule hard boolean: {kv['hard']!r}")
            if kv.get("source"):
                payload["source"] = kv["source"]
    if payload is None:
        raise WritebackError(
            "slop-rule change must be JSON {id, extensions, pattern, message, hard} "
            "or include 'pattern: <regex>'"
        )
    if not payload.get("id"):
        payload["id"] = default_id
    if "extensions" not in payload:
        payload["extensions"] = ["*"]
    if "hard" not in payload:
        payload["hard"] = True
    if not payload.get("message"):
        payload["message"] = (rationale or title or "").strip()[:300]
    if source and not payload.get("source"):
        payload["source"] = source
    try:
        return slop.validate_custom_rule(payload)
    except ValueError as exc:
        raise WritebackError(str(exc)) from exc


def _parse_pipeline_eval_json(change: str) -> dict | None:
    text = (change or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()
    if not text.startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict) and isinstance(parsed.get("files"), dict) and "checks" in parsed:
        return parsed
    return None


def _write_pipeline_eval(root: Path, factory: str, title: str, rationale: str,
                         change: str) -> str:
    payload = _parse_pipeline_eval_json(change)
    if payload is None:
        raise WritebackError(
            "pipeline-eval change must be a JSON object with 'files' (dict) and 'checks' (str)"
        )
    slug = _safe_component(
        re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "case", "title")
    pdir = root / "factories" / factory / "evals" / "pipeline"
    pdir.mkdir(parents=True, exist_ok=True)
    path = pdir / f"pipeline-{slug}.json"
    n = 2
    while path.exists():
        path = pdir / f"pipeline-{slug}-{n}.json"
        n += 1
    case = {
        "id": path.stem,
        "title": str(payload.get("title") or title),
        "spec": str(payload.get("spec") or rationale or title),
        "checks": str(payload.get("checks") or ""),
        "max_diff_lines": int(payload.get("max_diff_lines") or 80),
        "expected_checks": bool(payload.get("expected_checks", True)),
        "human_accepted": payload.get("human_accepted", True),
        "files": payload.get("files") or {},
        "candidate_files": payload.get("candidate_files") or {},
    }
    if isinstance(payload.get("eval_tests"), dict):
        case["eval_tests"] = payload["eval_tests"]
    path.write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
    return path.relative_to(root).as_posix()


def _write_eval_case(root: Path, factory: str, title: str, rationale: str,
                     change: str) -> str:
    slug = _safe_component(
        re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "case", "title")
    fdir = root / "factories" / factory / "evals"
    fdir.mkdir(parents=True, exist_ok=True)
    path = fdir / f"eval-{slug}.json"
    n = 2
    while path.exists():
        path = fdir / f"eval-{slug}-{n}.json"
        n += 1
    case = {"id": path.stem, "factory": factory, "title": title,
            "input": rationale or title, "pass_criteria": change}
    path.write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
    if db.db_path(root).is_file():
        conn = db.connect(root)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO evals (id, factory, title, input, pass_criteria, path) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (case["id"], factory, case["title"], case["input"], case["pass_criteria"],
                 path.relative_to(root).as_posix()),
            )
            conn.commit()
        finally:
            conn.close()
    return path.relative_to(root).as_posix()


def _write_prompt(root: Path, factory: str, change: str) -> str:
    pdir = root / "factories" / factory / "prompts"
    pdir.mkdir(parents=True, exist_ok=True)
    best = 0
    for p in pdir.glob("v*.md"):
        m = re.match(r"v(\d+)\.md$", p.name)
        if m:
            best = max(best, int(m.group(1)))
    path = pdir / f"v{best + 1}.md"
    path.write_text(change.strip() + "\n", encoding="utf-8")
    if db.db_path(root).is_file():
        conn = db.connect(root)
        try:
            has_prod = conn.execute(
                "SELECT 1 FROM prompt_versions WHERE factory = ? AND status = 'production' LIMIT 1",
                (factory,),
            ).fetchone()
            status = "retired" if has_prod else "production"
            conn.execute(
                "INSERT OR REPLACE INTO prompt_versions (factory, version, status, path, created) "
                "VALUES (?, ?, ?, ?, ?)",
                (factory, path.stem, status, path.relative_to(root).as_posix(), date.today().isoformat()),
            )
            conn.commit()
        finally:
            conn.close()
    return path.relative_to(root).as_posix()


def _file_improvement_task(root: Path, title: str, rationale: str, change: str,
                           source: str) -> str:
    project = _resolve_project(root, source)
    if project is None:
        raise WritebackError(
            "could not resolve a project for this code improvement (no source "
            "build record, or its repo has no project). File it by hand.")
    slug = _safe_component(
        re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "improvement", "title")
    task_id = f"task-{slug}"
    n = 2
    while (root / "context" / "tasks" / f"{task_id.removeprefix('task-')}.md").exists():
        task_id = f"task-{slug}-{n}"
        n += 1
    stem = task_id.removeprefix("task-")
    today = date.today().isoformat()
    meta = {"id": task_id, "type": "task", "title": title, "created": today,
            "updated": today, "status": "to-do", "project": project}
    body = (f"# {title}\n\n## Rationale\n\n{rationale}\n\n## Change\n\n{change}\n")
    path = root / "context" / "tasks" / f"{stem}.md"
    objects.write_object(root, "task", path, meta, body)
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            conn.execute(
                "INSERT INTO tasks (id, title, project, status, path, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_id, title, project, "to-do",
                 path.relative_to(root).as_posix(), today, today))
            conn.commit()
        finally:
            conn.close()
    return path.relative_to(root).as_posix()


def _resolve_project(root: Path, source: str) -> str | None:
    if not source:
        return None
    found = objects.find(root, "document", source) or objects.find(root, "contribution", source)
    if found is None:
        return None
    _path, meta, _body = found
    repo_id = str(meta.get("repo") or "")
    if not repo_id:
        for tag in meta.get("tags") or []:
            if str(tag).lower().startswith("repo:"):
                repo_id = str(tag)[5:]
                break
    if repo_id:
        rfound = objects.find(root, "repo", repo_id)
        if rfound is not None:
            project = rfound[1].get("project")
            if project:
                return str(project)
    return None
