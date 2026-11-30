"""Tests for the unified observe/spec/build/deliver autonomy ladder and docs-only spec rung."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ctx import autonomy, commands, db, publish


class UnifiedAutonomyLadderTests(unittest.TestCase):
    def test_universal_aliases_normalize_and_respect_install_ceiling(self) -> None:
        self.assertEqual(autonomy.normalize_reach("observe"), "shadow")
        self.assertEqual(autonomy.normalize_reach("spec"), "spec")
        self.assertEqual(autonomy.normalize_reach("build"), "pr")
        self.assertEqual(autonomy.normalize_reach("deliver"), "merge")
        self.assertEqual(autonomy.universal_label("shadow"), "observe")
        self.assertEqual(autonomy.universal_label("spec"), "spec")
        self.assertEqual(autonomy.universal_label("pr"), "build")
        self.assertEqual(autonomy.universal_label("merge"), "deliver")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            defaults = autonomy.set_defaults(root, reach="spec")
            self.assertEqual(defaults["reach"], "spec")
            with self.assertRaises(autonomy.AutonomyError):
                autonomy.set_defaults(root, reach="deliver")

    def test_spec_rung_path_guard(self) -> None:
        self.assertTrue(autonomy.is_docs_only_path(".stead/specs/feat.md"))
        self.assertTrue(autonomy.is_docs_only_path("docs/architecture.md"))
        self.assertTrue(autonomy.is_docs_only_path("README.md"))
        self.assertFalse(autonomy.is_docs_only_path("ctx/agent.py"))
        self.assertFalse(autonomy.is_docs_only_path("src/app.ts"))
        self.assertFalse(autonomy.is_docs_only_path("../outside.md"))
        self.assertEqual(
            autonomy.spec_rung_violations(["docs/a.md", "ctx/cli.py", ".stead/repo.md"]),
            ["ctx/cli.py"],
        )

    def test_publish_refuses_code_changes_at_spec_rung_and_allows_docs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "store"
            code = Path(tmp) / "code"
            root.mkdir()
            code.mkdir()
            db.init_db(root)
            commands.cmd_repo_add(root, "demo", kind="own", url="https://github.com/acme/demo")
            autonomy.set_repo(root, "repo-demo", reach="spec", code_path=str(code))
            commands.cmd_contribution_add(
                root, "Add docs spec", "repo-demo", kind="issue", number=42,
                role="author", state="open",
            )
            # Mark contribution enabled with feature-spec tag
            from ctx import frontmatter, objects
            cpath, cmeta, cbody = objects.find(root, "contribution", "contribution-demo-issue-42")
            cmeta["tags"] = ["feature-spec"]
            frontmatter.write_file(cpath, cmeta, cbody)

            def runner_with_code(argv, _cwd):
                if argv[:3] == ["git", "branch", "--list"]:
                    return "  stead/42-add-docs-spec\n"
                if argv[:3] == ["git", "rev-list", "--count"]:
                    return "1\n"
                if argv[:3] == ["git", "diff", "--name-only"]:
                    return "docs/spec.md\nctx/app.py\n"
                raise AssertionError(f"unexpected call: {argv}")

            with self.assertRaises(publish.PublishError) as ctx_err:
                publish.publish(root, "contribution-demo-issue-42", runner=runner_with_code, code=code)
            self.assertIn("ctx/app.py", str(ctx_err.exception))

            pushed = []

            def runner_docs_only(argv, _cwd):
                pushed.append(argv)
                if argv[:3] == ["git", "branch", "--list"]:
                    return "  stead/42-add-docs-spec\n"
                if argv[:3] == ["git", "rev-list", "--count"]:
                    return "1\n"
                if argv[:3] == ["git", "diff", "--name-only"]:
                    return ".stead/specs/42.md\ndocs/plan.md\n"
                if argv[:2] == ["git", "push"]:
                    return ""
                if argv[:3] == ["gh", "pr", "create"]:
                    return "https://github.com/acme/demo/pull/99\n"
                return ""

            res = publish.publish(root, "contribution-demo-issue-42", runner=runner_docs_only, code=code)
            self.assertEqual(res["url"], "https://github.com/acme/demo/pull/99")


if __name__ == "__main__":
    unittest.main()
