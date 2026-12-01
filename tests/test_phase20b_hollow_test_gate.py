"""Tests for Phase 20B: AST & heuristic hollow-test assertion gate."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import agent, cli, db, frontmatter, review, spec as spec_approval, test_quality, ui


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


class TestQualityUnitTests(unittest.TestCase):
    def test_non_test_path_is_ignored(self) -> None:
        self.assertEqual(test_quality.check_test_file("ctx/app.py", "import os\n"), [])

    def test_python_ast_detects_no_test_functions_hollow_and_tautological(self) -> None:
        hits = test_quality.check_test_file("tests/test_new_mod.py", "import new_mod\n")
        self.assertEqual([h["rule"] for h in hits], ["no-test-functions"])

        hits_import = test_quality.check_test_file(
            "tests/test_new_mod.py",
            "import new_mod\n\ndef test_x():\n    import new_mod\n",
        )
        self.assertEqual([h["rule"] for h in hits_import], ["hollow-test"])
        self.assertEqual(hits_import[0]["function"], "test_x")

        hits_unasserted = test_quality.check_test_file(
            "tests/test_new_mod.py",
            "import new_mod\n\ndef test_run():\n    new_mod.run()\n",
        )
        self.assertEqual([h["rule"] for h in hits_unasserted], ["hollow-test"])

        for bad in (
            "def test_x():\n    assert True\n",
            "def test_x():\n    assert 1 == 1\n",
            "def test_x():\n    assert not False\n",
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n",
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertFalse(False)\n",
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 1)\n",
        ):
            with self.subTest(bad=bad):
                res = test_quality.check_test_file("tests/test_taut.py", bad)
                self.assertEqual([h["rule"] for h in res], ["tautological-assert"])

    def test_python_ast_allows_meaningful_assertions_and_skips(self) -> None:
        valid = (
            "import unittest\n"
            "import pytest\n"
            "import new_mod\n\n"
            "def test_fn():\n"
            "    assert new_mod.val() == 42\n\n"
            "def test_raises():\n"
            "    with pytest.raises(ValueError):\n"
            "        new_mod.bad()\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_eq(self):\n"
            "        self.assertEqual(new_mod.add(2, 3), 5)\n"
            "    def test_true_call(self):\n"
            "        self.assertTrue(new_mod.ok())\n"
            "    def test_err(self):\n"
            "        with self.assertRaises(ValueError):\n"
            "            new_mod.fail()\n"
            "    @unittest.skip('checked by review.py')\n"
            "    def test_skipped(self):\n"
            "        pass\n"
        )
        self.assertEqual(test_quality.check_test_file("tests/test_valid.py", valid), [])

    def test_js_go_rust_hollow_and_valid_tests(self) -> None:
        self.assertEqual(
            [h["rule"] for h in test_quality.check_test_file(
                "src/app.test.js",
                "test('smoke', () => { expect(true).toBe(true); });\n",
            )],
            ["tautological-assert"],
        )
        self.assertEqual(
            [h["rule"] for h in test_quality.check_test_file(
                "src/app.spec.ts",
                "import { run } from './app';\nit('runs', () => { run(); });\n",
            )],
            ["hollow-test"],
        )
        self.assertEqual(
            test_quality.check_test_file(
                "src/app.test.mjs",
                "test('adds', () => { expect(add(1, 2)).toBe(3); });\n",
            ),
            [],
        )
        self.assertEqual(
            test_quality.check_test_file(
                "src/app.test.cjs",
                "const assert = require('node:assert');\ntest('ok', () => { assert.equal(fn(), 1); });\n",
            ),
            [],
        )

        self.assertEqual(
            [h["rule"] for h in test_quality.check_test_file(
                "pkg/app_test.go",
                "package pkg\nimport \"testing\"\nfunc TestSmoke(t *testing.T) { _ = Run() }\n",
            )],
            ["hollow-test"],
        )
        self.assertEqual(
            test_quality.check_test_file(
                "pkg/app_test.go",
                "package pkg\nimport \"testing\"\nfunc TestReal(t *testing.T) { if Run() != 1 { t.Fatal(\"bad\") } }\n",
            ),
            [],
        )

        self.assertEqual(
            [h["rule"] for h in test_quality.check_test_file(
                "tests/smoke_test.rs",
                "#[test]\nfn smoke() { let _ = app::run(); }\n",
            )],
            ["hollow-test"],
        )
        self.assertEqual(
            test_quality.check_test_file(
                "tests/real_test.rs",
                "#[test]\nfn real() { assert_eq!(app::run(), 42); }\n"
                "#[test]\n#[should_panic]\nfn boom() { app::panic_now(); }\n",
            ),
            [],
        )

    def test_check_diff_tests_covers_new_and_modified_test_files(self) -> None:
        mod_hollow_diff = (
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\n"
            "--- a/tests/test_existing.py\n"
            "+++ b/tests/test_existing.py\n"
            "@@ -10,0 +11,3 @@\n"
            "+def test_added_hollow():\n"
            "+    import new_mod\n"
        )
        hits = test_quality.check_diff_tests(mod_hollow_diff)
        self.assertEqual([h["rule"] for h in hits], ["hollow-test"])
        self.assertEqual(hits[0]["function"], "test_added_hollow")

        # Adding a single assertion line to an existing test must not trigger no-test-functions.
        mod_line_diff = (
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\n"
            "--- a/tests/test_existing.py\n"
            "+++ b/tests/test_existing.py\n"
            "@@ -10,0 +11,1 @@\n"
            "+    assert app.val() == 42\n"
        )
        self.assertEqual(test_quality.check_diff_tests(mod_line_diff), [])


class HollowTestPipelineIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ctx"
        self.code = Path(self._tmp.name) / "code"
        for folder in ("context/repos", "context/contributions", "context/documents"):
            (self.root / folder).mkdir(parents=True)
        self.code.mkdir()
        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test")
        (self.code / "app.py").write_text("def base():\n    return 1\n", encoding="utf-8")
        (self.code / "tests").mkdir()
        (self.code / "tests/test_base.py").write_text(
            "import app\n\ndef test_base():\n    assert app.base() == 1\n\ntest_base()\n",
            encoding="utf-8",
        )
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "base")

        repo = {
            "id": "repo-me-app",
            "type": "repo",
            "title": "App",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "status": "active",
            "kind": "own",
            "default_branch": "main",
            "code_path": str(self.code),
            "reach": "draft-pr",
            "trigger": "on-demand",
            "require_tests": "true",
            "checks": (
                "python -c \"import glob, runpy; "
                "[runpy.run_path(p) for p in sorted(glob.glob('tests/test_*.py'))]\""
            ),
        }
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"),
            encoding="utf-8",
        )
        body = (
            "Add a standalone new_mod module exposing a deterministic val() helper that "
            "returns 42 so callers can import and query it cleanly without altering the "
            "existing app.py behavior, and cover the new behavior with real unit tests.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] `new_mod.val()` returns 42\n"
        )
        spec = {
            "id": "contribution-me-app-issue-99",
            "type": "contribution",
            "title": "Add new_mod.val",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "repo": "repo-me-app",
            "kind": "issue",
            "number": 99,
            "role": "author",
            "state": "open",
            "ci": "none",
            "review": "none",
            "method": "builtin",
            "visibility": "public",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/issue-99.md").write_text(
            frontmatter.dumps(spec, body),
            encoding="utf-8",
        )
        db.init_db(self.root)
        spec_approval.approve(self.root, "contribution-me-app-issue-99")

    def _set_repo(self, **fields) -> None:
        path = self.root / "context/repos/app.md"
        meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        for key, value in fields.items():
            if value is None:
                meta.pop(key, None)
            else:
                meta[key] = value
        path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

    def _responder(self, replies: list[dict], prompts: list[str] | None = None):
        queue = list(replies)

        def respond(prompt: str) -> str:
            if prompts is not None:
                prompts.append(prompt)
            if not queue:
                raise AssertionError("model called more times than scripted")
            return json.dumps(queue.pop(0))

        return respond

    def test_agent_build_rejects_import_error_exploit_and_repairs_to_real_assert(self) -> None:
        # With repair_rounds=0, the hollow test stops at the gate without running fail-before.
        with self.assertRaises(agent.BuildError) as caught:
            agent.build(
                self.root,
                "contribution-me-app-issue-99",
                responder=self._responder([
                    {"action": "plan", "summary": "Add new_mod and hollow test."},
                    {"action": "write", "path": "new_mod.py", "content": "def val():\n    return 42\n"},
                    {
                        "action": "write",
                        "path": "tests/test_new_mod.py",
                        "content": "import new_mod\n\ndef test_smoke():\n    assert True\n",
                    },
                    {"action": "finish", "summary": "Done."},
                ]),
                repair_rounds=0,
            )
        self.assertEqual(caught.exception.reason, "gate")
        self.assertIn("hollow", str(caught.exception))
        self.assertIn("tautological-assert", str(caught.exception))

        prompts: list[str] = []
        responder = self._responder(
            [
                {"action": "plan", "summary": "Add new_mod and test."},
                {"action": "write", "path": "new_mod.py", "content": "def val():\n    return 42\n"},
                {
                    "action": "write",
                    "path": "tests/test_new_mod.py",
                    "content": "import new_mod\n\ndef test_smoke():\n    assert True\n\ntest_smoke()\n",
                },
                {"action": "finish", "summary": "Smoke test."},
                {
                    "action": "write",
                    "path": "tests/test_new_mod.py",
                    "content": (
                        "import new_mod\n\n"
                        "def test_smoke():\n"
                        "    assert new_mod.val() == 42\n\n"
                        "test_smoke()\n"
                    ),
                },
                {"action": "finish", "summary": "Real assertion added."},
            ],
            prompts=prompts,
        )
        result = agent.build(
            self.root,
            "contribution-me-app-issue-99",
            responder=responder,
            repair_rounds=1,
            retry=True,
        )
        self.assertTrue(result["ok"])
        self.assertTrue(any("tautological-assert" in p and "test_smoke" in p for p in prompts))

    def test_review_static_diff_rejects_hollow_test_and_respects_opt_out(self) -> None:
        hollow_diff = (
            "diff --git a/new_mod.py b/new_mod.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/new_mod.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def val():\n"
            "+    return 42\n"
            "diff --git a/tests/test_new_mod.py b/tests/test_new_mod.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/tests/test_new_mod.py\n"
            "@@ -0,0 +1,3 @@\n"
            "+import new_mod\n"
            "+def test_smoke():\n"
            "+    new_mod.val()\n"
        )
        called: list[str] = []
        res = review.review(
            self.root,
            "contribution-me-app-issue-99",
            runner=lambda _argv, _cwd: hollow_diff,
            responder=lambda p: (called.append(p), '{"verdict":"approve"}')[1],
        )
        self.assertEqual(res["verdict"], "reject")
        self.assertEqual(res["model"], "static-check")
        self.assertEqual(called, [])
        rules = {(f["severity"], f["rule"]) for f in res["static_findings"]}
        self.assertIn(("hard", "hollow-test"), rules)

        # Opting out via allow_smoke_only_tests=true lets both build and review proceed.
        self._set_repo(allow_smoke_only_tests="true")
        ok_res = review.review(
            self.root,
            "contribution-me-app-issue-99",
            runner=lambda _argv, _cwd: hollow_diff,
            responder=lambda _p: json.dumps({
                "verdict": "approve",
                "reason": "Opted out for smoke test.",
                "tests_verified": True,
                "criteria": [{"criterion": "new_mod.val() returns 42", "status": "met", "evidence": "new_mod.py:1"}],
                "unmet": [],
            }),
        )
        self.assertEqual(ok_res["verdict"], "approve")

        build_res = agent.build(
            self.root,
            "contribution-me-app-issue-99",
            responder=self._responder([
                {"action": "plan", "summary": "Add new_mod + smoke test."},
                {"action": "write", "path": "new_mod.py", "content": "def val():\n    return 42\n"},
                {
                    "action": "write",
                    "path": "tests/test_new_mod.py",
                    "content": "import new_mod\n\ndef test_smoke():\n    assert True\n\ntest_smoke()\n",
                },
                {"action": "finish", "summary": "Smoke test allowed."},
            ]),
            repair_rounds=0,
            retry=True,
        )
        self.assertTrue(build_res["ok"])

    def test_cli_and_cockpit_parity_for_allow_smoke_only_tests_and_test_quality(self) -> None:
        # CLI sets allow_smoke_only_tests=true and Cockpit snapshot reflects it.
        self.assertEqual(
            cli.main(["--root", str(self.root), "repo", "set", "repo-me-app",
                      "--set", "allow_smoke_only_tests=true"]),
            0,
        )
        snap = ui.snapshot(self.root)
        self.assertIs(snap["repos"][0]["allow_smoke_only_tests"], True)

        # Cockpit /api/repo turns it back off, matching CLI --set allow_smoke_only_tests=false.
        status, body, _ct = ui.dispatch(
            self.root,
            "POST",
            "/api/repo",
            {},
            {"id": "repo-me-app", "allow_smoke_only_tests": "off"},
            token_ok=True,
        )
        self.assertEqual(status, 200, body)
        self.assertIs(ui.snapshot(self.root)["repos"][0]["allow_smoke_only_tests"], False)

        # CLI `stead test-quality --path ... --json` and Cockpit `POST /api/test-quality` share inspect_target.
        hollow_file = self.code / "tests/test_hollow.py"
        hollow_file.write_text("import app\n\ndef test_x():\n    assert True\n", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.main(["--root", str(self.root), "test-quality",
                           "--path", str(hollow_file), "--json"])
        self.assertEqual(rc, 1)
        cli_payload = json.loads(out.getvalue())
        self.assertFalse(cli_payload["ok"])
        self.assertEqual(cli_payload["findings"][0]["rule"], "tautological-assert")

        status, api_body, _ct = ui.dispatch(
            self.root,
            "POST",
            "/api/test-quality",
            {},
            {"path": str(hollow_file)},
            token_ok=True,
        )
        self.assertEqual(status, 200, api_body)
        api_payload = json.loads(api_body)
        self.assertEqual(api_payload["findings"], cli_payload["findings"])


if __name__ == "__main__":
    unittest.main()
