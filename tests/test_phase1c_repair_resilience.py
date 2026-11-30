"""Tests for Phase 1C: check auto-detection, merge --cleanup, model retry/caching, and stead repair."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from ctx import models, repair, safety, ui, ui_server


class DetectChecksTests(unittest.TestCase):
    def test_detects_python_node_rust_go_and_make(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            rust = base / "rust"
            rust.mkdir()
            (rust / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
            self.assertEqual(safety.detect_checks(rust)["command"], "cargo test")

            go = base / "go"
            go.mkdir()
            (go / "go.mod").write_text("module example.com/x\n", encoding="utf-8")
            self.assertEqual(safety.detect_checks(go)["command"], "go test ./...")

            node = base / "node"
            node.mkdir()
            (node / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
            self.assertEqual(safety.detect_checks(node)["command"], "npm test")

            py = base / "py"
            py.mkdir()
            (py / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
            self.assertEqual(safety.detect_checks(py)["command"], "pytest")

            mk = base / "mk"
            mk.mkdir()
            (mk / "Makefile").write_text("test:\n\techo ok\n", encoding="utf-8")
            self.assertEqual(safety.detect_checks(mk)["command"], "make test")

            empty = base / "empty"
            empty.mkdir()
            self.assertFalse(safety.detect_checks(empty)["detected"])

            # Ambiguous Python tests (plain functions with no pytest/unittest import) stay undetected
            ambig = base / "ambig"
            (ambig / "tests").mkdir(parents=True)
            (ambig / "tests" / "test_foo.py").write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
            self.assertFalse(safety.detect_checks(ambig)["detected"])

            # Explicit unittest import -> unittest
            ut = base / "ut"
            (ut / "tests").mkdir(parents=True)
            (ut / "tests" / "test_bar.py").write_text("import unittest\n", encoding="utf-8")
            self.assertEqual(safety.detect_checks(ut)["command"], "python -m unittest discover -s tests -b")

            # Explicit pytest import -> pytest
            pt = base / "pt"
            (pt / "tests").mkdir(parents=True)
            (pt / "tests" / "test_baz.py").write_text("import pytest\n", encoding="utf-8")
            self.assertEqual(safety.detect_checks(pt)["command"], "pytest")


class ModelResilienceTests(unittest.TestCase):
    def test_anthropic_prompt_caching_and_custom_max_tokens(self) -> None:
        url, headers, body = models._request({
            "provider": "anthropic",
            "base_url": "https://api.anthropic.com/v1",
            "name": "claude-3-7-sonnet",
            "api_key": "sk-test",
            "max_tokens": 16384,
            "prompt_caching": True,
        }, "hello", 0.0)
        self.assertTrue(url.endswith("/messages"))
        self.assertEqual(headers["anthropic-beta"], "prompt-caching-2024-07-31")
        self.assertEqual(body["max_tokens"], 16384)
        self.assertIsInstance(body["messages"][0]["content"], list)
        self.assertEqual(body["messages"][0]["content"][0]["cache_control"], {"type": "ephemeral"})

    def test_resolve_carries_max_tokens_and_prompt_caching_from_saved_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            from ctx import config
            config.save_model(root, {
                "provider": "anthropic",
                "base_url": "https://api.anthropic.com/v1",
                "name": "claude-3-7-sonnet",
                "api_key": "sk-test",
                "max_tokens": 12000,
                "prompt_caching": True,
            })
            resolved = models.resolve(root, "build")
            self.assertEqual(resolved["max_tokens"], 12000)
            self.assertTrue(resolved["prompt_caching"])
            _url, headers, body = models._request(resolved, "hi", 0.0)
            self.assertEqual(body["max_tokens"], 12000)
            self.assertEqual(headers["anthropic-beta"], "prompt-caching-2024-07-31")

    def test_post_retries_transient_503_and_succeeds(self) -> None:
        calls = {"n": 0}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def read(self, _n=-1):
                return b'{"ok": true}'

        def fake_open(_req, timeout=30):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(
                    "https://example.test", 503, "Service Unavailable",
                    {"Retry-After": "0"}, io.BytesIO(b"overloaded"),
                )
            return FakeResp()

        with patch.object(models._OPENER, "open", side_effect=fake_open), \
             patch.object(models, "_sleep"):
            out = models._post("https://example.test", {"a": 1}, {}, "", 5.0)
        self.assertEqual(out, {"ok": True})
        self.assertEqual(calls["n"], 2)


class RepairCiTests(unittest.TestCase):
    def test_fetch_failed_ci_logs_extracts_run_id_and_logs(self) -> None:
        def fake_runner(argv, _cwd):
            if argv[:3] == ["gh", "pr", "checks"]:
                return json.dumps([
                    {"name": "tests", "state": "FAILURE", "bucket": "fail",
                     "link": "https://github.com/org/repo/actions/runs/987654/job/1"},
                    {"name": "lint", "state": "SUCCESS", "bucket": "pass", "link": ""},
                ])
            if argv[:3] == ["gh", "run", "view"]:
                self.assertEqual(argv[3], "987654")
                return "AssertionError: expected 1 == 2"
            raise AssertionError(f"unexpected argv: {argv}")

        with tempfile.TemporaryDirectory() as tmp:
            info = repair.fetch_failed_ci_logs(Path(tmp), "stead/1-demo", runner=fake_runner)
        self.assertEqual(info["failed_checks"], ["tests"])
        self.assertEqual(info["run_ids"], ["987654"])
        self.assertIn("AssertionError", info["log"])

    def test_repair_and_detect_checks_in_admin_only_paths_and_cockpit(self) -> None:
        self.assertIn("/api/repair", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/repo/detect-checks", ui_server.ADMIN_ONLY_PATHS)
        html = ui.render_page()
        self.assertIn("data-detect-checks", html)
        self.assertIn("data-repair-ci", html)


if __name__ == "__main__":
    unittest.main()
