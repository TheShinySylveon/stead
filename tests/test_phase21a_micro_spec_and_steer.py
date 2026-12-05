"""Tests for Phase 21A: two-speed micro-spec profile & live mid-build steering."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import unittest.mock as mock
from contextlib import redirect_stdout
from pathlib import Path

from ctx import agent, cli, commands, db, factory, frontmatter, objects, spec, steer, ui, writeback


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout


class _WorkspaceFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        self.code = self.root / "code"
        self.code.mkdir()
        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test")
        (self.code / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "init")
        db.init_db(self.root)
        commands.cmd_repo_add(self.root, "App", kind="own", url="https://github.com/me/app")
        from ctx.autonomy import set_repo
        set_repo(self.root, "repo-me-app", reach="draft-pr", code_path=str(self.code),
                 extra={"require_tests": False})

    def _add_micro_spec(
        self,
        *,
        number: int = 10,
        body: str,
        profile: str = "micro",
        approve_it: bool = False,
    ) -> str:
        commands.cmd_contribution_add(
            self.root, f"Micro fix {number}", "repo-me-app", "issue", number,
            method="builtin", profile=profile,
        )
        cid = f"contribution-me-app-issue-{number}"
        found = objects.find(self.root, "contribution", cid)
        assert found is not None
        path, meta, _ = found
        meta["tags"] = ["feature-spec"]
        path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
        if approve_it:
            spec.approve(self.root, cid)
        return cid


class MicroSpecProfileTest(_WorkspaceFixture):
    MICRO_BODY = (
        "Fix greeting function so empty name falls back cleanly to world without raising.\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] calling greet('') returns 'hi world'\n\n"
        "## Plan\n\n"
        "Edit `app.py` to handle empty name.\n"
    )

    def test_micro_readiness_allows_14_word_desc_and_rejects_standard_vague(self) -> None:
        desc, criteria = factory.split_spec(self.MICRO_BODY)
        plan = factory.spec_plan(self.MICRO_BODY)
        words = len(factory._HEADING_LINE.sub("", desc).split())
        self.assertGreaterEqual(words, factory.MICRO_MIN_DESCRIPTION_WORDS)
        self.assertLess(words, factory._MIN_DESCRIPTION_WORDS)

        self.assertIn("vague-spec", factory.spec_flags(desc, criteria, plan=plan, profile="standard"))
        self.assertEqual(factory.spec_flags(desc, criteria, plan=plan, profile="micro"), [])
        self.assertEqual(spec.readiness_problems(self.MICRO_BODY, profile="micro"), [])

    def test_micro_rejects_over_3_criteria_and_over_3_planned_files(self) -> None:
        too_many_criteria = (
            "Fix greeting function so empty name falls back cleanly to world without raising.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] criterion one works\n"
            "- [ ] criterion two works\n"
            "- [ ] criterion three works\n"
            "- [ ] criterion four works\n\n"
            "## Plan\n\nEdit `app.py`.\n"
        )
        cid_c = self._add_micro_spec(number=11, body=too_many_criteria)
        with self.assertRaises(spec.SpecError) as err_c:
            spec.approve(self.root, cid_c)
        self.assertIn("at most 3", str(err_c.exception))

        too_many_files = (
            "Fix greeting function so empty name falls back cleanly to world without raising.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] calling greet('') returns 'hi world'\n\n"
            "## Plan\n\n"
            "Edit `ctx/a.py`, `ctx/b.py`, `ctx/c.py`, and `tests/test_d.py`.\n"
        )
        desc, criteria = factory.split_spec(too_many_files)
        plan = factory.spec_plan(too_many_files)
        self.assertIn("micro-too-many-files", factory.spec_flags(desc, criteria, plan=plan, profile="micro"))
        cid_f = self._add_micro_spec(number=12, body=too_many_files)
        with self.assertRaises(spec.SpecError) as err_f:
            spec.approve(self.root, cid_f)
        self.assertIn("at most 3 files", str(err_f.exception))

    def test_approve_validates_micro_spec_sha_and_invalidates_on_profile_change(self) -> None:
        cid = self._add_micro_spec(number=13, body=self.MICRO_BODY, approve_it=True)
        found = objects.find(self.root, "contribution", cid)
        assert found is not None
        _path, meta, body = found
        self.assertEqual(meta.get("profile"), "micro")
        self.assertTrue(spec.is_approved(meta, body))
        self.assertEqual(meta["spec_sha"], writeback.spec_sha_of(self.root, cid))
        self.assertNotEqual(meta["spec_sha"], spec.body_hash(body, profile="standard"))

        # Switching profile from micro -> standard invalidates approval.
        commands.cmd_contribution_set(self.root, cid, profile="standard")
        _p2, meta2, body2 = objects.find(self.root, "contribution", cid)
        self.assertFalse(spec.is_approved(meta2, body2))

    def test_draft_spec_profile_micro_persists_profile_and_prompts_concise(self) -> None:
        commands.cmd_contribution_add(
            self.root, "Raw bug", "repo-me-app", "issue", 14, method="builtin",
        )
        raw_id = "contribution-me-app-issue-14"
        found = objects.find(self.root, "contribution", raw_id)
        assert found is not None
        found[0].write_text(frontmatter.dumps(found[1], "Fix empty greeting crash.\n"), encoding="utf-8")

        prompts: list[str] = []

        def fake_draft(prompt: str) -> str:
            prompts.append(prompt)
            return json.dumps({
                "action": "finish",
                "spec": (
                    "Fix greeting crash when name is empty so callers receive default output.\n\n"
                    "## Acceptance criteria\n\n"
                    "- [ ] greet('') returns 'hi world'\n\n"
                    "## Plan\n\nEdit `app.py`.\n\n"
                    "## Data source\n\n- `app.py` (app.py:1)\n"
                ),
            })

        res = spec.draft_spec(self.root, raw_id, responder=fake_draft, profile="micro")
        self.assertEqual(res["profile"], "micro")
        self.assertTrue(any("Micro-spec fast track" in p for p in prompts))
        _dp, dmeta, _dbody = objects.find(self.root, "contribution", res["id"])
        self.assertEqual(dmeta.get("profile"), "micro")

    def test_agent_build_enforces_micro_file_and_diff_line_caps(self) -> None:
        cid_ok = self._add_micro_spec(number=15, body=self.MICRO_BODY, approve_it=True)
        replies_ok = [
            {"action": "plan", "summary": "Update app.py"},
            {"action": "write", "path": "app.py", "content": "def greet(name='world'):\n    return f'hi {name}'\n"},
            {"action": "finish", "summary": "Fixed greeting"},
        ]
        res_ok = agent.build(
            self.root, cid_ok,
            responder=lambda _p: json.dumps(replies_ok.pop(0)),
        )
        self.assertTrue(res_ok["ok"])
        self.assertLessEqual(res_ok["diff_lines"], factory.MICRO_MAX_DIFF_LINES)

        # Exceeding 3 files fails at finish gate.
        cid_files = self._add_micro_spec(number=16, body=self.MICRO_BODY, approve_it=True)
        replies_files = [
            {"action": "plan", "summary": "Touch 4 files"},
            {"action": "write", "path": "f1.py", "content": "x = 1\n"},
            {"action": "write", "path": "f2.py", "content": "x = 2\n"},
            {"action": "write", "path": "f3.py", "content": "x = 3\n"},
            {"action": "write", "path": "f4.py", "content": "x = 4\n"},
            {"action": "finish", "summary": "Done"},
        ]
        with self.assertRaises(agent.BuildError) as err_files:
            agent.build(
                self.root, cid_files, repair_rounds=0,
                responder=lambda _p: json.dumps(replies_files.pop(0)),
            )
        self.assertEqual(err_files.exception.reason, "gate")
        self.assertIn("micro spec exceeded scope", str(err_files.exception))

        # Exceeding 80 diff lines fails at finish gate.
        lines_body = (
            "Update greeting helper so empty name falls back cleanly to world without raising.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] calling greet('') returns 'hi world'\n\n"
            "## Plan\n\n"
            "Edit `app.py` to handle empty name.\n"
        )
        cid_lines = self._add_micro_spec(number=17, body=lines_body, approve_it=True)
        big_file = "\n".join(f"line_{i} = {i}" for i in range(90)) + "\n"
        replies_lines = [
            {"action": "plan", "summary": "Big edit"},
            {"action": "write", "path": "app.py", "content": big_file},
            {"action": "finish", "summary": "Done"},
        ]
        with self.assertRaises(agent.BuildError) as err_lines:
            agent.build(
                self.root, cid_lines, repair_rounds=0,
                responder=lambda _p: json.dumps(replies_lines.pop(0)),
            )
        self.assertEqual(err_lines.exception.reason, "gate")
        self.assertIn("80 lines", str(err_lines.exception))


class MidBuildSteerTest(_WorkspaceFixture):
    STANDARD_BODY = (
        "Update the greeting helper so it accepts an optional name argument and returns "
        "a formatted greeting string while keeping the default output stable for callers.\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] greet() returns 'hi world'\n\n"
        "## Plan\n\nEdit `app.py`.\n"
    )

    def test_live_mid_build_steer_consumed_on_step_2_and_recorded(self) -> None:
        cid = self._add_micro_spec(
            number=21, body=self.STANDARD_BODY, profile="standard", approve_it=True,
        )
        prompts: list[str] = []
        note = "Also preserve greet() with zero arguments for legacy callers."
        step_counter = {"n": 0}

        def responder(prompt: str) -> str:
            prompts.append(prompt)
            step_counter["n"] += 1
            n = step_counter["n"]
            if n == 1:
                queued = steer.queue_steer(self.root, cid, note)
                self.assertEqual(queued["pending_count"], 1)
                return json.dumps({"action": "plan", "summary": "Update greet in app.py"})
            if n == 2:
                return json.dumps({
                    "action": "write",
                    "path": "app.py",
                    "content": "def greet(name='world'):\n    return f'hi {name}'\n",
                })
            return json.dumps({"action": "finish", "summary": "Updated greet with steer"})

        result = agent.build(self.root, cid, responder=responder)
        self.assertTrue(result["ok"])
        self.assertEqual(result["steer_count"], 1)
        self.assertIn("amended_spec_sha", result)
        self.assertIn("[OPERATOR STEER", prompts[1])
        self.assertIn(note, prompts[1])

        note_sha = hashlib.sha256(note.encode("utf-8")).hexdigest()
        base_sha = spec.body_hash(self.STANDARD_BODY)
        expected_amended = hashlib.sha256((base_sha + "\0" + note_sha).encode("utf-8")).hexdigest()
        self.assertEqual(result["amended_spec_sha"], expected_amended)

        # Steer queue item is marked consumed.
        self.assertEqual(steer.list_steers(self.root, cid, pending_only=True), [])
        all_steers = steer.list_steers(self.root, cid)
        self.assertEqual(len(all_steers), 1)
        self.assertTrue(all_steers[0]["consumed"])

        # Build record persists steer_count and amended_spec_sha.
        _rp, rec_meta, _rb = objects.find(self.root, "document", result["record"])
        self.assertEqual(str(rec_meta.get("steer_count")), "1")
        self.assertEqual(rec_meta.get("amended_spec_sha"), expected_amended)

    def test_steer_validation_rejects_empty_too_long_and_missing_contrib(self) -> None:
        cid = self._add_micro_spec(number=22, body=self.STANDARD_BODY, profile="standard")
        with self.assertRaises(steer.SteerError):
            steer.queue_steer(self.root, cid, "   ")
        with self.assertRaises(steer.SteerError):
            steer.queue_steer(self.root, cid, "x" * (steer.MAX_STEER_NOTE_CHARS + 1))
        with self.assertRaises(steer.SteerError):
            steer.queue_steer(self.root, "contribution-missing", "hello")


class Phase21aCliCockpitParityTest(_WorkspaceFixture):
    MICRO_BODY = MicroSpecProfileTest.MICRO_BODY

    def test_cli_and_cockpit_parity_for_profile_and_steer(self) -> None:
        # 1. CLI contribution add --profile micro & set --profile standard|micro
        self.assertEqual(
            cli.main([
                "--root", str(self.root), "contribution", "add",
                "--title", "CLI micro", "--repo", "repo-me-app",
                "--kind", "issue", "--number", "30",
                "--method", "builtin", "--profile", "micro",
            ]),
            0,
        )
        cid = "contribution-me-app-issue-30"
        found = objects.find(self.root, "contribution", cid)
        assert found is not None
        self.assertEqual(found[1].get("profile"), "micro")

        # Snapshot exposes choices.spec_profile and contribution profile
        snap = ui.snapshot(self.root)
        self.assertEqual(snap["choices"]["spec_profile"], ["standard", "micro"])
        contrib_row = next(c for c in snap["contributions"] if c["id"] == cid)
        self.assertEqual(contrib_row.get("profile"), "micro")

        # Cockpit POST /api/contribution updates profile, and CLI reads the same value
        st, body, _ = ui.dispatch(
            self.root, "POST", "/api/contribution", {},
            {"id": cid, "profile": "standard"}, token_ok=True,
        )
        self.assertEqual(st, 200, body)
        self.assertEqual(objects.find(self.root, "contribution", cid)[1].get("profile"), "standard")

        self.assertEqual(
            cli.main(["--root", str(self.root), "contribution", "set", cid, "--profile", "micro"]),
            0,
        )
        self.assertEqual(objects.find(self.root, "contribution", cid)[1].get("profile"), "micro")

        # 2. CLI `stead steer` and Cockpit `POST/GET /api/build/steer`
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.main([
                "--root", str(self.root), "steer",
                "--contribution", cid, "--note", "Keep API stable", "--json",
            ])
        self.assertEqual(rc, 0)
        cli_res = json.loads(out.getvalue())
        self.assertTrue(cli_res["ok"])
        self.assertEqual(cli_res["pending_count"], 1)

        st_get, get_body, _ = ui.dispatch(
            self.root, "GET", "/api/build/steer", {"contribution": cid}, None, token_ok=True,
        )
        self.assertEqual(st_get, 200, get_body)
        get_data = json.loads(get_body.decode("utf-8"))
        self.assertEqual(get_data["pending_count"], 1)
        self.assertEqual(get_data["steers"][0]["note"], "Keep API stable")

        st_post, post_body, _ = ui.dispatch(
            self.root, "POST", "/api/build/steer", {},
            {"contribution": cid, "note": "Add boundary check"}, token_ok=True,
        )
        self.assertEqual(st_post, 200, post_body)
        post_data = json.loads(post_body.decode("utf-8"))
        self.assertEqual(post_data["pending_count"], 2)

        # Shared server blocks POST /api/build/steer
        with mock.patch("ctx.ui.shared_server", return_value=True):
            st_shared, shared_body, _ = ui.dispatch(
                self.root, "POST", "/api/build/steer", {},
                {"contribution": cid, "note": "Blocked"}, token_ok=True,
            )
            self.assertEqual(st_shared, 400)
            self.assertIn("shared server", shared_body.decode("utf-8").lower())

        # 3. `stead build --steer` queues steer before build starts
        found = objects.find(self.root, "contribution", cid)
        assert found is not None
        p, m, _b = found
        m["tags"] = ["feature-spec"]
        p.write_text(frontmatter.dumps(m, self.MICRO_BODY), encoding="utf-8")
        spec.approve(self.root, cid)

        seen_prompts: list[str] = []
        script = [
            {"action": "plan", "summary": "Update app.py"},
            {"action": "write", "path": "app.py", "content": "def greet(name='world'):\n    return f'hi {name}'\n"},
            {"action": "finish", "summary": "Done"},
        ]

        def fake_complete(prompt_text, *_a, **_kw):
            seen_prompts.append(prompt_text)
            return json.dumps(script.pop(0))

        with mock.patch("ctx.models.resolve", return_value={
            "provider": "ollama", "name": "test", "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "", "key_env": "STEAD_MODEL_API_KEY", "call_timeout": 30, "profile": "",
        }), mock.patch("ctx.models.complete", side_effect=fake_complete):
            rc_b = cli.main([
                "--root", str(self.root), "build",
                "--contribution", cid, "--steer", "Keep greet() default",
            ])
        self.assertEqual(rc_b, 0)
        self.assertTrue(any("Keep greet() default" in pr for pr in seen_prompts))
        self.assertTrue(any("Keep API stable" in pr for pr in seen_prompts))

    def test_steer_status_receipts_and_capture_kind_cli_gui_parity(self) -> None:
        from ctx import inbox_import

        cid = self._add_micro_spec(number=99, body=self.MICRO_BODY, profile="micro")
        steer.queue_steer(self.root, cid, "Use UTC everywhere")
        s0 = steer.steer_summary(self.root, cid)
        assert s0 is not None
        self.assertEqual(s0["pending_count"], 1)
        self.assertEqual(s0["consumed_count"], 0)
        self.assertFalse(s0["latest"]["consumed"])

        # Snapshot surfaces steer_status on pipeline card
        snap0 = ui.snapshot(self.root)
        pipe0 = next(c for c in snap0["pipeline"] if c["act_id"] == cid)
        self.assertEqual(pipe0["steer_status"]["pending_count"], 1)

        # Consuming with step stamps consumed_step and surfaces in CLI `stead steer --status --json`
        consumed = steer.consume_pending_steers(self.root, cid, step=4)
        self.assertEqual(len(consumed), 1)
        self.assertEqual(consumed[0]["consumed_step"], 4)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "steer", "--contribution", cid, "--status", "--json"])
        self.assertEqual(rc, 0)
        st_json = json.loads(buf.getvalue())
        self.assertEqual(st_json["pending_count"], 0)
        self.assertEqual(st_json["consumed_count"], 1)
        self.assertEqual(st_json["latest"]["consumed_step"], 4)

        # Inbox capture kind parity across ui.capture, `stead capture --kind`, and `stead inbox capture --kind`
        r1 = ui.capture(self.root, "Adopt SQLite WAL", "Faster local reads", kind="decision")
        self.assertEqual(r1["kind"], "decision")
        self.assertTrue(r1["name"].startswith("propose-decision-"))

        rc2 = cli.main(["--root", str(self.root), "capture", "Shared term definition", "--title", "Token Bucket", "--kind", "glossary"])
        self.assertEqual(rc2, 0)
        rc3 = cli.main(["--root", str(self.root), "inbox", "capture", "--title", "No bare except", "--body", "Catch specific types", "--kind", "rule"])
        self.assertEqual(rc3, 0)

        status, rows = inbox_import.list_notes(self.root)
        self.assertEqual(status, "ok")
        by_title = {row["title"]: row["kind"] for row in rows}
        self.assertEqual(by_title["Adopt SQLite WAL"], "decision")
        self.assertEqual(by_title["Token Bucket"], "glossary")
        self.assertEqual(by_title["No bare except"], "rule")


if __name__ == "__main__":
    unittest.main()
