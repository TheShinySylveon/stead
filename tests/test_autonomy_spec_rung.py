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
            autonomy.set_repo(root, "repo-acme-demo", reach="spec", code_path=str(code))
            commands.cmd_contribution_add(
                root, "Add docs spec", "repo-acme-demo", kind="issue", number=42,
                role="author", state="open",
            )
            # Mark contribution enabled with feature-spec tag
            from ctx import frontmatter, objects
            cpath, cmeta, cbody = objects.find(root, "contribution", "contribution-acme-demo-issue-42")
            cmeta["tags"] = ["feature-spec"]
            cpath.write_text(frontmatter.dumps(cmeta, cbody), encoding="utf-8")

            def runner_with_code(argv, _cwd):
                if "branch" in argv and "--list" in argv:
                    return "  stead/42-add-docs-spec\n"
                if "rev-list" in argv:
                    return "1\n"
                if "diff" in argv and "--name-only" in argv:
                    self.assertIn("--no-renames", argv)
                    self.assertIn("-z", argv)
                    return "docs/spec.md\x00ctx/app.py\x00"
                raise AssertionError(f"unexpected call: {argv}")

            with self.assertRaises(publish.PublishError) as ctx_err:
                publish.publish(root, "contribution-acme-demo-issue-42", runner=runner_with_code, code=code)
            self.assertIn("ctx/app.py", str(ctx_err.exception))

            pushed = []

            def runner_docs_only(argv, _cwd):
                pushed.append(argv)
                if "branch" in argv and "--list" in argv:
                    return "  stead/42-add-docs-spec\n"
                if "rev-list" in argv:
                    return "1\n"
                if "diff" in argv and "--name-only" in argv:
                    return ".stead/specs/42.md\x00docs/café.md\x00"
                if "push" in argv:
                    return ""
                if argv[:3] == ["gh", "pr", "create"]:
                    return "https://github.com/acme/demo/pull/99\n"
                return ""

            res = publish.publish(root, "contribution-acme-demo-issue-42", runner=runner_docs_only, code=code)
            self.assertEqual(res["url"], "https://github.com/acme/demo/pull/99")


if __name__ == "__main__":
    unittest.main()
