"""Tests for Phase 9: full ForgeAdapter (GitLab CI/checks/protection/comments),
per-worktree branch locking, and Docker/VM isolation preflight in doctor."""

from __future__ import annotations

import json
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import agent_git, doctor, forge, frontmatter, repair, safety


class TestPhase9ForgeWorktreePreflight(unittest.TestCase):
    def test_gitlab_view_pr_parses_pipeline_status_into_rollup(self) -> None:
        adapter = forge.adapter_for_repo({"forge": "gitlab"})
        payload = json.dumps({
            "iid": 42,
            "web_url": "https://gitlab.com/org/app/-/merge_requests/42",
            "state": "opened",
            "draft": False,
            "target_branch": "main",
            "source_branch": "stead/42-feat",
            "sha": "abc123",
            "head_pipeline": {"status": "success"},
        })
        view = adapter.view_pr(Path("."), branch="stead/42-feat", runner=lambda argv, cwd: payload)
        self.assertEqual(view["number"], 42)
        self.assertEqual(len(view["statusCheckRollup"]), 1)
        self.assertEqual(view["statusCheckRollup"][0]["conclusion"], "SUCCESS")

    def test_gitlab_fetch_ci_logs_and_branch_protection(self) -> None:
        adapter = forge.adapter_for_repo({"url": "https://gitlab.com/org/app"})
        calls: list[list[str]] = []

        def fake_run(argv, cwd):
            calls.append(argv)
            if argv[:3] == ["glab", "ci", "status"]:
                return "test-unit: failed\nlint: passed\n"
            if argv[:3] == ["glab", "ci", "trace"]:
                return "AssertionError: boom"
            if argv[:2] == ["glab", "api"]:
                if "protected_branches" in argv[2]:
                    return json.dumps({"name": "main"})
                return json.dumps({"only_allow_merge_if_pipeline_succeeds": True})
            return ""

        res = repair.fetch_failed_ci_logs(
            Path("."), "stead/1-fix", runner=fake_run,
            repo_meta={"url": "https://gitlab.com/org/app"},
        )
        self.assertEqual(res["failed_checks"], ["test-unit: failed"])
        self.assertIn("AssertionError", res["log"])
        self.assertTrue(adapter.check_branch_protection(Path("."), default_branch="main", runner=fake_run))

    def test_per_worktree_branch_locks_are_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp).resolve()
            p_default = agent_git.lock_path(code)
            p_a = agent_git.lock_path(code, "stead/1-alpha")
            p_b = agent_git.lock_path(code, "stead/2-beta")
            self.assertNotEqual(p_default, p_a)
            self.assertNotEqual(p_a, p_b)

    def test_isolation_preflight_flags_missing_docker_and_surfaces_in_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "context/repos").mkdir(parents=True)
            (root / "context/repos/app.md").write_text(
                frontmatter.dumps({
                    "id": "repo-app", "type": "repo", "title": "App",
                    "kind": "own", "status": "active",
                    "checks_isolation": "vm", "checks_runtime": "runsc",
                    "created": "2026-11-01", "updated": "2026-11-30",
                }, "Body.\n"),
                encoding="utf-8",
            )
            with mock.patch.object(safety.shutil, "which", return_value=None):
                pf = safety.check_isolation_preflight({"checks_isolation": "vm"})
                self.assertFalse(pf["ok"])
                self.assertTrue(any("docker" in msg.lower() for msg in pf["issues"]))
                rep = doctor.run(root)
                self.assertTrue(any("docker" in w["message"].lower() for w in rep["warnings"]))


if __name__ == "__main__":
    unittest.main()
