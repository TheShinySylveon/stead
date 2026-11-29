"""Tests for multi-device context git sync (`stead sync context`, #243)."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import cli, context_sync, db, frontmatter, ui


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}:\n{res.stderr}\n{res.stdout}")
    return res


def _init_store_dirs(root: Path) -> None:
    for folder in ("projects", "tasks", "documents", "meetings",
                   "repos", "contributions", "actors"):
        (root / "context" / folder).mkdir(parents=True, exist_ok=True)
    (root / "inbox").mkdir(parents=True, exist_ok=True)


def _config_git_user(repo: Path) -> None:
    _run_git(repo, "config", "user.name", "Stead Tester")
    _run_git(repo, "config", "user.email", "tester@example.com")


def _write_task(root: Path, task_id: str, title: str, slug: str) -> Path:
    path = root / "context" / "tasks" / f"{slug}.md"
    path.write_text(
        frontmatter.dumps({
            "id": task_id,
            "type": "task",
            "title": title,
            "project": "project-demo",
            "status": "to-do",
            "created": "2026-11-29",
            "updated": "2026-11-29",
        }, f"# {title}\n"),
        encoding="utf-8",
    )
    return path


class ContextSyncTest(unittest.TestCase):
    def _make_remote_and_clones(self) -> tuple[Path, Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        bare = base / "remote.git"
        bare.mkdir()
        _run_git(bare, "init", "--bare", "-b", "main")

        laptop = base / "laptop"
        _run_git(base, "clone", str(bare), str(laptop))
        _config_git_user(laptop)
        _run_git(laptop, "checkout", "-b", "main")

        _init_store_dirs(laptop)
        (laptop / "context" / "projects" / "demo.md").write_text(
            frontmatter.dumps({
                "id": "project-demo",
                "type": "project",
                "title": "Demo",
                "status": "active",
                "created": "2026-11-29",
                "updated": "2026-11-29",
            }, "# Demo\n"),
            encoding="utf-8",
        )
        (laptop / "inbox" / "seed.md").write_text("# Seed\n", encoding="utf-8")
        _run_git(laptop, "add", "context", "inbox")
        _run_git(laptop, "commit", "-m", "initial context")
        _run_git(laptop, "push", "-u", "origin", "main")
        db.init_db(laptop)

        desktop = base / "desktop"
        _run_git(base, "clone", str(bare), str(desktop))
        _config_git_user(desktop)
        _init_store_dirs(desktop)
        db.init_db(desktop)

        return bare, laptop, desktop

    def test_non_git_dir_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_store_dirs(root)
            with self.assertRaises(context_sync.ContextSyncError):
                context_sync.sync_context(root)

    def test_only_stages_context_and_inbox_never_secrets(self) -> None:
        _bare, laptop, _desktop = self._make_remote_and_clones()

        # Create legitimate context + inbox edits alongside sensitive/excluded files.
        _write_task(laptop, "task-one", "Task One", "task-one")
        (laptop / "inbox" / "note.md").write_text("# Quick note\n", encoding="utf-8")
        (laptop / "private").mkdir(exist_ok=True)
        (laptop / "private" / "accounts.json").write_text('{"hash":"secret"}', encoding="utf-8")
        (laptop / "stead.json").write_text('{"access_token":"topsecret"}', encoding="utf-8")
        (laptop / ".env").write_text("STEAD_MODEL_API_KEY=sk-secret\n", encoding="utf-8")
        (laptop / "README.txt").write_text("unrelated file\n", encoding="utf-8")

        res = context_sync.sync_context(laptop, push=False, message="sync local")
        self.assertTrue(res["ok"])
        self.assertTrue(res["committed"])
        self.assertTrue(res["commit"])
        self.assertEqual(
            sorted(res["files"]),
            ["context/tasks/task-one.md", "inbox/note.md"],
        )

        # Verify the commit itself only contains context/ and inbox/ files.
        committed = _run_git(
            laptop, "show", "--pretty=", "--name-only", "HEAD"
        ).stdout.splitlines()
        self.assertEqual(
            sorted(committed),
            ["context/tasks/task-one.md", "inbox/note.md"],
        )
        # Sensitive files remain untouched/untracked and never committed.
        tracked = _run_git(laptop, "ls-files").stdout.splitlines()
        for forbidden in ("private/accounts.json", "stead.json", ".env", "state.db", "README.txt"):
            self.assertNotIn(forbidden, tracked)

    def test_refuses_secret_like_file_inside_context_or_inbox(self) -> None:
        _bare, laptop, _desktop = self._make_remote_and_clones()
        (laptop / "inbox" / ".env").write_text("SECRET=1\n", encoding="utf-8")

        with self.assertRaisesRegex(context_sync.ContextSyncError, "secret-like"):
            context_sync.sync_context(laptop)

        # Ensure it was unstaged cleanly.
        cached = _run_git(laptop, "diff", "--cached", "--name-only").stdout.strip()
        self.assertEqual(cached, "")

    def test_two_clone_pull_push_and_state_db_reindex(self) -> None:
        _bare, laptop, desktop = self._make_remote_and_clones()

        # Laptop adds a task and syncs with push=True.
        _write_task(laptop, "task-laptop", "From Laptop", "from-laptop")
        res1 = context_sync.sync_context(laptop, push=True)
        self.assertTrue(res1["ok"])
        self.assertTrue(res1["committed"])
        self.assertTrue(res1["remote"])
        self.assertTrue(res1["pulled"])
        self.assertTrue(res1["pushed"])

        # Desktop syncs (pull only) and should receive the markdown AND re-indexed state.db.
        res2 = context_sync.sync_context(desktop, push=False)
        self.assertTrue(res2["ok"])
        self.assertFalse(res2["committed"])
        self.assertTrue(res2["remote"])
        self.assertTrue(res2["pulled"])
        self.assertFalse(res2["pushed"])
        self.assertTrue((desktop / "context" / "tasks" / "from-laptop.md").is_file())

        conn = db.connect(desktop)
        try:
            row = conn.execute(
                "SELECT id, title FROM tasks WHERE id = 'task-laptop'"
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["title"], "From Laptop")
        finally:
            conn.close()

    def test_rebase_conflict_aborts_cleanly_and_names_file(self) -> None:
        _bare, laptop, desktop = self._make_remote_and_clones()

        # Both machines edit the same inbox file differently.
        (laptop / "inbox" / "seed.md").write_text("# Seed from laptop\n", encoding="utf-8")
        context_sync.sync_context(laptop, push=True)

        (desktop / "inbox" / "seed.md").write_text("# Seed from desktop\n", encoding="utf-8")
        with self.assertRaises(context_sync.ContextSyncError) as caught:
            context_sync.sync_context(desktop, push=False)
        self.assertIn("inbox/seed.md", str(caught.exception))

        # Rebase must have been aborted cleanly (no lingering rebase state).
        git_dir = desktop / ".git"
        self.assertFalse((git_dir / "rebase-merge").exists())
        self.assertFalse((git_dir / "rebase-apply").exists())

    def test_cli_sync_context_push_json(self) -> None:
        _bare, laptop, desktop = self._make_remote_and_clones()
        _write_task(laptop, "task-cli", "From CLI", "from-cli")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(laptop),
                "sync", "context", "--push", "--message", "cli sync", "--json",
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["committed"])
        self.assertTrue(payload["pushed"])
        self.assertEqual(payload["files"], ["context/tasks/from-cli.md"])

        # Non-JSON summary on desktop pulls the task.
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli.main(["--root", str(desktop), "sync", "context"])
        self.assertEqual(rc2, 0)
        self.assertIn("pulled", buf2.getvalue())
        self.assertTrue((desktop / "context" / "tasks" / "from-cli.md").is_file())

    def test_ui_dispatch_confirm_gate_shared_refusal_and_permissions(self) -> None:
        _bare, laptop, _desktop = self._make_remote_and_clones()
        _write_task(laptop, "task-ui", "From UI", "from-ui")

        # Permission matrix: admin-only endpoint.
        self.assertIn("/api/sync/context", ui.ADMIN_ONLY_PATHS)
        self.assertIsNotNone(ui.check_permission("viewer", "POST", "/api/sync/context"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/sync/context"))
        self.assertIsNone(ui.check_permission("admin", "POST", "/api/sync/context"))

        # Push without confirm is rejected.
        status, body, _ct = ui.dispatch(
            laptop, "POST", "/api/sync/context", {},
            {"push": True}, token_ok=True,
        )
        self.assertEqual(status, 400)
        self.assertIn("Confirm", body.decode("utf-8"))

        # Push on a shared server is refused even with confirm=True.
        with patch("ctx.ui.shared_server", return_value=True):
            status, body, _ct = ui.dispatch(
                laptop, "POST", "/api/sync/context", {},
                {"push": True, "confirm": True}, token_ok=True,
            )
            self.assertEqual(status, 400)
            self.assertIn("shared server", body.decode("utf-8"))

        # Confirmed push on local machine succeeds with custom commit message.
        status, body, _ct = ui.dispatch(
            laptop, "POST", "/api/sync/context", {},
            {"push": True, "confirm": True, "message": "custom ui sync"}, token_ok=True,
        )
        self.assertEqual(status, 200, body)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(data["committed"])
        self.assertTrue(data["pushed"])
        last_msg = _run_git(laptop, "log", "-1", "--pretty=%s").stdout.strip()
        self.assertEqual(last_msg, "custom ui sync")

    def test_cockpit_html_exposes_sync_context_controls(self) -> None:
        html = ui.render_page()
        self.assertIn("data-sync-context", html)
        self.assertIn('id="context-sync-message"', html)
        self.assertIn("/api/sync/context", html)

    def test_refuses_preexisting_rebase_without_aborting_it(self) -> None:
        _bare, laptop, _desktop = self._make_remote_and_clones()
        rebase_dir = laptop / ".git" / "rebase-merge"
        rebase_dir.mkdir(parents=True, exist_ok=True)
        marker = rebase_dir / "head-name"
        marker.write_text("refs/heads/main\n", encoding="utf-8")

        with self.assertRaisesRegex(context_sync.ContextSyncError, "rebase is already in progress"):
            context_sync.sync_context(laptop)
        # Pre-existing manual rebase state must remain untouched.
        self.assertTrue(marker.is_file())

    def test_post_pull_autostash_conflict_on_zero_exit_raises_and_skips_push(self) -> None:
        _bare, laptop, _desktop = self._make_remote_and_clones()
        seen_cmds: list[list[str]] = []

        def fake_runner(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
            seen_cmds.append(cmd)
            if "--diff-filter=U" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout="README.md\0notes/a.md\0", stderr=""
                )
            return context_sync._default_runner(cmd, cwd)

        with self.assertRaisesRegex(
            context_sync.ContextSyncError, r"unresolved conflict after pull.*README\.md"
        ):
            context_sync.sync_context(laptop, push=True, runner=fake_runner)

        self.assertFalse(any("push" in cmd for cmd in seen_cmds))

    def test_nested_root_and_special_filename_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _run_git(repo, "init", "-b", "main")
            _config_git_user(repo)
            (repo / "README.md").write_text("# Root\n", encoding="utf-8")
            _run_git(repo, "add", "README.md")
            _run_git(repo, "commit", "-m", "root init")

            nested = repo / "workspace"
            _init_store_dirs(nested)
            special_name = "note with spaces & café.md"
            (nested / "inbox" / special_name).write_text("# Special\n", encoding="utf-8")
            _write_task(nested, "task-nested", "Nested Task", "nested-task")

            res = context_sync.sync_context(nested, push=False)
            self.assertTrue(res["ok"])
            self.assertTrue(res["committed"])
            self.assertEqual(
                sorted(res["files"]),
                ["context/tasks/nested-task.md", f"inbox/{special_name}"],
            )

    def test_local_only_sync_rebuilds_state_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _run_git(repo, "init", "-b", "main")
            _config_git_user(repo)
            _init_store_dirs(repo)
            db.init_db(repo)

            # Write a new task directly to disk (not yet in state.db) with no remote.
            _write_task(repo, "task-local-only", "Local Only Task", "local-only")
            res = context_sync.sync_context(repo, push=False)
            self.assertTrue(res["ok"])
            self.assertFalse(res["remote"])
            self.assertFalse(res["pulled"])
            self.assertTrue(res["committed"])

            conn = db.connect(repo)
            try:
                row = conn.execute(
                    "SELECT id, title FROM tasks WHERE id = 'task-local-only'"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["title"], "Local Only Task")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
