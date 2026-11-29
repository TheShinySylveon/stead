"""Tests for local build branch diff inspection (backend, CLI, and cockpit UI)."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import agent, cli, db, factory, frontmatter, ui


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True,
        text=True, encoding="utf-8", errors="replace",
    )
    return done.stdout


class BuildDiffTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "store"
        self.code = Path(self._tmp.name) / "checkout"
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        self.code.mkdir(parents=True)

        # Initialize a real local git repository with a main branch.
        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test User")
        (self.code / "hello.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        _git(self.code, "add", "hello.py")
        _git(self.code, "commit", "-m", "initial")

        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps({
                "id": "repo-app", "type": "repo", "title": "App",
                "created": "2026-11-29", "updated": "2026-11-29",
                "status": "active", "kind": "own",
                "default_branch": "main",
                "code_path": str(self.code),
            }, "# App\n"),
            encoding="utf-8",
        )
        self.spec_meta = {
            "id": "contribution-app-issue-42", "type": "contribution",
            "title": "Add greeting", "created": "2026-11-29", "updated": "2026-11-29",
            "repo": "repo-app", "kind": "issue", "number": 42, "state": "open",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/app-issue-42.md").write_text(
            frontmatter.dumps(self.spec_meta, "# Add greeting\n"),
            encoding="utf-8",
        )
        db.init_db(self.root)
        self.branch = factory.branch_for(self.spec_meta)

    def _commit_build_branch(self, content: str = "def greet():\n    return 'hello world'\n") -> None:
        _git(self.code, "checkout", "-b", self.branch)
        (self.code / "hello.py").write_text(content, encoding="utf-8")
        _git(self.code, "add", "hello.py")
        _git(self.code, "commit", "-m", "implement greeting")
        _git(self.code, "checkout", "main")

    def test_build_diff_returns_stat_and_diff_for_committed_branch(self) -> None:
        self._commit_build_branch()
        res = agent.build_diff(self.root, "contribution-app-issue-42")
        self.assertTrue(res["ok"])
        self.assertEqual(res["branch"], self.branch)
        self.assertEqual(res["base"], "main")
        self.assertFalse(res["truncated"])
        self.assertIn("hello.py", res["stat"])
        self.assertIn("-    return 'hi'", res["diff"])
        self.assertIn("+    return 'hello world'", res["diff"])

    def test_build_diff_truncates_large_diffs(self) -> None:
        big = "".join(f"line_{i} = 'x' * 50\n" for i in range(200))
        self._commit_build_branch(big)
        res = agent.build_diff(self.root, "contribution-app-issue-42", max_bytes=300)
        self.assertTrue(res["ok"])
        self.assertTrue(res["truncated"])
        self.assertLessEqual(len(res["diff"].encode("utf-8")), 300)
        self.assertIn("hello.py", res["stat"])

    def test_build_diff_uses_merge_base_when_main_advances(self) -> None:
        self._commit_build_branch()
        # Advance main after the build branch was created; this unrelated commit
        # must not appear as a removal in the build branch diff.
        (self.code / "unrelated.py").write_text("VALUE = 123\n", encoding="utf-8")
        _git(self.code, "add", "unrelated.py")
        _git(self.code, "commit", "-m", "advance main")

        res = agent.build_diff(self.root, "contribution-app-issue-42")
        self.assertTrue(res["ok"])
        self.assertIn("hello.py", res["stat"])
        self.assertNotIn("unrelated.py", res["stat"])
        self.assertNotIn("unrelated.py", res["diff"])
        self.assertNotIn("VALUE = 123", res["diff"])

    def test_build_diff_disables_ansi_color_codes(self) -> None:
        self._commit_build_branch()
        _git(self.code, "config", "color.ui", "always")
        _git(self.code, "config", "color.diff", "always")
        res = agent.build_diff(self.root, "contribution-app-issue-42")
        self.assertTrue(res["ok"])
        self.assertNotIn("\x1b[", res["stat"])
        self.assertNotIn("\x1b[", res["diff"])
        self.assertIn("+    return 'hello world'", res["diff"])

    def test_build_diff_supports_custom_runner(self) -> None:
        seen: list[list[str]] = []

        def fake_runner(argv, _cwd):
            seen.append(list(argv))
            if "branch" in argv:
                return f"  {self.branch}\n"
            if "--stat" in argv:
                return " hello.py | 2 +-\n 1 file changed, 1 insertion(+), 1 deletion(-)\n"
            return "diff --git a/hello.py b/hello.py\n+new line\n" + ("+pad\n" * 50)

        res = agent.build_diff(self.root, "contribution-app-issue-42",
                               max_bytes=60, runner=fake_runner)
        self.assertTrue(res["ok"])
        self.assertTrue(res["truncated"])
        self.assertLessEqual(len(res["diff"].encode("utf-8")), 60)
        diff_calls = [cmd for cmd in seen if "diff" in cmd]
        self.assertEqual(len(diff_calls), 2)
        for cmd in diff_calls:
            self.assertIn("--no-color", cmd)
            self.assertIn(f"main...{self.branch}", cmd)

    def test_build_diff_missing_branch_raises(self) -> None:
        with self.assertRaisesRegex(agent.BuildError, "does not exist locally"):
            agent.build_diff(self.root, "contribution-app-issue-42")

    def test_cli_diff_text_stat_and_json(self) -> None:
        self._commit_build_branch()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "diff",
                           "--contribution", "contribution-app-issue-42"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn(f"branch: {self.branch} (base: main)", out)
        self.assertIn("+    return 'hello world'", out)

        buf_stat = io.StringIO()
        with redirect_stdout(buf_stat):
            rc = cli.main(["--root", str(self.root), "diff",
                           "--contribution", "contribution-app-issue-42", "--stat"])
        self.assertEqual(rc, 0)
        self.assertIn("hello.py", buf_stat.getvalue())
        self.assertNotIn("+    return 'hello world'", buf_stat.getvalue())

        buf_json = io.StringIO()
        with redirect_stdout(buf_json):
            rc = cli.main(["--root", str(self.root), "diff",
                           "--contribution", "contribution-app-issue-42", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf_json.getvalue())
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["branch"], self.branch)
        self.assertEqual(parsed["base"], "main")

    def test_cli_diff_missing_branch_exits(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            cli.main(["--root", str(self.root), "diff",
                      "--contribution", "contribution-app-issue-42"])
        self.assertIn("does not exist locally", str(ctx.exception))

    def test_ui_dispatch_build_diff_and_shared_server_block(self) -> None:
        self._commit_build_branch()
        status, body, ct = ui.dispatch(
            self.root, "GET", "/api/build/diff",
            {"contribution": "contribution-app-issue-42"}, None, token_ok=True,
        )
        self.assertEqual(status, 200, body)
        self.assertIn("application/json", ct)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["branch"], self.branch)
        self.assertIn("+    return 'hello world'", data["diff"])

        with patch("ctx.ui.shared_server", return_value=True):
            status, body, _ct = ui.dispatch(
                self.root, "GET", "/api/build/diff",
                {"contribution": "contribution-app-issue-42"}, None, token_ok=True,
            )
            self.assertEqual(status, 400)
            self.assertIn("shared server", json.loads(body.decode("utf-8"))["error"])

    def test_ui_dispatch_missing_branch_returns_400(self) -> None:
        status, body, _ct = ui.dispatch(
            self.root, "GET", "/api/build/diff",
            {"contribution": "contribution-app-issue-42"}, None, token_ok=True,
        )
        self.assertEqual(status, 400)
        self.assertIn("does not exist locally", json.loads(body.decode("utf-8"))["error"])

    def test_cockpit_page_exposes_diff_viewer_controls(self) -> None:
        html = ui.render_page()
        self.assertIn("data-build-diff", html)
        self.assertIn("/api/build/diff", html)
        self.assertIn("data-diff-panel", html)


if __name__ == "__main__":
    unittest.main()
