"""Tests for wheel packaging, bundled factories fallback, and release config."""

from __future__ import annotations

import tempfile
import tomllib
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import factory

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestPackaging(unittest.TestCase):
    def test_pyproject_declares_bundled_factories_and_excludes_runs(self) -> None:
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        st = data["tool"]["setuptools"]
        self.assertIn("ctx._bundled_factories", st["packages"])
        self.assertEqual(st["package-dir"]["ctx._bundled_factories"], "factories")
        pkg_data = st["package-data"]["ctx._bundled_factories"]
        self.assertIn("*/FACTORY.md", pkg_data)
        self.assertIn("*/prompts/*.md", pkg_data)
        self.assertIn("*/evals/*.json", pkg_data)
        self.assertIn("*/evals/pipeline/*.json", pkg_data)
        excl = st["exclude-package-data"]["ctx._bundled_factories"]
        self.assertIn("*/runs/*", excl)
        self.assertIn("*/results/*", excl)

    def test_bundled_factories_source_falls_back_to_wheel_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp).resolve() / "site-packages"
            pkg = site / "ctx"
            bundled = pkg / "_bundled_factories" / "feature-builder"
            bundled.mkdir(parents=True)
            (bundled / "FACTORY.md").write_text("# Feature Builder\n", encoding="utf-8")

            found = factory._bundled_factories_source(pkg)
            self.assertEqual(found, pkg / "_bundled_factories")

    def test_seed_builtin_factories_uses_bundled_fallback_and_skips_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            bundled_root = base / "_bundled_factories"
            fb = bundled_root / "feature-builder"
            (fb / "prompts").mkdir(parents=True)
            (fb / "runs" / "old-run").mkdir(parents=True)
            (fb / "results").mkdir(parents=True)
            (fb / "FACTORY.md").write_text("# Feature Builder\n", encoding="utf-8")
            (fb / "prompts" / "v2.md").write_text("prompt\n", encoding="utf-8")
            (fb / "runs" / "old-run" / "run.json").write_text("{}", encoding="utf-8")
            (fb / "results" / "r.json").write_text("{}", encoding="utf-8")
            # Non-factory directory without FACTORY.md should be ignored
            (bundled_root / "__pycache__").mkdir()

            store = base / "store"
            store.mkdir()
            with mock.patch.object(factory, "_bundled_factories_source", return_value=bundled_root):
                seeded = factory.seed_builtin_factories(store)
                self.assertEqual(seeded, 1)
                self.assertTrue((store / "factories" / "feature-builder" / "FACTORY.md").is_file())
                self.assertTrue((store / "factories" / "feature-builder" / "prompts" / "v2.md").is_file())
                self.assertFalse((store / "factories" / "feature-builder" / "runs").exists())
                self.assertFalse((store / "factories" / "feature-builder" / "results").exists())
                self.assertFalse((store / "factories" / "__pycache__").exists())
                # Second call is idempotent and does not overwrite
                self.assertEqual(factory.seed_builtin_factories(store), 0)

    def test_release_workflow_exists_and_uses_github_release(self) -> None:
        wf = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("gh release create", wf)
        self.assertIn("SHA256SUMS.txt", wf)
        self.assertIn("python -m build", wf)


if __name__ == "__main__":
    unittest.main()
