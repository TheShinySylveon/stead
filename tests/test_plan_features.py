"""The remaining plan items that fit the locked decisions."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from ctx import cli, config, db, factory, frontmatter, ui
from ctx.schedule import install, show
from ctx.inbox_import import import_file
from ctx.scaffold import ScaffoldError, delete_factory, factory_meta, scaffold


class MaintenanceTest(unittest.TestCase):
    def test_assembly_flags_problems_and_does_not_edit_them(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        prompt = root / "factories/context-maintenance/prompts"
        prompt.mkdir(parents=True)
        (root / "factories/context-maintenance/FACTORY.md").write_text("# F\n", encoding="utf-8")
        (prompt / "v1.md").write_text("Draft a triage note.\n", encoding="utf-8")
        (root / "inbox").mkdir()
        (root / "inbox/README.md").write_text("# Inbox\n", encoding="utf-8")
        note = root / "inbox/waiting.md"
        note.write_text("# Waiting\n", encoding="utf-8")
        old = (date.today() - timedelta(days=40)).isoformat()
        task = {"id": "task-old", "type": "task", "title": "Old",
                "created": old, "updated": old, "status": "to-do",
                "project": "project-missing"}
        folder = root / "context/tasks"
        folder.mkdir(parents=True)
        path = folder / "old.md"
        path.write_text(frontmatter.dumps(task, "# Old\n"), encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        db.init_db(root)
        info = factory.assemble_maintenance(root)
        self.assertEqual(info["counts"], {"inbox": 1, "broken": 1, "stale": 1, "duplicates": 0})
        bundle = (root / info["run_dir"] / "bundle.md").read_text(encoding="utf-8")
        self.assertIn("project-missing", bundle)
        self.assertIn("waiting.md", bundle)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertTrue(note.is_file())
        self.assertIn("did not edit", bundle)
        self.assertIn("## Duplicates", bundle)


    def test_two_titles_are_flagged_as_duplicates(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        prompt = root / "factories/context-maintenance/prompts"
        prompt.mkdir(parents=True)
        (root / "factories/context-maintenance/FACTORY.md").write_text("# F\n", encoding="utf-8")
        (prompt / "v1.md").write_text("Draft.\n", encoding="utf-8")
        folder = root / "context/tasks"
        folder.mkdir(parents=True)
        for name, task_id in (("one", "task-dup"), ("two", "task-dup-2")):
            meta = {"id": task_id, "type": "task", "title": "Same title",
                    "created": "2026-11-21", "updated": "2026-11-21", "status": "to-do"}
            (folder / f"{name}.md").write_text(
                frontmatter.dumps(meta, "# Same title\n"), encoding="utf-8")
        db.init_db(root)
        info = factory.assemble_maintenance(root)
        self.assertEqual(info["counts"]["duplicates"], 1)
        bundle = (root / info["run_dir"] / "bundle.md").read_text(encoding="utf-8")
        self.assertIn("task-dup", bundle)
        self.assertIn("task-dup-2", bundle)


class ScaffoldAndImportTest(unittest.TestCase):
    def test_scaffold_refuses_to_overwrite(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        folder = scaffold(root, "tidy-notes", "Tidy the notes")
        self.assertTrue((folder / "prompts/v1.md").is_file())
        with self.assertRaises(ScaffoldError):
            scaffold(root, "tidy-notes", "Again")

    def test_scaffold_persists_input_kind_and_title(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        scaffold(root, "spec-factory", "Draft from a spec", input_kind="contribution")
        meta = factory_meta(root, "spec-factory")
        self.assertEqual(meta.get("input"), "contribution")
        self.assertEqual(meta.get("title"), "Draft from a spec")
        with self.assertRaises(ScaffoldError):
            scaffold(root, "bad-input", "Bad", input_kind="bogus")

    def test_delete_factory_refuses_shipped_and_run_logs(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "factories/feature-builder").mkdir(parents=True)
        with self.assertRaises(ScaffoldError):
            delete_factory(root, "feature-builder")
        folder = scaffold(root, "tidy-notes", "Tidy")
        (folder / "runs" / "20260101T000000Z-x").mkdir(parents=True)
        with self.assertRaises(ScaffoldError):
            delete_factory(root, "tidy-notes")
        delete_factory(root, "tidy-notes", force=True)
        self.assertFalse(folder.exists())
        delete_factory(root, "feature-builder", force=True)
        self.assertFalse((root / "factories/feature-builder").exists())

    def test_delete_factory_removes_a_clean_custom_factory(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        folder = scaffold(root, "tidy-notes", "Tidy")
        delete_factory(root, "tidy-notes")
        self.assertFalse(folder.exists())
        with self.assertRaises(ScaffoldError):
            delete_factory(root, "tidy-notes")

    def test_cli_force_delete_shipped_factory_is_not_reseeded(self) -> None:
        import contextlib
        import io
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cli.main(["--root", str(root), "init"])
        self.assertTrue((root / "factories/feature-builder").is_dir())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["--root", str(root), "factory", "delete",
                           "--name", "feature-builder", "--force"])
        self.assertEqual(rc, 0)
        self.assertFalse((root / "factories/feature-builder").exists())
        self.assertNotIn("init", buf.getvalue())

    def test_import_writes_inbox_and_not_a_contribution(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        eml = Path(tmp.name) / "note.eml"
        eml.write_text(
            "Subject: Ship notes\nFrom: Ada <ada@example.com>\n\nThe notes are ready.\n",
            encoding="utf-8",
        )
        written = import_file(root, str(eml))
        text = (root / "inbox" / written[0]["name"]).read_text(encoding="utf-8")
        self.assertIn("Ship notes", text)
        self.assertIn("The notes are ready.", text)
        self.assertFalse((root / "context/contributions").exists())


class ScheduleAndSyncTest(unittest.TestCase):
    def test_weekly_command_does_not_push_or_merge(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        text = show(root)
        self.assertIn("sync github --limit 30 --digest", text)
        self.assertIn("context-maintenance", text)
        self.assertNotIn("factory publish", text)
        self.assertNotIn("factory merge", text)
        calls = []
        install(root, runner=lambda argv: calls.append(argv) or "", platform="win32")
        self.assertEqual(calls[0][0], "schtasks")
        trigger = calls[0][calls[0].index("/TR") + 1]
        self.assertLessEqual(len(trigger), 261)
        launcher = root / "private" / "run-weekly.cmd"
        self.assertTrue(launcher.is_file())
        self.assertIn("context-maintenance", launcher.read_text(encoding="utf-8"))
        self.assertNotIn("push", calls[0])
        self.assertNotIn("merge", calls[0])

    def test_install_refuses_an_unsupported_host(self) -> None:
        from ctx.schedule import ScheduleError
        with self.assertRaises(ScheduleError):
            install(Path("C:/notes"), runner=lambda argv: "", platform="freebsd")

        # macOS (launchd) and Linux (systemd/cron) are supported cross-platform schedulers.
        for plat in ("darwin", "linux"):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            root = Path(tmp.name)
            fake_home = root / "home"
            fake_home.mkdir()
            calls: list[list[str]] = []
            name = install(
                root,
                runner=lambda argv, _calls=calls: _calls.append(list(argv)) or "",
                platform=plat,
                home=fake_home,
            )
            self.assertTrue(name)
            self.assertTrue((root / "private" / "run-weekly.sh").is_file())

    def test_project_status_can_join_the_weekly_job(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        text = show(root, "project-demo")
        self.assertIn("weekly-project-status --project project-demo", text)
        from ctx.schedule import ScheduleError
        with self.assertRaises(ScheduleError):
            show(root, "demo && rmdir /s /q C:\\")

    def test_watch_can_join_the_weekly_job(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        text = show(root, watch=True, merge=True)
        self.assertIn("factory watch --build --publish --merge", text)
        from ctx.schedule import ScheduleError
        with self.assertRaises(ScheduleError):
            show(root, merge=True)

    def test_monitor_cadence_is_a_shorter_interval(self) -> None:
        from ctx.schedule import ScheduleError, monitor_show
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        text = monitor_show(root, interval="hourly", watch=True)
        self.assertIn("sync github --limit 30", text)
        self.assertIn("factory watch --build --publish", text)
        self.assertIn("0 * * * *", text)  # hourly cron
        self.assertNotIn("digest", text)  # the weekly digest stays weekly
        self.assertNotIn("run-weekly.cmd", text)  # its own launcher
        self.assertIn("run-monitor.cmd", text)
        # the cron line is POSIX (no `cd /d`)
        cron_line = next(l for l in text.splitlines() if l.startswith("0 * * * *"))
        self.assertNotIn("cd /d", cron_line)
        with self.assertRaises(ScheduleError):
            monitor_show(root, interval="monthly")

    def test_install_monitor_writes_its_own_launcher(self) -> None:
        from ctx.schedule import install_monitor
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        calls = []
        name = install_monitor(root, interval="daily", watch=True,
                               runner=lambda argv: calls.append(argv) or "",
                               platform="win32")
        self.assertEqual(name, "SteadMonitor")
        self.assertTrue((root / "private" / "run-monitor.cmd").is_file())
        self.assertFalse((root / "private" / "run-weekly.cmd").exists())
        self.assertIn("/SC", calls[0])

    def test_separate_store_cds_into_code_and_passes_root(self) -> None:
        from ctx import schedule as schedule_module
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name)
        code = str(Path(schedule_module.__file__).resolve().parents[1])
        text = show(store)
        self.assertIn(f'cd /d "{code}"', text)
        self.assertIn(f'--root "{store}"', text)
        self.assertNotIn(f'cd /d "{store}"', text)

    def test_monitor_command_targets_code_and_store(self) -> None:
        from ctx import schedule as schedule_module
        from ctx.schedule import monitor_command
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name)
        code = str(Path(schedule_module.__file__).resolve().parents[1])
        text = monitor_command(store, watch=True)
        self.assertIn(f'cd /d "{code}"', text)
        self.assertIn(f'--root "{store}"', text)
        self.assertIn("factory watch --build --publish", text)

    def test_posix_monitor_uses_cd_without_d_and_root(self) -> None:
        from ctx import schedule as schedule_module
        from ctx.schedule import _monitor_posix
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name)
        code = str(Path(schedule_module.__file__).resolve().parents[1])
        text = _monitor_posix(store, watch=True)
        self.assertIn(f'cd "{code}"', text)
        self.assertNotIn("cd /d", text)
        self.assertIn(f'--root "{store}"', text)

    def test_monitor_auto_drafts_new_specs_before_watch(self) -> None:
        from ctx.schedule import monitor_command
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        text = monitor_command(Path(tmp.name), watch=True)
        self.assertIn("spec draft --all", text)
        self.assertLess(text.index("spec draft --all"),
                        text.index("factory watch --build --publish"))

    def test_same_folder_store_keeps_working(self) -> None:
        from ctx import schedule as schedule_module
        code = str(Path(schedule_module.__file__).resolve().parents[1])
        text = show(Path(code))
        self.assertIn(f'cd /d "{code}"', text)
        self.assertIn(f'--root "{code}"', text)

    def test_paths_with_spaces_are_quoted(self) -> None:
        from ctx import schedule as schedule_module
        from ctx.schedule import _monitor_posix
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name) / "store with space"
        code = str(Path(schedule_module.__file__).resolve().parents[1])
        self.assertIn(f'--root "{store}"', show(store))
        posix = _monitor_posix(store, watch=True)
        self.assertIn(f'--root "{store}"', posix)
        self.assertIn(f'cd "{code}"', posix)

    def test_interval_implies_watch_in_the_cli(self) -> None:
        import io
        from contextlib import redirect_stdout
        from ctx import cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(root), "schedule", "show",
                           "--interval", "hourly"])
        self.assertEqual(rc, 0)
        self.assertIn("factory watch --build --publish", buf.getvalue())

    def test_watch_can_build_and_publish(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "context/repos").mkdir(parents=True)
        (root / "context/contributions").mkdir()
        code = root / "code"
        code.mkdir()
        repo = {"id": "repo-me-app", "type": "repo", "title": "App",
                "created": "2026-11-21", "updated": "2026-11-21",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "trigger": "watch", "reach": "draft-pr"}
        (root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
        body = ("The greeting script should accept a name option so callers can "
                "address a person without editing source. Keep the default output "
                "stable and cover the new path with a test.\n\n"
                "## Acceptance criteria\n\n- [ ] greeting uses the flag\n")
        spec = {"id": "contribution-me-app-issue-7", "type": "contribution",
                "title": "Name flag", "created": "2026-11-21",
                "updated": "2026-11-21", "repo": "repo-me-app", "kind": "issue",
                "number": 7, "role": "author", "state": "open", "ci": "none",
                "review": "none", "method": "builtin", "visibility": "public",
                "tags": ["feature-spec"]}
        (root / "context/contributions/issue-7.md").write_text(
            frontmatter.dumps(spec, body), encoding="utf-8")
        from ctx import spec as spec_approval
        spec_approval.approve(root, "contribution-me-app-issue-7")
        with unittest.mock.patch("ctx.agent.build", lambda *a, **k: {
                "branch": "stead/7-name-flag", "published": True, "merged": False}):
            report = factory.watch_specs(root, build=True, publish=True)
        self.assertEqual(report["ran"][0]["remote"], "built")
        self.assertTrue(report["ran"][0]["published"])

    def test_digest_flag_assembles_only_after_a_change(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        unchanged = {"offline": False, "fetched": 0, "new": 0, "updated": 0,
                     "repos": 0, "contributions": 0}
        with unittest.mock.patch("ctx.sync.sync_github", return_value=unchanged), \
             unittest.mock.patch("ctx.commands.cmd_digest") as digest:
            self.assertEqual(cli.cmd_sync_github(root, digest=True), 0)
            digest.assert_not_called()
        changed = dict(unchanged, new=1)
        with unittest.mock.patch("ctx.sync.sync_github", return_value=changed), \
             unittest.mock.patch("ctx.commands.cmd_digest", return_value=0) as digest:
            self.assertEqual(cli.cmd_sync_github(root, digest=True), 0)
            digest.assert_called_once()
        # A merge-only reconciliation (no fetched/new/updated) also counts as a
        # change, so the digest still assembles.
        reconciled = dict(unchanged, reconciled_prs=1)
        with unittest.mock.patch("ctx.sync.sync_github", return_value=reconciled), \
             unittest.mock.patch("ctx.commands.cmd_digest", return_value=0) as digest:
            self.assertEqual(cli.cmd_sync_github(root, digest=True), 0)
            digest.assert_called_once()


class HookTest(unittest.TestCase):
    def test_webhook_only_captures_when_the_token_matches(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        httpd = ui.make_server(root, "127.0.0.1", 0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(_stop, httpd, thread)
        port = httpd.server_address[1]
        status, _body = _post(port, {"title": "Ping", "body": "hello"})
        self.assertEqual(status, 404)
        token = config.set_hook_token(root)
        status, body = _post(port, {"title": "Ping", "body": "hello"}, token=token)
        self.assertEqual(status, 200, body)
        notes = list((root / "inbox").glob("*.md"))
        self.assertEqual(len(notes), 1)
        self.assertIn("hello", notes[0].read_text(encoding="utf-8"))
        self.assertFalse((root / "context").exists())
        self.assertFalse(db.db_path(root).exists() and _ran(root))


def _ran(root: Path) -> bool:
    if not db.db_path(root).exists():
        return False
    conn = db.connect(root)
    try:
        return conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] > 0
    finally:
        conn.close()


def _stop(httpd, thread) -> None:
    httpd.shutdown()
    thread.join(timeout=2)
    httpd.server_close()


def _post(port: int, payload: dict, token: str = "") -> tuple[int, str]:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/hook",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Stead-Hook", token)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.status, exc.read().decode("utf-8")
