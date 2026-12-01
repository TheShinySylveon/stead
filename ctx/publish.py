"""Open a pull request from an isolated branch. Never merge. Never push default.

feature-builder assembly stays local. Publish is a separate, explicit step.
It pushes the spec's deterministic build branch (`stead/<number>-<slug>`, never
the checkout's current branch), only when that branch has commits ahead of the
default. A draft is the default. A normal pull request is allowed when the repo
ceiling is `pr` or `merge`. Merging is `stead factory merge`, and only when the
repo file says so.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from ctx import factory, objects, safety
from ctx.autonomy import AutonomyError, effective, permit


class PublishError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _proof_walkthrough_block(root: Path, cid: str, repo_meta: dict) -> str:
    """Build a DLP-scrubbed collapsible Verification & Walkthrough block for ``kind: own`` PRs."""
    if repo_meta.get("kind") != "own":
        return ""
    from ctx import proof as proof_mod, writeback
    proof_rec = proof_mod.load_proof(root, cid)
    verified = proof_rec if (proof_rec and proof_rec.get("ok") is True) else None
    walkthrough_md = writeback.latest_review_walkthrough(root, cid)
    if not verified and not walkthrough_md:
        return ""
    parts: list[str] = []
    if verified:
        lines = [
            "### Acceptance Proof-of-Work",
            f"- Status: verified (`ok: true`, `exit_code: {verified.get('exit_code', 0)}`, `duration_ms: {verified.get('duration_ms', 0)}`)",
            f"- Command SHA: `{verified.get('command_sha', '')}`",
        ]
        if verified.get("command"):
            lines.append(f"- Command: `{verified['command']}`")
        if verified.get("commit"):
            lines.append(f"- Commit: `{verified['commit']}`")
        excerpt = str(verified.get("output_excerpt") or "").strip()
        if excerpt:
            lines.append("")
            lines.append("```text")
            lines.append(excerpt)
            lines.append("```")
        parts.append("\n".join(lines))
    if walkthrough_md:
        parts.append("### Review Walkthrough\n" + walkthrough_md)
    inner = "\n\n".join(parts)
    block = (
        "<details>\n"
        "<summary>Verification & Walkthrough</summary>\n\n"
        f"{inner}\n\n"
        "</details>"
    )
    return safety.redact_secrets(block)


def publish(root: Path, contribution_ref: str, *, runner=None,
            code: Path | None = None, include_proof: bool = False) -> dict:
    """Push an isolated branch and open a pull request. Raises PublishError.

    ``code`` names the checkout whose branch is published; a worktree build
    passes its worktree here."""
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise PublishError(f"contribution not found: {contribution_ref}")
    _path, spec, _body = found
    if spec.get("kind") != "issue" or not factory.enabled(spec):
        raise PublishError("publish runs from an enabled issue (stead-build "
                           "label or feature-spec tag)")
    repo = objects.find(root, "repo", spec.get("repo") or "")
    if repo is None:
        raise PublishError(f"repo not found: {spec.get('repo')!r}")
    _repo_path, repo_meta, _repo_body = repo
    policy = effective(root, repo_meta)
    try:
        reach = permit(policy, None)
    except AutonomyError as exc:
        raise PublishError(str(exc)) from exc
    if reach in ("ghost", "shadow"):
        raise PublishError(
            f"this repo's ceiling is {reach}. Raise it before opening a pull request.")
    if code is None:
        code = Path(repo_meta.get("code_path") or "")
        if not repo_meta.get("code_path") or not code.is_dir():
            raise PublishError(
                "set the repo code_path to a local checkout before publishing")
        code = code.resolve()
    if code.resolve() == root.resolve():
        raise PublishError("code_path must be the project checkout, not this Stead repo")
    run = safety.safe_runner(runner or _run)
    default = (repo_meta.get("default_branch") or "main").strip()
    # Always the spec's deterministic build branch, never the checkout's
    # current branch: worktree builds made "the checkout is on another branch"
    # a supported state, and publishing HEAD could push an unrelated branch.
    branch = factory.branch_for(spec)
    if not _git(run, code, ["branch", "--list", branch]).strip():
        raise PublishError(
            f"build branch {branch} does not exist. Run `stead build` first.")
    ahead = _git(run, code, ["rev-list", "--count", f"{default}..{branch}"]).strip()
    if not ahead.isdigit() or int(ahead) < 1:
        raise PublishError(
            f"{branch} has no commits ahead of {default}. Nothing to publish.")
    from ctx.forge import ForgeError, adapter_for_repo
    try:
        adapter = adapter_for_repo(repo_meta)
    except ForgeError as exc:
        raise PublishError(str(exc)) from exc
    if adapter.kind == "local":
        raise PublishError("repo uses forge: local — remote publish is disabled")
    if reach == "spec":
        from ctx.autonomy import spec_rung_violations
        changed_raw = _git(run, code, ["diff", "--name-only", "--no-renames", "-z", f"{default}...{branch}"])
        changed = [part for part in changed_raw.split("\x00") if part]
        bad = spec_rung_violations(changed)
        if bad:
            raise PublishError(
                "repo ceiling is `spec` (docs/spec PRs only), but branch modifies "
                f"non-doc file(s): {', '.join(bad[:5])}. Raise ceiling to `build`/`pr` to publish code."
            )
    _git(run, code, ["push", "-u", "origin", f"{branch}:{branch}"])
    from ctx import writeback
    existing_url = writeback.contribution_pr_url(root, contribution_ref)
    if existing_url:
        reused = _existing_open_pr_url(adapter, code, branch, run)
        if reused:
            return {
                "reach": reach,
                "repo": str(repo_meta.get("id") or ""),
                "branch": branch,
                "base": default,
                "url": reused,
                "merged": False,
                "updated": True,
            }
    number = spec.get("number")
    title = spec.get("title") or branch
    link = f"Tracks #{number}." if number else "No issue number on the spec."
    if repo_meta.get("kind") == "own" and number:
        link = f"Closes #{number}."
    body = (
        f"{link}\n\n"
        "Opened by Stead from an isolated branch. A person reviews.\n"
        "This command does not merge. `stead factory merge` is separate, and "
        "only when this repo says reach: merge."
    )
    changed = []
    deleted = []
    for line in _git(run, code, ["diff", "--name-status", f"{default}..{branch}"]).splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status, path = parts[0].strip(), parts[-1].strip()
        if not path:
            continue
        if status.startswith("D"):
            deleted.append(path)
        else:
            changed.append(path)
    tests = [path for path in changed if safety.is_test_path(path)]
    tests_deleted = [path for path in deleted if safety.is_test_path(path)]
    ci = [path for path in changed + deleted if safety.is_ci_path(path)]
    if tests:
        body += ("\n\nThis branch touches tests (the repo allows it):\n"
                 + "\n".join(f"- {path}" for path in tests[:20]))
    if tests_deleted:
        body += ("\n\nThis branch deletes tests (the repo allows it):\n"
                 + "\n".join(f"- {path}" for path in tests_deleted[:20]))
    if ci:
        body += ("\n\nThis branch touches CI config (the repo allows it):\n"
                 + "\n".join(f"- {path}" for path in ci[:20]))
    proof_included = False
    if include_proof and repo_meta.get("kind") == "own":
        cid = str(spec.get("id") or contribution_ref)
        pw_block = _proof_walkthrough_block(root, cid, repo_meta)
        if pw_block:
            body += "\n\n" + pw_block
            proof_included = True
    reused_existing = False
    try:
        url = adapter.create_pr(
            code, base=default, head=branch, title=title, body=body,
            draft=(reach == "draft-pr"), runner=run,
        )
    except (ForgeError, PublishError) as exc:
        if _is_existing_pr_error(str(exc)):
            reused = _existing_open_pr_url(adapter, code, branch, run)
            if reused:
                url = reused
                reused_existing = True
            else:
                raise PublishError(str(exc)) from exc
        else:
            raise PublishError(str(exc)) from exc
    if not reused_existing:
        try:
            from ctx import events
            events.record_event(
                root, "pr_opened", target=str(spec.get("id") or ""),
                repo=str(repo_meta.get("id") or ""),
                summary=f"Opened PR on {branch}",
            )
        except Exception:
            pass  # best-effort event log; PR is already opened
    return {
        "reach": reach,
        "repo": str(repo_meta.get("id") or ""),
        "branch": branch,
        "base": default,
        "url": url,
        "merged": False,
        "updated": reused_existing,
        "proof_included": proof_included,
    }


_EXISTING_PR_MARKERS = (
    "already exists",
    "already open",
    "a pull request for branch",
    "another open merge request",
)


def _is_existing_pr_error(message: str) -> bool:
    low = (message or "").lower()
    return any(marker in low for marker in _EXISTING_PR_MARKERS)


def _existing_open_pr_url(adapter, code: Path, branch: str, run) -> str:
    try:
        pr = adapter.view_pr(code, branch=branch, runner=run)
    except Exception:
        return ""
    if not isinstance(pr, dict):
        return ""
    state = str(pr.get("state") or "").strip().upper()
    url = str(pr.get("url") or "").strip()
    if state in ("OPEN", "OPENED") and url:
        return url
    return ""


def _git(run, code: Path, args: list[str]) -> str:
    if args and args[0] == "push":
        dest = args[-1].split(":")[-1]
        if dest in {"main", "master"}:
            raise PublishError("refusing a push whose destination is a default branch name")
    return run(["git", *args], code)


def _run(argv: list[str], cwd: Path) -> str:
    try:
        done = subprocess.run(
            argv, cwd=cwd, check=True, capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise PublishError(detail or f"{argv[0]} failed") from exc
    except FileNotFoundError as exc:
        raise PublishError(f"{argv[0]} is not installed") from exc
    return done.stdout or ""
