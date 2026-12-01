"""Phase 16A tests: version sync, Python 3.14 & release workflow gates, hardened Dockerfile & stead upgrade."""

from __future__ import annotations

import io
import json
import re
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import ctx
from ctx import cli, db, factory, ui

REPO_ROOT = Path(__file__).resolve().parent.parent


class Phase16ADistributionTests(unittest.TestCase):
    def test_version_sync_between_pyproject_package_and_cli(self) -> None:
        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        pkg_ver = pyproject["project"]["version"]
        self.assertEqual(pkg_ver, ctx.__version__)
        self.assertIn("Programming Language :: Python :: 3.14", pyproject["project"]["classifiers"])

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["version"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), pkg_ver)

    def test_ci_and_release_workflows_and_dockerfile_hardening(self) -> None:
        ci_text = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn('"3.14"', ci_text)

        rel_text = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
        self.assertIn("pypa/gh-action-pypi-publish@release/v1", rel_text)
        self.assertIn("id-token: write", rel_text)
        self.assertIn("linux/amd64,linux/arm64", rel_text)
        self.assertIn("ruff check", rel_text)
        self.assertIn("test_cockpit_js.mjs", rel_text)
        self.assertIn("does not match package version", rel_text)

        df_text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertRegex(df_text, r"FROM python:3\.12-slim@sha256:[0-9a-f]{64}")
        self.assertNotIn("COPY --chown=stead:stead context", df_text)
        self.assertNotIn("COPY --chown=stead:stead inbox", df_text)
        self.assertIn("HEALTHCHECK", df_text)
        self.assertIn("/healthz", df_text)


class Phase16AFactoryUpgradeTests(unittest.TestCase):
    def test_upgrade_dry_run_and_apply_preserves_runs_and_custom_factories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with redirect_stdout(io.StringIO()):
                cli.main(["--root", str(root), "init"])

            # Simulate an older workspace: modify one shipped prompt, remove one eval,
            # and add a run log + a custom user factory that must remain untouched.
            fb_prompt = root / "factories/feature-builder/prompts/v2.md"
            original_prompt = fb_prompt.read_text(encoding="utf-8")
            fb_prompt.write_text("# Old shipped prompt\n", encoding="utf-8")

            eval_files = sorted((root / "factories/feature-builder/evals").glob("*.json"))
            self.assertTrue(eval_files)
            removed_eval = eval_files[0]
            removed_eval.unlink()

            run_log = root / "factories/feature-builder/runs/2026-01-01-keep/run.json"
            run_log.parent.mkdir(parents=True)
            run_log.write_text('{"keep": true}\n', encoding="utf-8")

            custom_factory = root / "factories/my-custom/FACTORY.md"
            custom_factory.parent.mkdir(parents=True)
            custom_factory.write_text("# Custom user factory\n", encoding="utf-8")

            # Dry-run reports added + updated without modifying disk.
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "upgrade", "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            preview = json.loads(buf.getvalue())
            self.assertTrue(preview["dry_run"])
            self.assertIn("factories/feature-builder/prompts/v2.md", preview["updated"])
            self.assertIn(f"factories/feature-builder/evals/{removed_eval.name}", preview["added"])
            self.assertEqual(fb_prompt.read_text(encoding="utf-8"), "# Old shipped prompt\n")
            self.assertFalse(removed_eval.exists())

            # API parity: POST /api/upgrade applies updates cleanly.
            st, raw, _ct = ui.dispatch(
                root, "POST", "/api/upgrade", {}, {"dry_run": False}, token_ok=True,
            )
            self.assertEqual(st, 200, raw)
            applied = json.loads(raw)
            self.assertFalse(applied["dry_run"])
            self.assertEqual(fb_prompt.read_text(encoding="utf-8"), original_prompt)
            self.assertTrue(removed_eval.is_file())
            self.assertTrue(run_log.is_file())
            self.assertEqual(custom_factory.read_text(encoding="utf-8"), "# Custom user factory\n")

            # Second run is a no-op (0 added, 0 updated).
            res2 = factory.upgrade_factories(root, apply=False)
            self.assertEqual(res2["added"], [])
            self.assertEqual(res2["updated"], [])
            self.assertTrue(res2["unchanged"])

            # `stead init --update-factories` also pulls shipped updates.
            fb_prompt.write_text("# Stale again\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                rc = cli.main(["--root", str(root), "init", "--update-factories"])
            self.assertEqual(rc, 0)
            self.assertEqual(fb_prompt.read_text(encoding="utf-8"), original_prompt)
            self.assertTrue(db.db_path(root).is_file())

    def test_in_place_dev_checkout_upgrade_is_noop(self) -> None:
        res = factory.upgrade_factories(REPO_ROOT, apply=False)
        self.assertTrue(res["in_place"])
        self.assertEqual(res["added"], [])
        self.assertEqual(res["updated"], [])
        self.assertTrue(re.match(r"^\d+\.\d+\.\d+", ctx.__version__))


if __name__ == "__main__":
    unittest.main()
