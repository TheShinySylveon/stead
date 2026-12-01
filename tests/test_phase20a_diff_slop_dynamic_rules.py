"""Tests for Phase 20A: diff-hunk anti-slop gate, dynamic slop-rules.json, and CLI/Cockpit parity."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import agent, cli, db, frontmatter, slop, spec as spec_approval, stead_publish, ui, writeback


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


class DiffHunkSlopUnitTest(unittest.TestCase):
    def test_added_blocks_from_diff_ignores_untouched_legacy_slop(self) -> None:
        lines = [f"x_{i} = {i}" for i in range(1, 60)]
        # Legacy bare except at line 10 (index 9)
        lines[9] = "try:\n    a = 1\nexcept:\n    pass"
        old_text = "\n".join(lines) + "\n"

        # Edit only lines 1-3; legacy line 10 untouched
        edited = list(lines)
        edited[0] = "x_1 = 100"
        edited[1] = "x_2 = 200"
        edited[2] = "x_3 = 300"
        new_text = "\n".join(edited) + "\n"

        added = slop.added_blocks_from_diff(old_text, new_text)
        self.assertIn("x_1 = 100", added)
        self.assertNotIn("except:", added)
        self.assertEqual(slop.hard_flags("app.py", added), [])

        # Now also add a new bare except at line 50
        edited[49] = "try:\n    b = 2\nexcept:\n    pass"
        new_with_slop = "\n".join(edited) + "\n"
        added_bad = slop.added_blocks_from_diff(old_text, new_with_slop)
        flags = slop.hard_flags("app.py", added_bad)
        self.assertTrue(any(f["rule"] == "bare-except" for f in flags))

    def test_slop_flags_for_diff_parses_unified_diff(self) -> None:
        diff_text = (
            "diff --git a/a.py b/a.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/a.py\n"
            "+++ b/a.py\n"
            "@@ -1,3 +1,6 @@\n"
            " def ok():\n"
            "+    try:\n"
            "+        val = 1\n"
            "+    except:\n"
            "+        val = 0\n"
            "     return 1\n"
            "diff --git a/b.js b/b.js\n"
            "--- a/b.js\n"
            "+++ b/b.js\n"
            "@@ -1,2 +1,3 @@\n"
            "+eval('1+1');\n"
            " const x = 1;\n"
        )
        custom = [{
            "id": "no-eval",
            "extensions": [".py", ".js"],
            "pattern": r"\beval\s*\(",
            "message": "avoid eval()",
            "hard": True,
        }]
        findings = slop.slop_flags_for_diff(diff_text, custom_rules=custom)
        by_pair = {(f["path"], f["rule"]) for f in findings}
        self.assertIn(("a.py", "bare-except"), by_pair)
        self.assertIn(("b.js", "no-eval"), by_pair)


class DynamicSlopRulesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "context").mkdir(parents=True)

    def test_redos_and_schema_validation(self) -> None:
        bad_cases = [
            {"id": "bad-redos-1", "extensions": [".py"], "pattern": r"(a+)+", "message": "bad", "hard": True},
            {"id": "bad-redos-2", "extensions": ["*"], "pattern": r"(.*)*", "message": "bad", "hard": True},
            {"id": "bad-redos-3", "extensions": ["*"], "pattern": r".*.*.*", "message": "bad", "hard": True},
            {"id": "BadUpper", "extensions": ["*"], "pattern": r"foo", "message": "bad", "hard": True},
            {"id": "x", "extensions": ["*"], "pattern": r"foo", "message": "bad", "hard": True},
            {"id": "no-msg", "extensions": ["*"], "pattern": r"foo", "message": "   ", "hard": True},
            {"id": "not-bool", "extensions": ["*"], "pattern": r"foo", "message": "m", "hard": "true"},
            {"id": "bad-ext", "extensions": ["py"], "pattern": r"foo", "message": "m", "hard": True},
            {"id": "too-long", "extensions": ["*"], "pattern": "a" * 241, "message": "m", "hard": True},
            {"id": "bad-regex", "extensions": ["*"], "pattern": r"[unclosed", "message": "m", "hard": True},
        ]
        for case in bad_cases:
            with self.subTest(case=case["id"]):
                with self.assertRaises(ValueError):
                    slop.validate_custom_rule(case)

    def test_add_load_merge_and_remove_custom_rules(self) -> None:
        code = self.root / "checkout"
        (code / ".stead").mkdir(parents=True)
        saved = slop.add_custom_rule(self.root, {
            "id": "no-eval",
            "extensions": [".py", ".js"],
            "pattern": r"\beval\s*\(",
            "message": "avoid eval()",
            "hard": True,
            "source": "build-1",
        })
        self.assertEqual(saved["id"], "no-eval")
        self.assertTrue((self.root / "context/slop-rules.json").is_file())

        (code / ".stead/slop-rules.json").write_text(json.dumps([
            {
                "id": "no-exec",
                "extensions": [],
                "pattern": r"\bexec\s*\(",
                "message": "avoid exec()",
                "hard": True,
            }
        ]), encoding="utf-8")

        merged = slop.load_custom_rules(self.root, code)
        self.assertEqual([r["id"] for r in merged], ["no-eval", "no-exec"])

        self.assertTrue(slop.hard_flags("app.py", "eval('1')\n", custom_rules=merged))
        self.assertTrue(slop.hard_flags("app.ts", "exec('1')\n", custom_rules=merged))
        # Universal custom rule skips markdown docs
        self.assertEqual(slop.hard_flags("README.md", "exec('1')\n", custom_rules=merged), [])
        # Extension-scoped rule skips unrelated code extension
        self.assertEqual(slop.hard_flags("main.go", "eval('1')\n", custom_rules=merged), [])

        # 200KB cap avoids scanning unbounded tail
        huge_clean = ("x = 1\n" * 40_000) + "eval('late')\n"
        self.assertGreater(len(huge_clean), slop.MAX_SCAN_BYTES)
        self.assertEqual(slop.hard_flags("big.py", huge_clean, custom_rules=merged), [])

        self.assertTrue(slop.remove_custom_rule(self.root, "no-eval"))
        self.assertFalse(slop.remove_custom_rule(self.root, "no-eval"))
        self.assertEqual(slop.load_custom_rules(self.root), [])

    def test_publish_stead_dir_exports_custom_slop_rules(self) -> None:
        (self.root / "context/repos").mkdir(parents=True)
        (self.root / "context/contributions").mkdir(parents=True)
        code = self.root / "repo_code"
        code.mkdir()
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps({
                "id": "repo-app", "type": "repo", "title": "App",
                "created": "2026-12-01", "updated": "2026-12-01",
                "status": "active", "kind": "own", "code_path": str(code),
            }, "# App\n"),
            encoding="utf-8",
        )
        slop.add_custom_rule(self.root, {
            "id": "no-eval", "extensions": [".py"], "pattern": r"\beval\s*\(",
            "message": "avoid eval()", "hard": True,
        })
        res = stead_publish.publish_stead_dir(self.root, "repo-app")
        self.assertIn("slop-rules.json", res["files"])
        exported = json.loads((code / ".stead/slop-rules.json").read_text(encoding="utf-8"))
        self.assertEqual(exported[0]["id"], "no-eval")


class AgentDiffSlopBuildGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.code = self.root / "code"
        for folder in ("context/repos", "context/contributions"):
            (self.root / folder).mkdir(parents=True)
        self.code.mkdir()
        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test")

        lines = [f"val_{i} = {i}" for i in range(1, 61)]
        lines[9] = "def legacy():\n    try:\n        return 1\n    except:\n        return 0"
        self.legacy_content = "\n".join(lines) + "\n"
        (self.code / "legacy.py").write_text(self.legacy_content, encoding="utf-8")
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "legacy file with bare except at line 10")

        repo = {
            "id": "repo-me-app", "type": "repo", "title": "App",
            "created": "2026-12-01", "updated": "2026-12-01",
            "status": "active", "kind": "own", "default_branch": "main",
            "code_path": str(self.code), "reach": "draft-pr",
            "trigger": "on-demand", "require_tests": "false",
        }
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
        body = (
            "Update constants at the top of legacy.py without touching the existing "
            "legacy helper function or introducing any new anti-slop patterns anywhere "
            "in the repository so that the build succeeds cleanly when only safe lines change.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] val_1..val_3 updated\n"
        )
        spec = {
            "id": "contribution-me-app-issue-7", "type": "contribution",
            "title": "Update legacy constants", "created": "2026-12-01",
            "updated": "2026-12-01", "repo": "repo-me-app", "kind": "issue",
            "number": 7, "role": "author", "state": "open", "ci": "none",
            "review": "none", "method": "builtin", "visibility": "public",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/issue-7.md").write_text(
            frontmatter.dumps(spec, body), encoding="utf-8")
        db.init_db(self.root)
        spec_approval.approve(self.root, "contribution-me-app-issue-7")

    def _responder(self, replies: list[dict]):
        queue = list(replies)

        def respond(_prompt: str) -> str:
            if not queue:
                raise AssertionError("model called more times than scripted")
            return json.dumps(queue.pop(0))

        return respond

    def test_edit_ignores_untouched_legacy_slop_and_catches_new_added_slop(self) -> None:
        # Case 1: Edit lines 1-3 cleanly -> legacy bare except at line 10 is ignored
        clean_edit = self.legacy_content.replace("val_1 = 1\nval_2 = 2\nval_3 = 3", "val_1 = 10\nval_2 = 20\nval_3 = 30")
        responder_ok = self._responder([
            {"action": "plan", "summary": "Update top constants."},
            {"action": "write", "path": "legacy.py", "content": clean_edit},
            {"action": "finish", "summary": "Updated constants."},
        ])
        res = agent.build(self.root, "contribution-me-app-issue-7", responder=responder_ok)
        self.assertTrue(res["ok"])

        # Remove build branch so we can run Case 2 cleanly
        _git(self.code, "branch", "-D", res["branch"])

        # Case 2: Add a new bare except at line 50 -> caught by diff-hunk slop gate
        bad_edit = clean_edit.replace(
            "val_50 = 50",
            "def added():\n    try:\n        return 2\n    except:\n        return 0",
        )
        responder_bad = self._responder([
            {"action": "plan", "summary": "Add helper with bare except."},
            {"action": "write", "path": "legacy.py", "content": bad_edit},
            {"action": "finish", "summary": "Done."},
            {"action": "finish", "summary": "Done."},
        ])
        with self.assertRaises(agent.BuildError) as caught:
            agent.build(self.root, "contribution-me-app-issue-7",
                        responder=responder_bad, repair_rounds=1)
        self.assertIn("anti-slop", str(caught.exception))


class SlopImprovementRoundTripTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("repos", "contributions", "documents"):
            (self.root / "context" / folder).mkdir(parents=True)
        db.init_db(self.root)

    def test_propose_slop_rule_and_accept_activates_rule(self) -> None:
        prop = writeback.propose_improvement(
            self.root,
            "slop-rule",
            "Disallow eval",
            "Eval executes arbitrary code",
            json.dumps({
                "id": "no-eval",
                "extensions": [".py"],
                "pattern": r"\beval\s*\(",
                "message": "avoid eval()",
                "hard": True,
            }),
            source="document-build-1",
        )
        name = Path(prop["path"]).name
        accepted = writeback.accept_improvement(self.root, name)
        self.assertEqual(accepted["improvement_type"], "slop-rule")
        self.assertEqual(accepted["path"], "context/slop-rules.json")
        rules = slop.load_custom_rules(self.root)
        self.assertTrue(slop.hard_flags("x.py", "eval('1')\n", custom_rules=rules))

    def test_accept_slop_rule_rejects_redos_without_deleting_proposal(self) -> None:
        prop = writeback.propose_improvement(
            self.root,
            "slop-rule",
            "Unsafe rule",
            "Bad regex",
            "id: unsafe-rule\nextensions: .py\nhard: true\nmessage: bad\npattern: (a+)+",
        )
        name = Path(prop["path"]).name
        with self.assertRaises(writeback.WritebackError):
            writeback.accept_improvement(self.root, name)
        self.assertEqual(len(writeback.list_improvements(self.root)), 1)

    def test_metrics_mark_structured_rule_creates_acceptable_slop_rule_improvement(self) -> None:
        repo = {"id": "repo-me-app", "type": "repo", "title": "App",
                "created": "2026-12-01", "updated": "2026-12-01",
                "status": "active", "kind": "own"}
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
        contrib = {"id": "contribution-me-app-issue-1", "type": "contribution",
                   "title": "F1", "created": "2026-12-01", "updated": "2026-12-01",
                   "repo": "repo-me-app", "kind": "issue", "number": 1,
                   "role": "author", "state": "open", "visibility": "public"}
        (self.root / "context/contributions/issue-1.md").write_text(
            frontmatter.dumps(contrib, "# F1\n"), encoding="utf-8")
        rec = writeback.record_delivery(self.root, "contribution-me-app-issue-1", {
            "branch": "stead/1", "commit": "abc", "files": ["app.py"],
            "deleted": [], "checks": "pytest", "checks_mode": "host",
            "tests_touched": [], "tests_deleted": [], "elapsed_seconds": 1.0,
            "repair_rounds": 0, "summary": "done", "published": False, "merged": False,
        })
        marked = writeback.mark_correct(
            self.root, rec["id"], False,
            rule="id: no-pdb\nextensions: .py\nhard: true\nmessage: remove pdb\npattern: \\bpdb\\.set_trace\\(\\)",
        )
        self.assertIn("rule_note", marked)
        self.assertIn("improvement_path", marked)
        imp_name = Path(marked["improvement_path"]).name
        accepted = writeback.accept_improvement(self.root, imp_name)
        self.assertEqual(accepted["rule"]["id"], "no-pdb")
        rules = slop.load_custom_rules(self.root)
        self.assertTrue(slop.hard_flags("app.py", "pdb.set_trace()\n", custom_rules=rules))


class SlopCliAndCockpitParityTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        db.init_db(self.root)

    def test_cli_slop_add_rules_check_remove(self) -> None:
        # Add via CLI
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.main([
                "--root", str(self.root), "slop", "add",
                "--id", "no-eval", "--pattern", r"\beval\s*\(",
                "--message", "avoid eval()", "--ext", ".py,.js", "--json",
            ])
        self.assertEqual(rc, 0)
        added = json.loads(out.getvalue())
        self.assertEqual(added["rule"]["id"], "no-eval")
        self.assertTrue(added["rule"]["hard"])

        # List rules via CLI and compare with Cockpit GET /api/slop/rules
        out_rules = io.StringIO()
        with redirect_stdout(out_rules):
            rc = cli.main(["--root", str(self.root), "slop", "rules", "--json"])
        self.assertEqual(rc, 0)
        cli_rules = json.loads(out_rules.getvalue())

        st, body, _ct = ui.dispatch(self.root, "GET", "/api/slop/rules", {}, None, token_ok=True)
        self.assertEqual(st, 200)
        ui_rules = json.loads(body)
        self.assertEqual(cli_rules["custom"], ui_rules["custom"])
        self.assertEqual(len(cli_rules["builtin"]), len(ui_rules["builtin"]))

        # Check file via CLI -> returns 1 on hard finding
        sample = self.root / "sample.py"
        sample.write_text("eval('2+2')\n", encoding="utf-8")
        out_chk = io.StringIO()
        with redirect_stdout(out_chk):
            rc_bad = cli.main(["--root", str(self.root), "slop", "check", "--path", str(sample), "--json"])
        self.assertEqual(rc_bad, 1)
        chk_data = json.loads(out_chk.getvalue())
        self.assertFalse(chk_data["ok"])
        self.assertEqual(chk_data["hard_count"], 1)

        # Clean file -> returns 0
        sample.write_text("x = 1 + 1\n", encoding="utf-8")
        out_ok = io.StringIO()
        with redirect_stdout(out_ok):
            rc_ok = cli.main(["--root", str(self.root), "slop", "check", "--path", str(sample), "--json"])
        self.assertEqual(rc_ok, 0)

        # Remove via CLI
        rc_rem = cli.main(["--root", str(self.root), "slop", "remove", "--id", "no-eval", "--json"])
        self.assertEqual(rc_rem, 0)
        self.assertEqual(slop.load_custom_rules(self.root), [])

    def test_cockpit_slop_routes_and_permissions(self) -> None:
        # Editor and viewer are blocked on ADMIN_ONLY_PATHS
        for path in ("/api/slop/rules/add", "/api/slop/rules/remove", "/api/slop/check"):
            self.assertIn(path, ui.ADMIN_ONLY_PATHS)
            self.assertIsNotNone(ui.check_permission("editor", "POST", path))
            self.assertIsNotNone(ui.check_permission("viewer", "POST", path))
            self.assertIsNone(ui.check_permission("admin", "POST", path))

        # Add via Cockpit POST /api/slop/rules/add
        st, body, _ct = ui.dispatch(self.root, "POST", "/api/slop/rules/add", {}, {
            "id": "no-alert", "pattern": r"\balert\s*\(", "message": "avoid alert()",
            "extensions": ".js", "hard": False,
        }, token_ok=True)
        self.assertEqual(st, 200, body)
        self.assertEqual(json.loads(body)["rule"]["id"], "no-alert")

        # Snapshot includes slop_rules
        snap = ui.snapshot(self.root)
        self.assertEqual([r["id"] for r in snap["slop_rules"]], ["no-alert"])

        # ReDoS rejected with 400
        st_bad, body_bad, _ct = ui.dispatch(self.root, "POST", "/api/slop/rules/add", {}, {
            "id": "bad-re", "pattern": r"(a+)+", "message": "bad", "extensions": "*", "hard": True,
        }, token_ok=True)
        self.assertEqual(st_bad, 400)
        self.assertIn("unsafe regex", json.loads(body_bad)["error"])

        # Snippet check via POST /api/slop/check
        st_chk, body_chk, _ct = ui.dispatch(self.root, "POST", "/api/slop/check", {}, {
            "text": "alert('hi');\n", "rel_path": "app.js",
        }, token_ok=True)
        self.assertEqual(st_chk, 200)
        chk = json.loads(body_chk)
        self.assertTrue(chk["ok"])  # advisory only
        self.assertEqual(chk["advisory_count"], 1)
        self.assertEqual(chk["findings"][0]["rule"], "no-alert")

        # Remove via POST /api/slop/rules/remove
        st_rem, _b, _ct = ui.dispatch(self.root, "POST", "/api/slop/rules/remove", {}, {
            "id": "no-alert",
        }, token_ok=True)
        self.assertEqual(st_rem, 200)
        self.assertEqual(ui.snapshot(self.root)["slop_rules"], [])

    def test_check_contribution_diff_hunks_cli_and_cockpit(self) -> None:
        code = self.root / "repo_checkout"
        code.mkdir()
        _git(code, "init", "-b", "main")
        _git(code, "config", "user.email", "t@example.com")
        _git(code, "config", "user.name", "Test")
        (code / "app.py").write_text("def legacy():\n    try:\n        return 1\n    except:\n        return 0\n", encoding="utf-8")
        _git(code, "add", "-A")
        _git(code, "commit", "-m", "base")
        _git(code, "checkout", "-b", "stead/9-check-diff")
        (code / "app.py").write_text(
            "def legacy():\n    try:\n        return 1\n    except:\n        return 0\n\n"
            "def added():\n    eval('1')\n",
            encoding="utf-8",
        )
        _git(code, "add", "-A")
        _git(code, "commit", "-m", "add eval")

        (self.root / "context/repos/app.md").write_text(frontmatter.dumps({
            "id": "repo-app", "type": "repo", "title": "App",
            "created": "2026-12-01", "updated": "2026-12-01",
            "status": "active", "kind": "own", "default_branch": "main",
            "code_path": str(code),
        }, "# App\n"), encoding="utf-8")
        (self.root / "context/contributions/app-issue-9.md").write_text(frontmatter.dumps({
            "id": "contribution-app-issue-9", "type": "contribution",
            "title": "Check diff", "created": "2026-12-01", "updated": "2026-12-01",
            "repo": "repo-app", "kind": "issue", "number": 9, "state": "open",
        }, "# Check diff\n"), encoding="utf-8")
        slop.add_custom_rule(self.root, {
            "id": "no-eval", "extensions": [".py"], "pattern": r"\beval\s*\(",
            "message": "avoid eval()", "hard": True,
        })

        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.main([
                "--root", str(self.root), "slop", "check",
                "--contribution", "contribution-app-issue-9", "--json",
            ])
        self.assertEqual(rc, 1)
        cli_res = json.loads(out.getvalue())
        self.assertEqual([f["rule"] for f in cli_res["findings"]], ["no-eval"])

        st, body, _ct = ui.dispatch(self.root, "POST", "/api/slop/check", {}, {
            "contribution": "contribution-app-issue-9",
        }, token_ok=True)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), cli_res)


if __name__ == "__main__":
    unittest.main()
