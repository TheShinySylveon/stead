"""Phase 11A regression tests: cancellation propagation, --resume/repair recovery,
duplicate-PR guard, transient check-wait retries, and failure classification."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import agent, autonomy, frontmatter, publish
from ctx.models import QuotaExceededError
from ctx.tasks import TaskCancelledError
from tests import strip_git_hygiene
from tests.test_agent import BuildFixture, _git
from tests.test_feature_builder import SPEC_ID, FeatureBuilderTestCase


class Phase11ARecoveryAgentTest(BuildFixture):
    def test_cancel_propagates_out_of_progress_and_stops_build(self) -> None:
        calls = 0

        def responder(_prompt: str) -> str:
            nonlocal calls
            calls += 1
            return json.dumps({"action": "plan", "summary": "Should not continue"})

        def cancel_progress(line: str, *_args) -> None:
            if "worktree ready" in line:
                raise TaskCancelledError("cancelled by user")

        with self.assertRaises(TaskCancelledError):
            agent.build(
                self.root,
                "contribution-me-app-issue-42",
                responder=responder,
                progress=cancel_progress,
            )
        # Cancellation stopped the build before any model call ran.
        self.assertEqual(calls, 0)
        # Checkout lock was cleanly released in finally.
        self.assertFalse(agent.lock_path(self.code).exists())

    def test_resume_succeeds_on_red_wip_branch_and_counts_prior_wip_test(self) -> None:
        # Configure a real pytest/unittest-style check that passes on main.
        (self.code / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.code / "tests").mkdir(exist_ok=True)
        (self.code / "tests/test_base.py").write_text(
            "import app\nassert app.VALUE == 1\n", encoding="utf-8"
        )
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "Add base check")

        repo_path = self.root / "context/repos/app.md"
        meta, _body = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        meta["require_tests"] = "true"
        meta["checks"] = 'python -c "import glob, runpy; [runpy.run_path(p) for p in sorted(glob.glob(\'tests/test_*.py\'))]"'
        repo_path.write_text(frontmatter.dumps(meta, "# App\n"), encoding="utf-8")

        # Simulate a prior failed build that committed a WIP new test + broken app.py
        # so the branch itself is currently RED.
        branch = "stead/42-add-a-name-flag"
        _git(self.code, "checkout", "-b", branch)
        (self.code / "app.py").write_text("VALUE = 1\nNAME = 'broken'\n", encoding="utf-8")
        (self.code / "tests/test_name.py").write_text(
            "import app\n\ndef test_name():\n    assert getattr(app, 'NAME', None) == 'ok'\n\ntest_name()\n",
            encoding="utf-8",
        )
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "WIP: failed build")
        _git(self.code, "checkout", "main")

        # Resume only fixes app.py (does not re-edit tests/test_name.py).
        responder = self._responder([
            {"action": "plan", "summary": "Fix NAME in app.py."},
            {"action": "write", "path": "app.py", "content": "VALUE = 1\nNAME = 'ok'\n"},
            {"action": "finish", "summary": "Fixed app.py so tests pass."},
        ])
        result = agent.build(
            self.root,
            "contribution-me-app-issue-42",
            responder=responder,
            resume=True,
        )
        self.assertTrue(result["ok"])
        self.assertIn("app.py", result["files"])
        self.assertIn("tests/test_name.py", result["files"])
        self.assertIn("tests/test_name.py", result["tests_touched"])


class Phase11APublishDuplicateGuardTest(FeatureBuilderTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.seed_spec()
        self.code = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.code, ignore_errors=True))
        autonomy.set_repo(
            self.root,
            "repo-testuser-my-app",
            reach="pr",
            code_path=str(self.code),
        )

    def test_publish_reuses_existing_open_pr_when_create_reports_already_exists(self) -> None:
        branch = "stead/201-add-json-output"
        calls: list[list[str]] = []

        def runner(argv, _cwd):
            argv = strip_git_hygiene(argv)
            calls.append(argv)
            if argv[:2] == ["git", "branch"] and "--list" in argv:
                return branch + "\n"
            if argv[:3] == ["git", "rev-list", "--count"]:
                return "2\n"
            if argv[:3] == ["git", "diff", "--name-status"]:
                return "M\tapp.py\n"
            if argv[:3] == ["git", "push", "-u"]:
                return ""
            if argv[:3] == ["gh", "pr", "create"]:
                raise publish.PublishError(
                    f'a pull request for branch "{branch}" into branch "main" already exists'
                )
            if argv[:3] == ["gh", "pr", "view"]:
                return json.dumps({
                    "number": 77,
                    "url": "https://github.com/testuser/my-app/pull/77",
                    "state": "OPEN",
                })
            raise AssertionError(argv)

        opened = publish.publish(self.root, SPEC_ID, runner=runner)
        self.assertEqual(opened["url"], "https://github.com/testuser/my-app/pull/77")
        self.assertTrue(opened["updated"])

    def test_publish_reuses_recorded_open_pr_without_calling_create_pr(self) -> None:
        branch = "stead/201-add-json-output"
        # Record a prior delivered build-record with pr_url so writeback knows it exists.
        rec_dir = self.root / "context/documents"
        rec_dir.mkdir(parents=True, exist_ok=True)
        rec = {
            "id": "document-build-201",
            "type": "document",
            "title": "Build record 201",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "tags": ["build-record"],
            "contribution": SPEC_ID,
            "repo": "repo-testuser-my-app",
            "branch": branch,
            "outcome": "opened",
            "pr_url": "https://github.com/testuser/my-app/pull/88",
        }
        (rec_dir / "build-201.md").write_text(
            frontmatter.dumps(rec, "# Build record\n"), encoding="utf-8"
        )

        def runner(argv, _cwd):
            argv = strip_git_hygiene(argv)
            if argv[:2] == ["git", "branch"] and "--list" in argv:
                return branch + "\n"
            if argv[:3] == ["git", "rev-list", "--count"]:
                return "2\n"
            if argv[:3] == ["git", "push", "-u"]:
                return ""
            if argv[:3] == ["gh", "pr", "view"]:
                return json.dumps({
                    "number": 88,
                    "url": "https://github.com/testuser/my-app/pull/88",
                    "state": "OPEN",
                })
            raise AssertionError(f"unexpected call: {argv}")

        opened = publish.publish(self.root, SPEC_ID, runner=runner)
        self.assertEqual(opened["url"], "https://github.com/testuser/my-app/pull/88")
        self.assertTrue(opened["updated"])


class Phase11ACheckWaitAndClassificationTest(unittest.TestCase):
    def test_wait_for_checks_retries_warning_prefix_and_transient_503(self) -> None:
        responses = [
            subprocess.CompletedProcess(
                ["gh", "pr", "checks", "12"],
                1,
                stdout="",
                stderr="warning: minor notice\nno checks reported on the 'stead/12-demo' branch\n",
            ),
            subprocess.CompletedProcess(
                ["gh", "pr", "checks", "12"],
                1,
                stdout="",
                stderr="HTTP 503 Service Unavailable",
            ),
            subprocess.CompletedProcess(
                ["gh", "pr", "checks", "12"],
                0,
                stdout="tests\tpass\n",
                stderr="",
            ),
        ]
        with mock.patch("ctx.agent.subprocess.run", side_effect=responses) as run_mock, \
             mock.patch("ctx.agent.time.sleep"):
            agent._wait_for_checks(Path("."), 12, 5)
        self.assertEqual(run_mock.call_count, 3)

    def test_wait_for_checks_fails_immediately_on_real_check_failure(self) -> None:
        fail_proc = subprocess.CompletedProcess(
            ["gh", "pr", "checks", "12"],
            1,
            stdout="tests\tfail\thttps://example.invalid/run/1\n",
            stderr="",
        )
        with mock.patch("ctx.agent.subprocess.run", return_value=fail_proc), \
             mock.patch("ctx.agent.time.sleep"):
            with self.assertRaises(agent.BuildError) as caught:
                agent._wait_for_checks(Path("."), 12, 5)
        self.assertIn("not green", str(caught.exception))

    def test_failure_classification_and_guidance(self) -> None:
        self.assertEqual(agent._failure_reason(QuotaExceededError("cap")), "budget")
        self.assertEqual(agent._failure_reason(TaskCancelledError("stop")), "cancelled")
        guidance, actions = agent.failure_recovery_info("acceptance")
        self.assertIn("acceptance", guidance.lower())
        self.assertIn("resume", actions)
        hint = agent.failure_hint("cancelled", "c-1")
        self.assertIn("--resume", hint)


if __name__ == "__main__":
    unittest.main()
