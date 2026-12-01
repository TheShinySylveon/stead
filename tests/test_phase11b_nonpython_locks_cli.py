"""Phase 11B regression tests: non-Python specs, spec rung enforcement,
branch lock recovery, host-aware stale reclaim, and CLI executor parity."""

from __future__ import annotations

import json
import unittest

from ctx import agent, autonomy, events, factory, frontmatter, safety
from tests.test_agent import BuildFixture, _git


class Phase11BNonPythonAndSafetyTest(unittest.TestCase):
    def test_plan_names_file_accepts_non_python_paths_and_rejects_prose(self) -> None:
        desc = " ".join(["detail"] * 30)
        criteria = [(False, "the new option works cleanly")]
        for plan in (
            "1. Edit `src/cli/flags.ts` and add unit tests in `src/cli/flags.test.ts`.",
            "1. Update `pkg/server/router.go` and `pkg/server/router_test.go`.",
            "1. Modify `src/lib.rs` and `Cargo.toml`.",
            "1. Update `app/controllers/home_controller.rb`.",
        ):
            self.assertNotIn("vague-plan", factory.spec_flags(desc, criteria, plan), plan)

        vague = "1. Improve the handler and add clean validation everywhere."
        self.assertIn("vague-plan", factory.spec_flags(desc, criteria, vague))

    def test_broadened_test_globs_and_runner_configs(self) -> None:
        for path in (
            "src/auth_test.rs",
            "src/main/java/UserTest.java",
            "app/models/order_spec.rb",
            "web/__tests__/panel.tsx",
            "web/app.test.mjs",
        ):
            self.assertTrue(safety.is_test_path(path), path)
        self.assertIn("vitest.config.ts", safety.runner_configs("npx vitest run"))
        self.assertIn("go.mod", safety.runner_configs("go test ./..."))
        self.assertIn("build.gradle.kts", safety.runner_configs("./gradlew test"))
        self.assertIn("setup.py", safety.runner_configs("pytest -q"))


class Phase11BSpecRungLocksAndCliExecutorTest(BuildFixture):
    def test_factory_spec_rung_uses_spec_safety_block(self) -> None:
        factory.seed_builtin_factories(self.root)
        from ctx import db
        db.init_db(self.root)
        autonomy.set_repo(self.root, "repo-me-app", reach="spec", code_path=str(self.code))
        info = factory.assemble_feature_build(self.root, "contribution-me-app-issue-42", reach="spec")
        bundle = (self.root / info["run_dir"] / "bundle.md").read_text(encoding="utf-8")
        self.assertIn("Mode: **SPEC**", bundle)
        self.assertNotIn("Mode: **SHADOW**", bundle)

    def test_builtin_build_spec_rung_refuses_code_edits_and_allows_docs(self) -> None:
        autonomy.set_repo(self.root, "repo-me-app", reach="spec", code_path=str(self.code))
        responder = self._responder([
            {"action": "plan", "summary": "Attempt a Python code edit under spec rung."},
            {"action": "write", "path": "app.py", "content": "print('nope')\n"},
        ])
        with self.assertRaises(agent.BuildError) as caught:
            agent.build(self.root, "contribution-me-app-issue-42", responder=responder)
        self.assertEqual(caught.exception.reason, "gate")
        self.assertIn("spec rung", str(caught.exception).lower())

        # Docs-only edit succeeds cleanly under reach: spec.
        doc_responder = self._responder([
            {"action": "plan", "summary": "Add docs note under docs/."},
            {"action": "write", "path": "docs/usage.md", "content": "# Usage\n\nUse `--name`.\n"},
            {"action": "finish", "summary": "Added usage documentation."},
        ])
        result = agent.build(
            self.root, "contribution-me-app-issue-42", responder=doc_responder, retry=True
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["files"], ["docs/usage.md"])

    def test_branch_lock_visibility_and_recovery_and_remote_host_marker(self) -> None:
        branch = "stead/42-add-a-name-flag"
        held = agent._lock(self.code, branch)
        try:
            info = agent.lock_info(self.code, branch=branch)
            self.assertTrue(info["exists"])
            self.assertEqual(info["branch"], branch)

            # Force-clear via recover_checkout clears the branch lock too.
            cleared = agent.recover_checkout(
                self.root, "contribution-me-app-issue-42", force=True
            )
            self.assertTrue(cleared["removed"])
            self.assertFalse(held.exists())
        finally:
            agent._unlock(held)

        # Remote-host started marker is NOT reclaimed without force even if local PID is dead.
        contrib_path = self.root / "context/contributions/issue-42.md"
        meta, body = frontmatter.parse(contrib_path.read_text(encoding="utf-8"))
        marker = agent._marker_path(self.root, body)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            json.dumps({
                "pid": 99999999,
                "host": "different-remote-host.invalid",
                "started": "2026-12-01T00:00:00Z",
                "contribution": meta["id"],
            }),
            encoding="utf-8",
        )
        agent._reclaim_stale_started(
            agent._git_run, self.code, self.root, meta, body, force=False
        )
        self.assertTrue(marker.exists())
        agent._reclaim_stale_started(
            agent._git_run, self.code, self.root, meta, body, force=True
        )
        self.assertFalse(marker.exists())

    def test_cli_executor_enforces_fail_before_sets_tests_touched_and_records_event(self) -> None:
        (self.code / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.code / "tests").mkdir(exist_ok=True)
        (self.code / "tests/test_base.py").write_text("import app\nassert app.VALUE == 1\n", encoding="utf-8")
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "Base")

        # 1. Trivial test that passes on base must be rejected by fail-before gate.
        trivial_cmd = (
            'python -c "from pathlib import Path; '
            "Path('app.py').write_text('VALUE = 1\\nX = 2\\n'); "
            "Path('tests/test_new.py').write_text("
            "'import app\\ndef test_new():\\n    assert app.VALUE == 1\\ntest_new()\\n')\""
        )
        repo_path = self.root / "context/repos/app.md"
        meta, _body = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        meta["executor"] = "cli"
        meta["executor_command"] = trivial_cmd
        meta["trust_checks"] = "host"
        meta["require_tests"] = "true"
        meta["checks"] = 'python -c "import glob, runpy; [runpy.run_path(p) for p in sorted(glob.glob(\'tests/test_*.py\'))]"'
        repo_path.write_text(frontmatter.dumps(meta, "# App\n"), encoding="utf-8")

        with self.assertRaises(agent.BuildError) as caught:
            agent.build(self.root, "contribution-me-app-issue-42")
        self.assertEqual(caught.exception.reason, "gate")
        self.assertIn("passes without the code change", str(caught.exception))

        # 2. Real test that fails on base and passes after change succeeds, records tests_touched + event.
        good_cmd = (
            'python -c "from pathlib import Path; '
            "Path('app.py').write_text('VALUE = 1\\nNAME = 42\\n'); "
            "Path('tests/test_name.py').write_text("
            "'import app\\ndef test_name():\\n    assert app.NAME == 42\\ntest_name()\\n')\""
        )
        meta["executor_command"] = good_cmd
        repo_path.write_text(frontmatter.dumps(meta, "# App\n"), encoding="utf-8")

        result = agent.build(self.root, "contribution-me-app-issue-42", retry=True)
        self.assertTrue(result["ok"])
        self.assertIn("tests/test_name.py", result["tests_touched"])
        evts = [e for e in events.read_events(self.root) if e.get("kind") == "build_finished"]
        self.assertTrue(any(e.get("target") == "contribution-me-app-issue-42" for e in evts))


if __name__ == "__main__":
    unittest.main()
