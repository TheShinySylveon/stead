"""Pluggable forge adapter boundary (#238).

Isolates GitHub-specific ``gh`` CLI calls behind a minimal adapter interface so
GitLab (``glab``), Gitea/Forgejo, or local-only git checkouts can be targeted
without duplicating pipeline, containment, or confirmation-gating logic.

GitHub (``gh``) remains the zero-dependency default.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, urlparse

FORGES = ("github", "gitlab", "forgejo", "local")


class ForgeError(Exception):
    pass


class ForgeAdapter(Protocol):
    kind: str

    def create_pr(self, code: Path, *, base: str, head: str, title: str,
                  body: str, draft: bool, runner) -> str:
        """Create a pull/merge request and return its URL."""

    def comment_issue(self, code: Path, *, number: int, body: str, runner) -> str:
        """Post a comment on an upstream issue."""

    def view_pr(self, code: Path, *, branch: str, runner) -> dict:
        """Inspect the open PR/MR for a branch."""

    def merge_pr(self, code: Path, *, number: int, method: str,
                 expected_sha: str, runner) -> str:
        """Merge a verified PR/MR."""

    def fetch_ci_logs(self, code: Path, *, branch: str, runner) -> dict:
        """Return failed checks and trimmed failure logs for a branch."""

    def create_issue(self, code: Path, *, repo_slug: str, title: str,
                     body: str, labels: list[str], runner) -> str:
        """Create an upstream issue and return raw CLI output containing its URL."""

    def check_branch_protection(self, code: Path, *, default_branch: str, runner) -> bool:
        """Return True if the default branch enforces required checks/protection."""


class GitHubCliAdapter:
    """Default zero-dependency adapter backed by the open-source ``gh`` CLI."""

    kind = "github"

    def create_pr(self, code: Path, *, base: str, head: str, title: str,
                  body: str, draft: bool, runner) -> str:
        argv = [
            "gh", "pr", "create",
            "--base", base, "--head", head,
            "--title", title, "--body", body,
        ]
        if draft:
            argv.append("--draft")
        return str(runner(argv, code)).strip()

    def comment_issue(self, code: Path, *, number: int, body: str, runner) -> str:
        return str(runner(["gh", "issue", "comment", str(number), "--body", body], code)).strip()

    def view_pr(self, code: Path, *, branch: str, runner) -> dict:
        raw = runner([
            "gh", "pr", "view", branch, "--json",
            "number,url,state,isDraft,baseRefName,headRefName,headRefOid,statusCheckRollup",
        ], code)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ForgeError("could not parse gh pr view output") from exc
        if not isinstance(data, dict):
            raise ForgeError("unexpected gh pr view payload")
        return data

    def merge_pr(self, code: Path, *, number: int, method: str,
                 expected_sha: str, runner) -> str:
        flag = {"squash": "--squash", "rebase": "--rebase"}.get(method, "--merge")
        argv = ["gh", "pr", "merge", str(number), flag]
        if expected_sha:
            argv += ["--match-head-commit", expected_sha]
        return str(runner(argv, code)).strip()

    def fetch_ci_logs(self, code: Path, *, branch: str, runner) -> dict:
        raw = str(runner(["gh", "pr", "checks", branch, "--json", "name,state,link"], code))
        try:
            checks = json.loads(raw or "[]")
        except json.JSONDecodeError:
            checks = []
        failed = [
            c for c in checks
            if isinstance(c, dict)
            and str(c.get("state") or "").upper() in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "FAIL")
        ]
        if not failed:
            return {"failed_checks": [], "log": ""}
        log_chunks: list[str] = []
        for chk in failed[:3]:
            name = str(chk.get("name") or "check")
            link = str(chk.get("link") or "")
            run_id = ""
            if "/runs/" in link:
                tail = link.split("/runs/", 1)[1]
                run_id = tail.split("/", 1)[0].split("?", 1)[0]
            if run_id.isdigit():
                try:
                    out = str(runner(["gh", "run", "view", run_id, "--log-failed"], code))
                    log_chunks.append(f"=== {name} (run {run_id}) ===\n{out[-3000:]}")
                except Exception:
                    log_chunks.append(f"=== {name} ===\n(failed to fetch run log)")
            else:
                log_chunks.append(f"=== {name} ===\nstate={chk.get('state')} link={link}")
        return {
            "failed_checks": [str(c.get("name") or "check") for c in failed],
            "log": "\n\n".join(log_chunks)[-8000:],
        }

    def create_issue(self, code: Path, *, repo_slug: str, title: str,
                     body: str, labels: list[str], runner) -> str:
        argv = ["gh", "issue", "create", "--repo", repo_slug, "--title", title, "--body", body]
        for lbl in labels:
            if str(lbl).strip():
                argv += ["--label", str(lbl).strip()]
        return str(runner(argv, code)).strip()

    def check_branch_protection(self, code: Path, *, default_branch: str, runner) -> bool:
        raw = str(runner(["gh", "api", f"repos/{{owner}}/{{repo}}/branches/{default_branch}/protection"], code))
        try:
            data = json.loads(raw or "{}")
        except json.JSONDecodeError:
            return False
        rsc = data.get("required_status_checks") if isinstance(data, dict) else None
        return isinstance(rsc, dict) and bool(rsc.get("contexts") or rsc.get("checks"))


class GitLabCliAdapter:
    """Adapter backed by the open-source ``glab`` CLI for GitLab repositories."""

    kind = "gitlab"

    def create_pr(self, code: Path, *, base: str, head: str, title: str,
                  body: str, draft: bool, runner) -> str:
        mr_title = f"Draft: {title}" if draft and not title.lower().startswith("draft:") else title
        argv = [
            "glab", "mr", "create",
            "--target-branch", base, "--source-branch", head,
            "--title", mr_title, "--description", body, "--yes",
        ]
        if draft:
            argv.append("--draft")
        return str(runner(argv, code)).strip()

    def comment_issue(self, code: Path, *, number: int, body: str, runner) -> str:
        return str(runner(["glab", "issue", "note", str(number), "--message", body], code)).strip()

    def view_pr(self, code: Path, *, branch: str, runner) -> dict:
        raw = runner(["glab", "mr", "view", branch, "--output", "json"], code)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ForgeError("could not parse glab mr view output") from exc
        if not isinstance(data, dict):
            raise ForgeError("unexpected glab mr view payload")
        pipeline = data.get("head_pipeline") or data.get("pipeline")
        rollup: list[dict] = []
        if isinstance(pipeline, dict) and pipeline.get("status"):
            pstat = str(pipeline.get("status") or "").lower()
            if pstat == "success":
                rollup.append({"name": "gitlab-pipeline", "status": "COMPLETED", "conclusion": "SUCCESS"})
            elif pstat in ("failed", "canceled", "cancelled"):
                rollup.append({"name": "gitlab-pipeline", "status": "COMPLETED", "conclusion": "FAILURE"})
            else:
                rollup.append({"name": "gitlab-pipeline", "status": "IN_PROGRESS", "conclusion": ""})
        raw_state = str(data.get("state") or "").strip().lower()
        norm_state = "OPEN" if raw_state in ("opened", "open", "reopened") else raw_state.upper()
        return {
            "number": data.get("iid"),
            "url": data.get("web_url") or "",
            "state": norm_state,
            "isDraft": bool(data.get("draft") or data.get("work_in_progress")),
            "baseRefName": data.get("target_branch") or "",
            "headRefName": data.get("source_branch") or "",
            "headRefOid": data.get("sha") or "",
            "statusCheckRollup": rollup,
        }

    def merge_pr(self, code: Path, *, number: int, method: str,
                 expected_sha: str, runner) -> str:
        argv = ["glab", "mr", "merge", str(number), "--yes"]
        if method == "squash":
            argv.append("--squash")
        elif method == "rebase":
            argv.append("--rebase")
        if expected_sha:
            argv += ["--sha", expected_sha]
        return str(runner(argv, code)).strip()

    def fetch_ci_logs(self, code: Path, *, branch: str, runner) -> dict:
        raw = str(runner(["glab", "ci", "status", "--branch", branch], code))
        failed = [line.strip() for line in raw.splitlines() if "failed" in line.lower()]
        if not failed:
            return {"failed_checks": [], "log": ""}
        try:
            trace = str(runner(["glab", "ci", "trace", "--branch", branch], code))
        except Exception:
            trace = raw
        return {"failed_checks": failed[:5], "log": trace[-8000:]}

    def create_issue(self, code: Path, *, repo_slug: str, title: str,
                     body: str, labels: list[str], runner) -> str:
        argv = ["glab", "issue", "create", "--title", title, "--description", body, "--yes"]
        if labels:
            argv += ["--label", ",".join(str(lbl).strip() for lbl in labels if str(lbl).strip())]
        return str(runner(argv, code)).strip()

    def check_branch_protection(self, code: Path, *, default_branch: str, runner) -> bool:
        try:
            encoded_branch = quote(default_branch, safe="")
            raw_branch = str(runner(["glab", "api", f"projects/:id/protected_branches/{encoded_branch}"], code))
            bdata = json.loads(raw_branch or "{}")
            if not (isinstance(bdata, dict) and bdata.get("name")):
                return False
            raw_proj = str(runner(["glab", "api", "projects/:id"], code))
            pdata = json.loads(raw_proj or "{}")
            return isinstance(pdata, dict) and bool(pdata.get("only_allow_merge_if_pipeline_succeeds"))
        except Exception:
            return False


class ForgejoCliAdapter:
    """Adapter backed by the open-source ``tea`` CLI for Forgejo / Gitea repositories."""

    kind = "forgejo"

    def create_pr(self, code: Path, *, base: str, head: str, title: str,
                  body: str, draft: bool, runner) -> str:
        pr_title = f"WIP: {title}" if draft and not title.lower().startswith(("wip:", "draft:")) else title
        argv = [
            "tea", "pulls", "create",
            "--base", base, "--head", head,
            "--title", pr_title, "--description", body,
        ]
        return str(runner(argv, code)).strip()

    def comment_issue(self, code: Path, *, number: int, body: str, runner) -> str:
        return str(runner(["tea", "comment", str(number), body], code)).strip()

    def view_pr(self, code: Path, *, branch: str, runner) -> dict:
        raw = runner(["tea", "pulls", "list", "--state", "open", "--output", "json"], code)
        try:
            items = json.loads(raw or "[]")
        except json.JSONDecodeError as exc:
            raise ForgeError("could not parse tea pulls output") from exc
        if not isinstance(items, list):
            raise ForgeError("unexpected tea pulls payload")
        for item in items:
            if not isinstance(item, dict):
                continue
            head = item.get("head")
            head_ref = head.get("ref") if isinstance(head, dict) else str(item.get("head_branch") or "")
            if head_ref == branch:
                base = item.get("base")
                base_ref = base.get("ref") if isinstance(base, dict) else str(item.get("base_branch") or "")
                head_sha = head.get("sha") if isinstance(head, dict) else str(item.get("head_sha") or "")
                raw_state = str(item.get("state") or "open").strip().lower()
                return {
                    "number": item.get("index") or item.get("number"),
                    "url": item.get("url") or item.get("html_url") or "",
                    "state": "OPEN" if raw_state in ("open", "opened") else raw_state.upper(),
                    "isDraft": bool(item.get("draft") or str(item.get("title") or "").lower().startswith(("wip:", "draft:"))),
                    "baseRefName": base_ref,
                    "headRefName": head_ref,
                    "headRefOid": head_sha,
                    "statusCheckRollup": [],
                }
        raise ForgeError(f"no open pull request found for branch {branch}")

    def merge_pr(self, code: Path, *, number: int, method: str,
                 expected_sha: str, runner) -> str:
        style = method if method in ("merge", "squash", "rebase") else "merge"
        argv = ["tea", "pulls", "merge", str(number), "--style", style]
        return str(runner(argv, code)).strip()

    def fetch_ci_logs(self, code: Path, *, branch: str, runner) -> dict:
        return {"failed_checks": [], "log": ""}

    def create_issue(self, code: Path, *, repo_slug: str, title: str,
                     body: str, labels: list[str], runner) -> str:
        argv = ["tea", "issues", "create", "--title", title, "--description", body]
        if labels:
            argv += ["--labels", ",".join(str(lbl).strip() for lbl in labels if str(lbl).strip())]
        return str(runner(argv, code)).strip()

    def check_branch_protection(self, code: Path, *, default_branch: str, runner) -> bool:
        return False


class LocalGitAdapter:
    """Local-only adapter for air-gapped or local-git repositories (no remote writes)."""

    kind = "local"

    def create_pr(self, code: Path, *, base: str, head: str, title: str,
                  body: str, draft: bool, runner) -> str:
        raise ForgeError("repo uses forge: local — remote PR creation is disabled")

    def comment_issue(self, code: Path, *, number: int, body: str, runner) -> str:
        raise ForgeError("repo uses forge: local — remote issue comments are disabled")

    def view_pr(self, code: Path, *, branch: str, runner) -> dict:
        raise ForgeError("repo uses forge: local — no remote PR to view")

    def merge_pr(self, code: Path, *, number: int, method: str,
                 expected_sha: str, runner) -> str:
        raise ForgeError("repo uses forge: local — remote PR merge is disabled")

    def fetch_ci_logs(self, code: Path, *, branch: str, runner) -> dict:
        raise ForgeError("repo uses forge: local — no remote CI logs available")

    def create_issue(self, code: Path, *, repo_slug: str, title: str,
                     body: str, labels: list[str], runner) -> str:
        raise ForgeError("repo uses forge: local — remote issue creation is disabled")

    def check_branch_protection(self, code: Path, *, default_branch: str, runner) -> bool:
        return False


_ADAPTERS: dict[str, ForgeAdapter] = {
    "github": GitHubCliAdapter(),
    "gitlab": GitLabCliAdapter(),
    "forgejo": ForgejoCliAdapter(),
    "local": LocalGitAdapter(),
}


def adapter_for_repo(repo_meta: dict) -> ForgeAdapter:
    """Resolve the forge adapter for ``repo_meta`` (default: GitHub ``gh``)."""
    explicit = str(repo_meta.get("forge") or "").strip().lower()
    if explicit:
        adapter = _ADAPTERS.get(explicit)
        if adapter is None:
            raise ForgeError(f"unsupported forge {explicit!r} (expected one of {', '.join(FORGES)})")
        return adapter
    url = str(repo_meta.get("url") or "").strip()
    host = (urlparse(url).hostname or "").lower()
    if host == "gitlab.com" or host.endswith(".gitlab.com"):
        return _ADAPTERS["gitlab"]
    if host == "codeberg.org" or host.startswith(("forgejo.", "gitea.")):
        return _ADAPTERS["forgejo"]
    return _ADAPTERS["github"]
