"""Phase 17B tests: 3-tier patch fallback, check-output compression, and flaky CI quarantine."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import (
    agent,
    agent_address,
    cli,
    db,
    events,
    frontmatter,
    metrics,
    output_compress,
    patch,
    repair,
    ui,
)


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return done.stdout


class TestPatchThreeTierFallback(unittest.TestCase):
    def test_apply_edit_exact_keeps_original_note(self) -> None:
        src = "def f():\n    return 1\n"
        out, note = patch.apply_edit(src, "    return 1", "    return 2")
        self.assertEqual(out, "def f():\n    return 2\n")
        self.assertNotIn("matched via", note)

    def test_apply_edit_rstrip_unique_and_preserves_crlf(self) -> None:
        src = "def f():   \r\n    x = 1\t \r\n    return x\r\n"
        out, note = patch.apply_edit(src, "def f():\n    x = 1", "def f():\n    x = 42")
        self.assertEqual(out, "def f():\r\n    x = 42\r\n    return x\r\n")
        self.assertIn("(matched via rstrip)", note)

    def test_apply_edit_rstrip_refuses_ambiguous(self) -> None:
        src = "x = 1  \ny = 2\nx = 1\t\n"
        with self.assertRaises(ValueError) as ctx:
            patch.apply_edit(src, "x = 1", "x = 2")
        self.assertIn("2 places", str(ctx.exception))

    def test_apply_edit_reindent_2space_into_8space_block(self) -> None:
        src = (
            "class Worker:\n"
            "    def run(self, flag):\n"
            "        if flag:\n"
            "            value = compute()\n"
            "            return value + 1\n"
            "        return 0\n"
        )
        old_2sp = "  if flag:\n      value = compute()\n      return value + 1\n"
        new_2sp = "  if flag:\n      value = compute_v2()\n      return value + 2\n"
        out, note = patch.apply_edit(src, old_2sp, new_2sp)
        self.assertIn("(matched via reindent)", note)
        expected = (
            "class Worker:\n"
            "    def run(self, flag):\n"
            "        if flag:\n"
            "            value = compute_v2()\n"
            "            return value + 2\n"
            "        return 0\n"
        )
        self.assertEqual(out, expected)

    def test_apply_edit_reindent_refuses_ambiguous_and_mixed_tabs(self) -> None:
        src_ambig = (
            "def a():\n"
            "    if ok:\n"
            "        return 1\n"
            "def b():\n"
            "        if ok:\n"
            "            return 1\n"
        )
        with self.assertRaises(ValueError) as ctx:
            patch.apply_edit(src_ambig, "if ok:\n    return 1", "if ok:\n    return 2")
        self.assertIn("reindent", str(ctx.exception))

        # Mixed tabs/spaces in old snippet must be refused.
        src_spaces = "    if ok:\n        return 1\n"
        with self.assertRaises(ValueError):
            patch.apply_edit(src_spaces, "\tif ok:\n    \treturn 1", "\tif ok:\n    \treturn 2")

        # Mixed tabs/spaces in candidate file window must not be matched.
        src_mixed = "\tif ok:\n        return 1\n"
        with self.assertRaises(ValueError):
            patch.apply_edit(src_mixed, "if ok:\n    return 1", "if ok:\n    return 2")

        # Tabs in old vs spaces in file must be refused.
        with self.assertRaises(ValueError):
            patch.apply_edit(src_spaces, "\tif ok:\n\t\treturn 1", "\tif ok:\n\t\treturn 2")

    def test_apply_unified_diff_rstrip_and_reindent(self) -> None:
        src_rstrip = "alpha   \nbeta\t\ngamma\n"
        diff_rstrip = "@@ -1,3 +1,3 @@\n alpha\n-beta\n+BETA\n gamma\n"
        out, note = patch.apply_unified_diff(src_rstrip, diff_rstrip)
        self.assertEqual(out, "alpha\nBETA\ngamma\n")
        self.assertIn("(matched via rstrip)", note)

        src_nested = (
            "class Outer:\n"
            "    def method(self, items):\n"
            "        for item in items:\n"
            "            total += item\n"
            "            count += 1\n"
        )
        diff_2sp = (
            "@@ -1,3 +1,4 @@\n"
            "   for item in items:\n"
            "-      total += item\n"
            "+      total += item * 2\n"
            "+      log(item)\n"
            "       count += 1\n"
        )
        out2, note2 = patch.apply_unified_diff(src_nested, diff_2sp)
        self.assertIn("(matched via reindent)", note2)
        self.assertEqual(
            out2,
            "class Outer:\n"
            "    def method(self, items):\n"
            "        for item in items:\n"
            "            total += item * 2\n"
            "            log(item)\n"
            "            count += 1\n",
        )

    def test_apply_unified_diff_refuses_ambiguous_fallback(self) -> None:
        src = "    x = 1\n    y = 2\n\n        x = 1\n        y = 2\n"
        diff = "@@ -1,2 +1,2 @@\n x = 1\n-y = 2\n+y = 3\n"
        with self.assertRaises(ValueError) as ctx:
            patch.apply_unified_diff(src, diff)
        self.assertIn("reindent", str(ctx.exception))


class TestOutputCompress(unittest.TestCase):
    def test_passthrough_under_max_chars(self) -> None:
        raw = "test_a ... ok\ntest_b ... ok\nRan 2 tests in 0.01s\nOK\n"
        self.assertEqual(output_compress.compress_check_output(raw, max_chars=8000), raw)

    def test_compresses_600_unittest_log_preserving_both_failures(self) -> None:
        lines = [f"test_{i:03d} (tests.test_suite.Suite.test_{i:03d}) ... ok" for i in range(600)]
        lines.extend([
            "=" * 70,
            "FAIL: test_111 (tests.test_suite.Suite.test_111)",
            "-" * 70,
            "Traceback (most recent call last):",
            '  File "tests/test_suite.py", line 111, in test_111',
            "    self.assertEqual(alpha(), 1)",
            "AssertionError: 0 != 1",
            "",
            "=" * 70,
            "ERROR: test_444 (tests.test_suite.Suite.test_444)",
            "-" * 70,
            "Traceback (most recent call last):",
            '  File "tests/test_suite.py", line 444, in test_444',
            "    beta()",
            "RuntimeError: unique failure marker 444",
            "",
            "-" * 70,
            "Ran 600 tests in 2.345s",
            "",
            "FAILED (failures=1, errors=1)",
        ])
        raw = "\n".join(lines)
        self.assertGreater(len(raw), 20_000)
        compressed = output_compress.compress_check_output(raw, max_chars=8000)
        self.assertLessEqual(len(compressed), 8000)
        self.assertIn("omitted", compressed)
        self.assertIn("FAIL: test_111", compressed)
        self.assertIn("AssertionError: 0 != 1", compressed)
        self.assertIn("ERROR: test_444", compressed)
        self.assertIn("RuntimeError: unique failure marker 444", compressed)
        self.assertIn("Ran 600 tests in 2.345s", compressed)
        self.assertIn("FAILED (failures=1, errors=1)", compressed)

    def test_compresses_600_pytest_log_and_noise_patterns(self) -> None:
        lines = ["=== test session starts ===", "platform linux -- Python 3.12"]
        lines.extend(f"tests/test_mod.py::test_{i:03d} PASSED [ 50%]" for i in range(300))
        lines.extend([
            "   Compiling serde v1.0.200",
            "ok  github.com/org/pkg  0.412s",
            "\x1b[2K\x1b[1G⠋",
        ])
        lines.extend(f"tests/test_mod.py::test_{i:03d} PASSED [ 80%]" for i in range(300, 600))
        lines.extend([
            "=== FAILURES ===",
            "___ test_broken ___",
            "    def test_broken():",
            ">       assert compute() == 99",
            "E       AssertionError: assert 42 == 99",
            "tests/test_mod.py:88: AssertionError",
            "=== short test summary info ===",
            "FAILED tests/test_mod.py::test_broken - AssertionError: assert 42 == 99",
            "1 failed, 600 passed in 3.21s",
        ])
        lines.extend(f"summary footer line {i}" for i in range(25))
        raw = "\n".join(lines)
        compressed = output_compress.compress_check_output(raw, max_chars=8000)
        self.assertLessEqual(len(compressed), 8000)
        self.assertIn("omitted", compressed)
        self.assertNotIn("Compiling serde", compressed)
        self.assertNotIn("github.com/org/pkg", compressed)
        self.assertIn("AssertionError: assert 42 == 99", compressed)
        self.assertIn("1 failed, 600 passed in 3.21s", compressed)

    def test_hard_char_budget_preserves_head_and_final_traceback(self) -> None:
        noisy_diag = "\n".join(f"debug diagnostic line {i}: " + ("x" * 60) for i in range(300))
        tail = "\nTraceback (most recent call last):\n  File \"a.py\", line 9\nAssertionError: final boom\n"
        raw = noisy_diag + tail
        compressed = output_compress.compress_check_output(raw, max_chars=2400)
        self.assertLessEqual(len(compressed), 2400)
        self.assertTrue(compressed.startswith("debug diagnostic line 0:"))
        self.assertIn("AssertionError: final boom", compressed)
        self.assertIn("omitted", compressed)

    def test_agent_check_transcript_receives_compressed_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            (root / "context/repos").mkdir(parents=True)
            (root / "context/contributions").mkdir(parents=True)
            code.mkdir()
            _git(code, "init", "-b", "main")
            _git(code, "config", "user.email", "test@example.com")
            _git(code, "config", "user.name", "Test")
            (code / "app.py").write_text("X = 1\n", encoding="utf-8")
            _git(code, "add", "app.py")
            _git(code, "commit", "-m", "init")

            repo = {
                "id": "repo-ex-demo", "type": "repo", "title": "demo",
                "created": "2026-12-01", "updated": "2026-12-01",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "reach": "shadow", "trigger": "on-demand",
                "checks": "echo ok", "require_tests": "false",
            }
            (root / "context/repos/demo.md").write_text(
                frontmatter.dumps(repo, "# demo\n"), encoding="utf-8"
            )
            contrib = {
                "id": "contrib-demo-issue-1", "type": "contribution", "title": "Fix bug",
                "created": "2026-12-01", "updated": "2026-12-01",
                "repo": "repo-ex-demo", "kind": "issue", "number": 1,
                "role": "author", "state": "open", "tags": ["feature-spec"],
            }
            body = (
                "Update the constant X inside app.py from 1 to 2 and verify the repository "
                "checks pass cleanly after the edit so the feature specification builds "
                "without failing any approval gate word count checks.\n\n"
                "## Acceptance criteria\n- [ ] X is updated to 2\n\n## Plan\n- Update app.py\n"
            )
            (root / "context/contributions/issue-1.md").write_text(
                frontmatter.dumps(contrib, body), encoding="utf-8"
            )
            db.init_db(root)
            from ctx import spec as spec_mod
            spec_mod.approve(root, "contrib-demo-issue-1")

            huge_log = "\n".join(
                [f"test_{i:03d} (t.T.test_{i:03d}) ... ok" for i in range(600)]
                + ["FAIL: test_target", "AssertionError: still old X", "Ran 601 tests", "FAILED (failures=1)"]
            )
            prompts: list[str] = []
            replies = iter([
                json.dumps({"action": "plan", "summary": "Fix X."}),
                json.dumps({"action": "write", "path": "app.py", "content": "X = 2\n"}),
                json.dumps({"action": "check"}),
                json.dumps({"action": "finish", "summary": "Fixed X."}),
            ])
            check_results = iter([(False, huge_log, "host"), (True, "OK", "host")])

            def fake_run_checks(*_args, **_kwargs):
                return next(check_results)

            def responder(prompt: str) -> str:
                prompts.append(prompt)
                return next(replies)

            with mock.patch.object(agent, "_run_checks", side_effect=fake_run_checks):
                res = agent.build(root, "contrib-demo-issue-1", responder=responder)
            self.assertTrue(res["ok"])
            # Prompt after failing check has compressed log with omission marker & failure intact.
            self.assertIn("omitted", prompts[-1])
            self.assertIn("AssertionError: still old X", prompts[-1])
            self.assertNotIn("test_350 (t.T.test_350) ... ok", prompts[-1])

    def test_agent_address_check_transcript_receives_compressed_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            (root / "context/repos").mkdir(parents=True)
            (root / "context/contributions").mkdir(parents=True)
            (root / "context/documents").mkdir(parents=True)
            code.mkdir()
            _git(code, "init", "-b", "main")
            _git(code, "config", "user.email", "test@example.com")
            _git(code, "config", "user.name", "Test")
            (code / "app.py").write_text("X = 1\n", encoding="utf-8")
            _git(code, "add", "app.py")
            _git(code, "commit", "-m", "init")
            branch = "stead/2-fix-pr"
            _git(code, "checkout", "-b", branch)
            (code / "app.py").write_text("X = 2\n", encoding="utf-8")
            _git(code, "add", "app.py")
            _git(code, "commit", "-m", "pr commit")
            _git(code, "checkout", "main")

            repo = {
                "id": "repo-ex-demo", "type": "repo", "title": "demo",
                "created": "2026-12-01", "updated": "2026-12-01",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "reach": "pr", "trigger": "on-demand",
                "checks": "echo ok", "url": "https://github.com/ex/demo",
            }
            (root / "context/repos/demo.md").write_text(
                frontmatter.dumps(repo, "# demo\n"), encoding="utf-8"
            )
            contrib = {
                "id": "contrib-demo-pr-2", "type": "contribution", "title": "Fix PR",
                "created": "2026-12-01", "updated": "2026-12-01",
                "repo": "repo-ex-demo", "kind": "pr", "number": 2,
                "role": "author", "state": "open", "branch": branch,
                "url": "https://github.com/ex/demo/pull/2",
            }
            (root / "context/contributions/pr-2.md").write_text(
                frontmatter.dumps(contrib, "# Fix PR\n"), encoding="utf-8"
            )
            rec = {
                "id": "document-build-pr-2", "type": "document", "title": "Build record 2",
                "created": "2026-12-01", "updated": "2026-12-01",
                "tags": ["build-record"], "contribution": "contrib-demo-pr-2",
                "repo": "repo-ex-demo", "branch": branch, "outcome": "published",
                "pr_url": "https://github.com/ex/demo/pull/2",
            }
            (root / "context/documents/build-pr-2.md").write_text(
                frontmatter.dumps(rec, "# Build record\n"), encoding="utf-8"
            )
            db.init_db(root)

            huge_log = "\n".join(
                [f"test_{i:03d} (t.T.test_{i:03d}) ... ok" for i in range(600)]
                + ["FAIL: test_addr", "AssertionError: address check fail", "Ran 601 tests", "FAILED (failures=1)"]
            )
            prompts: list[str] = []
            replies = iter([
                json.dumps({"action": "write", "path": "app.py", "content": "X = 3\n"}),
                json.dumps({"action": "check"}),
                json.dumps({"action": "finish", "summary": "Fixed PR."}),
            ])
            check_results = iter([(False, huge_log, "host"), (True, "OK", "host")])

            def responder(prompt: str) -> str:
                prompts.append(prompt)
                return next(replies)

            fake_comments = [{"id": 1, "path": "app.py", "line": 1, "body": "Fix X", "user": "rev"}]
            with mock.patch.object(agent, "_run_checks", side_effect=lambda *_a, **_k: next(check_results)):
                res = agent_address.address_review(
                    root, "contrib-demo-pr-2", push=False,
                    comments=fake_comments, responder=responder,
                )
            self.assertTrue(res["ok"])
            self.assertIn("omitted", prompts[-1])
            self.assertIn("AssertionError: address check fail", prompts[-1])
            self.assertNotIn("test_350 (t.T.test_350) ... ok", prompts[-1])


class TestRepairFlakyQuarantineAndParity(unittest.TestCase):
    def _seed_workspace(self, tmp: str, *, checks: str = "pytest") -> tuple[Path, Path, str]:
        root = Path(tmp) / "ctx"
        code = Path(tmp) / "repo"
        for folder in ("context/repos", "context/contributions", "context/documents"):
            (root / folder).mkdir(parents=True)
        code.mkdir()
        _git(code, "init", "-b", "main")
        _git(code, "config", "user.email", "test@example.com")
        _git(code, "config", "user.name", "Test")
        (code / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        _git(code, "add", "app.py")
        _git(code, "commit", "-m", "init")

        cid = "contribution-me-app-issue-7"
        branch = "stead/7-flaky-demo"
        _git(code, "checkout", "-b", branch)
        (code / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        _git(code, "add", "app.py")
        _git(code, "commit", "-m", "branch work")
        _git(code, "checkout", "main")

        repo = {
            "id": "repo-me-app", "type": "repo", "title": "App",
            "created": "2026-12-01", "updated": "2026-12-01",
            "status": "active", "kind": "own", "default_branch": "main",
            "code_path": str(code), "reach": "pr", "trigger": "on-demand",
            "checks": checks,
        }
        (root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"), encoding="utf-8"
        )
        contrib = {
            "id": cid, "type": "contribution", "title": "Flaky demo",
            "created": "2026-12-01", "updated": "2026-12-01",
            "repo": "repo-me-app", "kind": "issue", "number": 7,
            "role": "author", "state": "open", "ci": "fail", "tags": ["feature-spec"],
        }
        (root / "context/contributions/issue-7.md").write_text(
            frontmatter.dumps(contrib, "# Flaky demo\n"), encoding="utf-8"
        )
        db.init_db(root)
        return root, code, cid

    def test_flaky_quarantine_skips_model_repair_and_records_metric(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _code, cid = self._seed_workspace(tmp)
            probe_calls = {"n": 0}

            def fake_probe(_code, _branch, _cmd, _meta):
                probe_calls["n"] += 1
                return (probe_calls["n"] >= 2, f"attempt {probe_calls['n']}", "host")

            ci_payload = {"failed_checks": ["tests"], "run_ids": ["1"], "log": "AssertionError: flake"}
            with mock.patch.object(repair, "fetch_failed_ci_logs", return_value=ci_payload), \
                 mock.patch.object(agent, "build") as m_build:
                res = repair.repair_ci(root, cid, push=False, flaky_retries=1, check_probe=fake_probe)

            m_build.assert_not_called()
            self.assertEqual(probe_calls["n"], 2)
            self.assertTrue(res["ok"])
            self.assertFalse(res["repaired"])
            self.assertTrue(res["flaky_quarantined"])
            self.assertEqual(res["failed_checks"], ["tests"])

            ev_rows = events.read_events(root)
            self.assertEqual(len(ev_rows), 1)
            self.assertEqual(ev_rows[0]["kind"], "repair_flaky_quarantined")
            self.assertEqual(ev_rows[0]["repo"], "repo-me-app")

            report = metrics.collect(root, repo="repo-me-app")
            self.assertEqual(report["flaky_quarantined"], 1)
            self.assertEqual(metrics.collect(root, repo="repo-other")["flaky_quarantined"], 0)
            self.assertEqual(metrics.collect(root, since="2099-01-01")["flaky_quarantined"], 0)
            self.assertIn("flaky quarantined: 1", metrics.render(report))

    def test_deterministic_failure_runs_repair_build_and_writes_raw_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _code, cid = self._seed_workspace(tmp)
            raw_log = "\n".join(
                [f"test_{i:03d} ... ok" for i in range(30)]
                + ["FAIL: test_real", "AssertionError: deterministic failure"]
            )
            ci_payload = {"failed_checks": ["tests"], "run_ids": ["2"], "log": raw_log}

            with mock.patch.object(repair, "fetch_failed_ci_logs", return_value=ci_payload), \
                 mock.patch.object(agent, "build", return_value={"ok": True, "commit": "abc"}) as m_build:
                res = repair.repair_ci(
                    root, cid, push=False, flaky_retries=1,
                    check_probe=lambda *_a: (False, "still failing", "host"),
                )

            m_build.assert_called_once()
            self.assertTrue(res["repaired"])
            log_file = root / res["log_file"]
            self.assertEqual(log_file.read_text(encoding="utf-8"), raw_log)

    def test_default_worktree_probe_quarantines_flaky_and_cleans_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "flake-marker.txt"
            cmd = (
                "python -c \"import pathlib, sys; "
                f"p = pathlib.Path(r'{marker}'); "
                "first = not p.exists(); p.write_text('1'); "
                "sys.exit(1 if first else 0)\""
            )
            root, code, cid = self._seed_workspace(tmp, checks=cmd)
            ci_payload = {"failed_checks": ["tests"], "run_ids": ["3"], "log": "flake"}
            with mock.patch.object(repair, "fetch_failed_ci_logs", return_value=ci_payload), \
                 mock.patch.object(agent, "build") as m_build:
                res = repair.repair_ci(root, cid, push=False, flaky_retries=1)

            m_build.assert_not_called()
            self.assertTrue(res["flaky_quarantined"])
            wt_list = _git(code, "worktree", "list", "--porcelain")
            self.assertEqual(wt_list.count("worktree "), 1)

    def test_cli_and_api_repair_flaky_retries_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _code, cid = self._seed_workspace(tmp)
            quarantined = {
                "ok": True,
                "repaired": False,
                "flaky_quarantined": True,
                "contribution": cid,
                "branch": "stead/7-flaky-demo",
                "failed_checks": ["tests"],
                "message": "local check failed once then passed on retry; quarantined as flaky without spending model repair tokens",
            }
            with mock.patch("ctx.repair.repair_ci", return_value=quarantined) as m_rep:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli.main(["--root", str(root), "repair", "--contribution", cid, "--no-push", "--flaky-retries", "2"])
                self.assertEqual(rc, 0)
                self.assertEqual(m_rep.call_args.kwargs["flaky_retries"], 2)
                self.assertIn("quarantined", buf.getvalue().lower())

                status, body, _ct = ui.dispatch(
                    root, "POST", "/api/repair", {},
                    {"contribution": cid, "no_push": True, "flaky_retries": 0},
                    token_ok=True,
                )
                self.assertEqual(status, 200)
                task_id = json.loads(body)["task"]
                import time
                snap = None
                for _ in range(100):
                    snap = ui._RUNNER.get(task_id)
                    if snap and snap["status"] != "running":
                        break
                    time.sleep(0.02)
                self.assertIsNotNone(snap)
                self.assertEqual(snap["status"], "done")
                self.assertEqual(m_rep.call_args.kwargs["flaky_retries"], 0)
                self.assertTrue(snap["result"]["flaky_quarantined"])

            html = ui.render_page()
            self.assertIn("data-flaky-retries", html)
            self.assertIn('name="flaky_retries"', html)


if __name__ == "__main__":
    unittest.main()
