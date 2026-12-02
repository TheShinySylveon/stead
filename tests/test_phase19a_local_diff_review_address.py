"""Tests for Phase 19A: local review notes, diff filtering, and pre-PR address --local."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import agent, agent_address, cli, config, db, events, factory, frontmatter, local_review, ui, ui_server


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return done.stdout


class Phase19ALocalDiffReviewAddressTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "store"
        self.code = Path(self._tmp.name) / "checkout"
        for folder in (
            "projects", "tasks", "documents", "meetings",
            "repos", "contributions", "actors",
        ):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        self.code.mkdir(parents=True)

        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test User")
        (self.code / "app.py").write_text(
            "def greet():\n    return 'hi'\n",
            encoding="utf-8",
        )
        (self.code / "other.py").write_text(
            "VALUE = 1\n",
            encoding="utf-8",
        )
        _git(self.code, "add", "app.py", "other.py")
        _git(self.code, "commit", "-m", "initial")

        (self.root / "context/actors/alex.md").write_text(
            frontmatter.dumps({
                "id": "actor-alex",
                "type": "actor",
                "title": "Alex",
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "kind": "human",
            }, "# Alex\n"),
            encoding="utf-8",
        )
        config.save_actor(self.root, "actor-alex")

        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps({
                "id": "repo-app",
                "type": "repo",
                "title": "App",
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "status": "active",
                "kind": "own",
                "default_branch": "main",
                "code_path": str(self.code),
                "checks": "python -c \"import app; assert app.greet() == 'hello'\"",
                "reach": "shadow",
            }, "# App\n"),
            encoding="utf-8",
        )
        self.cid = "contribution-app-issue-42"
        self.spec_meta = {
            "id": self.cid,
            "type": "contribution",
            "title": "Improve greeting",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "repo": "repo-app",
            "kind": "issue",
            "number": 42,
            "state": "open",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/app-issue-42.md").write_text(
            frontmatter.dumps(self.spec_meta, "# Improve greeting\n"),
            encoding="utf-8",
        )
        db.init_db(self.root)
        self.branch = factory.branch_for(self.spec_meta)

    def _create_build_branch(self) -> None:
        _git(self.code, "checkout", "-b", self.branch)
        (self.code / "app.py").write_text(
            "def greet():\n    return 'hey'\n",
            encoding="utf-8",
        )
        (self.code / "other.py").write_text(
            "VALUE = 2\n",
            encoding="utf-8",
        )
        _git(self.code, "add", "app.py", "other.py")
        _git(self.code, "commit", "-m", "initial build")
        _git(self.code, "checkout", "main")

    def test_local_review_crud_and_validation(self) -> None:
        n1 = local_review.add_note(
            self.root, self.cid, path="./app.py", line=2, body="Return 'hello' instead",
        )
        n2 = local_review.add_note(
            self.root, self.cid, path="other.py", line=1, body="Keep VALUE documented",
        )
        self.assertEqual(len(n1["id"]), 8)
        self.assertEqual(n1["path"], "app.py")
        self.assertEqual(n1["line"], 2)
        self.assertFalse(n1["resolved"])
        self.assertEqual(n1["resolved_commit"], "")
        self.assertEqual(n1["actor"], "actor-alex")

        store_file = self.root / "private" / "local_reviews" / f"{self.cid}.json"
        self.assertTrue(store_file.is_file())

        all_notes = local_review.list_notes(self.root, self.cid)
        self.assertEqual(len(all_notes), 2)

        resolved_count = local_review.resolve_notes(self.root, self.cid, [n1["id"]], "deadbeef1234")
        self.assertEqual(resolved_count, 1)
        unresolved = local_review.list_notes(self.root, self.cid, unresolved_only=True)
        self.assertEqual([n["id"] for n in unresolved], [n2["id"]])

        removed_one = local_review.clear_notes(self.root, self.cid, note_id=n1["id"])
        self.assertEqual(removed_one, 1)
        self.assertEqual([n["id"] for n in local_review.list_notes(self.root, self.cid)], [n2["id"]])

        removed_rest = local_review.clear_notes(self.root, self.cid)
        self.assertEqual(removed_rest, 1)
        self.assertEqual(local_review.list_notes(self.root, self.cid), [])
        self.assertFalse(store_file.exists())

        # Validation & path traversal refusals
        with self.assertRaises(local_review.LocalReviewError):
            local_review.add_note(self.root, "../outside", path="app.py", line=1, body="bad ref")
        with self.assertRaises(local_review.LocalReviewError):
            local_review.add_note(self.root, self.cid, path="../secret.py", line=1, body="bad path")
        with self.assertRaises(local_review.LocalReviewError):
            local_review.add_note(self.root, self.cid, path="/etc/passwd", line=1, body="abs path")
        with self.assertRaises(local_review.LocalReviewError):
            local_review.add_note(self.root, self.cid, path="app.py", line=0, body="bad line")
        with self.assertRaises(local_review.LocalReviewError):
            local_review.add_note(self.root, self.cid, path="app.py", line=1, body="   ")
        with self.assertRaises(local_review.LocalReviewError):
            local_review.add_note(self.root, self.cid, path="app.py", line=1, body="x" * 4001)

    def test_diff_file_filter_and_local_notes_cli_and_api(self) -> None:
        self._create_build_branch()
        n_app = local_review.add_note(self.root, self.cid, path="app.py", line=2, body="Fix return value")
        local_review.add_note(self.root, self.cid, path="other.py", line=1, body="Check constant")

        # CLI `stead diff --file app.py --notes`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(self.root), "diff",
                "--contribution", self.cid, "--file", "app.py", "--notes",
            ])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("file: app.py", out)
        self.assertIn("app.py", out)
        self.assertNotIn("other.py", out)
        self.assertIn(n_app["id"], out)
        self.assertIn("Fix return value", out)
        self.assertNotIn("Check constant", out)

        # HTTP GET /api/build/diff?contribution=...&file=app.py
        status, body, _ct = ui.dispatch(
            self.root, "GET", "/api/build/diff",
            {"contribution": self.cid, "file": "app.py"}, None, token_ok=True,
        )
        self.assertEqual(status, 200, body)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["file"], "app.py")
        self.assertIn("app.py", data["diff"])
        self.assertNotIn("other.py", data["diff"])
        self.assertEqual([n["id"] for n in data["local_notes"]], [n_app["id"]])

        # Unfiltered GET /api/build/diff returns all local_notes
        status_all, body_all, _ct = ui.dispatch(
            self.root, "GET", "/api/build/diff",
            {"contribution": self.cid}, None, token_ok=True,
        )
        self.assertEqual(status_all, 200)
        data_all = json.loads(body_all.decode("utf-8"))
        self.assertEqual(len(data_all["local_notes"]), 2)

    def test_address_local_end_to_end_without_gh_or_pr(self) -> None:
        # Missing build branch fails precondition
        with self.assertRaisesRegex(agent.BuildError, "does not exist locally"):
            agent_address.address(self.root, self.cid, local=True)

        self._create_build_branch()

        # No unresolved local notes fails precondition
        with self.assertRaisesRegex(agent.BuildError, "no unresolved local review notes"):
            agent_address.address(self.root, self.cid, local=True)

        note = local_review.add_note(
            self.root, self.cid, path="app.py", line=2,
            body="Return 'hello' from greet() so checks pass.",
        )

        calls: list[str] = []

        def responder(prompt: str) -> str:
            calls.append(prompt)
            n = len(calls)
            if n == 1:
                return json.dumps({"action": "read", "path": "app.py"})
            if n == 2:
                return json.dumps({
                    "action": "edit",
                    "path": "app.py",
                    "old": "    return 'hey'",
                    "new": "    return 'hello'",
                })
            if n == 3:
                return json.dumps({"action": "check"})
            if n == 4:
                return json.dumps({"action": "finish", "summary": "Return hello as requested."})
            raise AssertionError(f"unexpected extra call {n}")

        # Ensure `gh` is NEVER invoked during local address
        real_run = subprocess.run

        def guarded_run(cmd, *args, **kwargs):
            if cmd and str(cmd[0]).lower() == "gh":
                raise AssertionError(f"gh should never be called in local mode: {cmd}")
            return real_run(cmd, *args, **kwargs)

        with patch("subprocess.run", side_effect=guarded_run):
            res = agent_address.address(
                self.root, self.cid, responder=responder, push=True, local=True,
            )

        self.assertTrue(res["ok"])
        self.assertTrue(res["local"])
        self.assertFalse(res["pushed"])
        self.assertEqual(res["pr_url"], "")
        self.assertEqual(res["branch"], self.branch)
        self.assertEqual(res["files"], ["app.py"])
        self.assertEqual(res["resolved"], 1)
        self.assertEqual(res["resolved_threads"], 1)

        head_sha = _git(self.code, "rev-parse", self.branch).strip()
        self.assertEqual(res["commit"], head_sha)
        self.assertEqual(
            _git(self.code, "show", f"{self.branch}:app.py").strip(),
            "def greet():\n    return 'hello'",
        )

        notes_after = local_review.list_notes(self.root, self.cid)
        self.assertEqual(len(notes_after), 1)
        self.assertTrue(notes_after[0]["resolved"])
        self.assertEqual(notes_after[0]["resolved_commit"], head_sha)
        self.assertEqual(notes_after[0]["id"], note["id"])

        ev_list = events.read_events(self.root)
        self.assertTrue(any(e["kind"] == "local_address_completed" and e["target"] == self.cid for e in ev_list))

    def test_cli_and_ui_parity_for_review_note_and_address_local(self) -> None:
        self._create_build_branch()

        # CLI `stead review-note add/list/clear`
        add_buf = io.StringIO()
        with redirect_stdout(add_buf):
            rc = cli.main([
                "--root", str(self.root), "review-note", "add",
                "--contribution", self.cid, "--path", "app.py", "--line", "2",
                "--body", "CLI note", "--json",
            ])
        self.assertEqual(rc, 0)
        cli_note = json.loads(add_buf.getvalue())

        list_buf = io.StringIO()
        with redirect_stdout(list_buf):
            rc = cli.main([
                "--root", str(self.root), "review-note", "list",
                "--contribution", self.cid, "--unresolved", "--json",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual([n["id"] for n in json.loads(list_buf.getvalue())], [cli_note["id"]])

        clr_buf = io.StringIO()
        with redirect_stdout(clr_buf):
            rc = cli.main([
                "--root", str(self.root), "review-note", "clear",
                "--contribution", self.cid, "--id", cli_note["id"], "--json",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(clr_buf.getvalue())["removed"], 1)

        # Cockpit POST /api/review-note/add and /api/review-note/clear
        st, raw, _ct = ui.dispatch(
            self.root, "POST", "/api/review-note/add", {},
            {"contribution": self.cid, "path": "app.py", "line": 2, "body": "UI note"},
            token_ok=True,
        )
        self.assertEqual(st, 200, raw)
        ui_note = json.loads(raw.decode("utf-8"))["note"]
        self.assertEqual(ui_note["body"], "UI note")

        # Refused for viewer role
        st_v, raw_v, _ct = ui.dispatch(
            self.root, "POST", "/api/review-note/add", {},
            {"contribution": self.cid, "path": "app.py", "line": 2, "body": "Viewer note"},
            token_ok=True, session_role="viewer",
        )
        self.assertEqual(st_v, 403, raw_v)

        # Refused on shared_server
        with patch("ctx.ui.shared_server", return_value=True):
            st_s, raw_s, _ct = ui.dispatch(
                self.root, "POST", "/api/review-note/add", {},
                {"contribution": self.cid, "path": "app.py", "line": 2, "body": "Shared note"},
                token_ok=True,
            )
            self.assertEqual(st_s, 400, raw_s)
            self.assertIn("shared server", json.loads(raw_s.decode("utf-8"))["error"].lower())

        # RBAC check in ui_server
        self.assertIn("/api/address", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/review-note/add", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/review-note/clear", ui_server.ADMIN_ONLY_PATHS)

        # CLI `stead address --local --json`
        fake_res = {
            "ok": True, "branch": self.branch, "commit": "abc123456789",
            "pushed": False, "files": ["app.py"], "pr_url": "",
            "resolved": 1, "resolved_threads": 1, "local": True,
            "addressed_comments": [{"path": "app.py", "line": 2, "summary": "UI note"}],
        }
        addr_buf = io.StringIO()
        with patch("ctx.agent.address_review", return_value=fake_res) as mock_addr, redirect_stdout(addr_buf):
            rc = cli.main([
                "--root", str(self.root), "address",
                "--contribution", self.cid, "--local", "--json",
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(mock_addr.call_args.kwargs["local"])
        self.assertFalse(mock_addr.call_args.kwargs["push"])
        self.assertTrue(json.loads(addr_buf.getvalue())["local"])

        # POST /api/address with local: true (no confirm required since it never pushes)
        with patch("ctx.ui.address_review_task", return_value={"ok": True, "task": "tsk-1"}) as mock_task:
            st_a, raw_a, _ct = ui.dispatch(
                self.root, "POST", "/api/address", {},
                {"contribution": self.cid, "local": True, "no_push": True},
                token_ok=True,
            )
        self.assertEqual(st_a, 200, raw_a)
        self.assertTrue(mock_task.call_args.kwargs["local"])
        self.assertFalse(mock_task.call_args.args[2])

        # Clear note via /api/review-note/clear
        st_c, raw_c, _ct = ui.dispatch(
            self.root, "POST", "/api/review-note/clear", {},
            {"contribution": self.cid, "id": ui_note["id"]},
            token_ok=True,
        )
        self.assertEqual(st_c, 200, raw_c)
        self.assertEqual(json.loads(raw_c.decode("utf-8"))["removed"], 1)


if __name__ == "__main__":
    unittest.main()
