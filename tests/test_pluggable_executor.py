"""Tests for pluggable headless CLI executor inside Stead's sandbox (#54)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ctx import agent, db, executor, frontmatter, spec as spec_approval


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


class TestPluggableExecutor(unittest.TestCase):
    def test_validate_executor_requires_sandbox_or_trust_host(self):
        self.assertEqual(executor.validate_executor({}), ("builtin", ""))
        with self.assertRaises(executor.ExecutorError):
            executor.validate_executor({"executor": "cli"})
        with self.assertRaises(executor.ExecutorError):
            executor.validate_executor({"executor": "cli", "executor_command": "echo hi"})
        # Allowed with trust_checks: host or docker isolation.
        self.assertEqual(
            executor.validate_executor({
                "executor": "cli",
                "executor_command": "echo hi",
                "trust_checks": "host",
            }),
            ("cli", "echo hi"),
        )
        self.assertEqual(
            executor.validate_executor({
                "executor": "cli",
                "executor_command": "echo hi",
                "checks_isolation": "docker",
                "checks_image": "python:3.12-slim",
            }),
            ("cli", "echo hi"),
        )

    def test_verify_executor_changes_blocks_protected_and_secrets(self):
        with self.assertRaises(executor.ExecutorError):
            executor.verify_executor_changes(
                [(".github/workflows/ci.yml", " M")],
                {".github/workflows/ci.yml"},
                {},
            )
        with self.assertRaises(executor.ExecutorError):
            executor.verify_executor_changes(
                [(".env", "??")],
                set(),
                {},
            )
        # Normal source edit + brand-new test file pass.
        changed, deleted = executor.verify_executor_changes(
            [("app.py", " M"), ("tests/test_new.py", "??")],
            {"app.py"},
            {},
        )
        self.assertEqual(changed, ["app.py", "tests/test_new.py"])
        self.assertEqual(deleted, [])

    def test_end_to_end_cli_executor_build_commits_and_cleans_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            for folder in ("context/repos", "context/contributions", "context/documents"):
                (root / folder).mkdir(parents=True)
            code.mkdir()
            _git(code, "init", "-b", "main")
            _git(code, "config", "user.email", "test@example.com")
            _git(code, "config", "user.name", "Test")
            (code / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            _git(code, "add", "-A")
            _git(code, "commit", "-m", "init")

            # Headless CLI script that reads {prompt_file} and updates app.py.
            py = sys.executable.replace("\\", "/")
            cmd = (
                f'"{py}" -c "import pathlib; '
                "assert pathlib.Path('{prompt_file}').is_file(); "
                "pathlib.Path('app.py').write_text('VALUE = 2\\n', encoding='utf-8')\""
            )
            repo = {
                "id": "repo-me-app", "type": "repo", "title": "App",
                "created": "2026-11-29", "updated": "2026-11-29",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "reach": "shadow",
                "executor": "cli", "executor_command": cmd,
                "trust_checks": "host", "require_tests": "false",
                "checks": f'"{py}" -c "import app; assert app.VALUE in (1, 2)"',
            }
            (root / "context/repos/app.md").write_text(
                frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
            body = (
                "Update the VALUE constant in app.py from one to two using the configured "
                "pluggable headless CLI executor while keeping Stead's spec approval, "
                "containment verification, checks execution, and git commit flow intact.\n\n"
                "## Acceptance criteria\n"
                "- [ ] VALUE is 2\n"
            )
            contrib_id = "contribution-me-app-issue-54"
            contrib = {
                "id": contrib_id, "type": "contribution", "title": "Use CLI executor",
                "created": "2026-11-29", "updated": "2026-11-29",
                "repo": "repo-me-app", "kind": "issue", "number": 54,
                "role": "author", "state": "open", "tags": ["feature-spec"],
            }
            (root / "context/contributions/issue-54.md").write_text(
                frontmatter.dumps(contrib, body), encoding="utf-8")
            db.init_db(root)
            spec_approval.approve(root, contrib_id)

            result = agent.build(root, contrib_id)
            self.assertEqual(result["executor"], "cli")
            self.assertTrue(result["commit"])
            committed = _git(code, "show", f"{result['branch']}:app.py")
            self.assertEqual(committed.strip(), "VALUE = 2")
            # Prompt file must not be committed.
            tree_files = _git(code, "ls-tree", "--name-only", result["branch"]).splitlines()
            self.assertNotIn(executor.PROMPT_FILENAME, tree_files)


if __name__ == "__main__":
    unittest.main()
