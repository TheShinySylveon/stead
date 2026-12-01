"""Phase 14C: CLI <-> GUI parity tests (new CLI commands, API flags, Cockpit hooks)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock as mock

from ctx import cli, commands, db, doctor, objects, ui, wiki


def _seed_store(root: Path) -> None:
    for sub in ("projects", "tasks", "documents", "meetings", "repos", "contributions", "actors"):
        (root / "context" / sub).mkdir(parents=True, exist_ok=True)
    (root / "inbox").mkdir(parents=True, exist_ok=True)
    db.init_db(root)


def _run_cli(root: Path, argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(["--root", str(root), *argv])
    return rc, buf.getvalue()


class Phase14CCliParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        _seed_store(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_project_add_set_list_show_rename(self) -> None:
        rc, out = _run_cli(self.root, ["project", "add", "--title", "Alpha Core", "--body", "Initial scope."])
        self.assertEqual(rc, 0)
        self.assertIn("project-alpha-core", out)

        rc, out = _run_cli(self.root, ["project", "set", "project-alpha-core", "--status", "paused"])
        self.assertEqual(rc, 0)
        self.assertIn("paused", out)

        rc, out = _run_cli(self.root, ["project", "list", "--status", "paused", "--json"])
        self.assertEqual(rc, 0)
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "project-alpha-core")
        self.assertEqual(rows[0]["status"], "paused")

        rc, out = _run_cli(self.root, ["rename", "project", "project-alpha-core", "--title", "Alpha Platform"])
        self.assertEqual(rc, 0)
        self.assertIn("Alpha Platform", out)

        rc, out = _run_cli(self.root, ["show", "project", "project-alpha-core", "--json"])
        self.assertEqual(rc, 0)
        detail = json.loads(out)
        self.assertEqual(detail["title"], "Alpha Platform")
        self.assertIn("Initial scope.", detail["body"])

    def test_document_and_meeting_add_list_show(self) -> None:
        _run_cli(self.root, ["project", "add", "--title", "Stead"])
        commands.cmd_repo_add(self.root, "stead", "https://github.com/org/stead", "own", "active")

        rc, out = _run_cli(self.root, [
            "document", "add", "--title", "Auth ADR", "--project", "project-stead",
            "--repo", "repo-org-stead", "--visibility", "public", "--tags", "decision,security",
            "--body", "Use signed cookies.",
        ])
        self.assertEqual(rc, 0)
        self.assertIn("document-auth-adr", out)

        rc, out = _run_cli(self.root, ["document", "list", "--repo", "repo-org-stead", "--json"])
        self.assertEqual(rc, 0)
        docs = json.loads(out)
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["id"], "document-auth-adr")
        self.assertEqual(docs[0]["visibility"], "public")

        rc, out = _run_cli(self.root, [
            "meeting", "add", "--title", "Weekly Sync", "--project", "project-stead",
            "--date", "2026-12-01", "--body", "Discussed roadmap.",
        ])
        self.assertEqual(rc, 0)
        self.assertIn("meeting-weekly-sync", out)

        rc, out = _run_cli(self.root, ["meeting", "list", "--project", "project-stead", "--json"])
        self.assertEqual(rc, 0)
        mtgs = json.loads(out)
        self.assertEqual(len(mtgs), 1)
        self.assertEqual(mtgs[0]["date"], "2026-12-01")

        rc, out = _run_cli(self.root, ["show", "meeting", "meeting-weekly-sync"])
        self.assertEqual(rc, 0)
        self.assertIn("Weekly Sync", out)
        self.assertIn("Discussed roadmap.", out)

    def test_run_show_cli_and_json(self) -> None:
        logged = commands.log_run(
            self.root, "weekly-contribution-digest", "digest-1", "v1",
            output="Draft summary body.", verdict="pending", mode="shadow",
        )
        run_id = str(logged["id"])

        rc, out = _run_cli(self.root, ["run", "show", run_id, "--json"])
        self.assertEqual(rc, 0)
        info = json.loads(out)
        self.assertEqual(info["id"], logged["id"])
        self.assertEqual(info["draft"], "Draft summary body.")

        rc, out = _run_cli(self.root, ["run", "show", run_id])
        self.assertEqual(rc, 0)
        self.assertIn("Draft summary body.", out)

    def test_wiki_cli_show_pin_move_request_and_source_links(self) -> None:
        from ctx.onboard import onboard
        ob = onboard(self.root, "Demo", url="https://github.com/org/demo", run_specify_init=False)
        repo_id = ob["repo"]
        proj_id = ob["project"]
        _run_cli(self.root, [
            "document", "add", "--title", "ADR One", "--project", proj_id, "--repo", repo_id,
            "--tags", "decision", "--body", "Decision text.",
        ])

        rc, out = _run_cli(self.root, ["wiki", "show", "--repo", repo_id, "--json"])
        self.assertEqual(rc, 0)
        home_data = json.loads(out)
        self.assertEqual(home_data["repo"]["id"], repo_id)

        page_data = wiki.page(self.root, repo_id, "decisions/document-adr-one")["page"]
        self.assertEqual(page_data["source_type"], "document")
        self.assertEqual(page_data["source_id"], "document-adr-one")

        overview = wiki.page(self.root, repo_id, "overview")["page"]
        self.assertEqual(overview["source_type"], "repo")
        self.assertEqual(overview["source_id"], repo_id)

        rc, out = _run_cli(self.root, ["wiki", "pin", "--repo", repo_id, "--page", "decisions"])
        self.assertEqual(rc, 0)
        self.assertIn("pinned decisions", out)

        rc, out = _run_cli(self.root, ["wiki", "pin", "--repo", repo_id, "--page", "decisions", "--unpin"])
        self.assertEqual(rc, 0)
        self.assertIn("unpinned decisions", out)

        rc, out = _run_cli(self.root, ["wiki", "move", "--repo", repo_id, "--page", "decisions", "--direction", "up"])
        self.assertEqual(rc, 0)
        self.assertIn("moved decisions up", out)

        rc, out = _run_cli(self.root, [
            "wiki", "request", "--repo", repo_id, "--page", "overview",
            "--title", "Clarify setup", "--text", "Add setup notes.",
        ])
        self.assertEqual(rc, 0)
        self.assertIn("filed wiki request", out)


class Phase14CApiAndCockpitParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        _seed_store(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tasks_export_filters_by_project_and_status(self) -> None:
        _run_cli(self.root, ["project", "add", "--title", "Proj A"])
        _run_cli(self.root, ["project", "add", "--title", "Proj B"])
        ui.add_task(self.root, "Task A1", "project-proj-a", "to-do")
        ui.add_task(self.root, "Task A2", "project-proj-a", "done")
        ui.add_task(self.root, "Task B1", "project-proj-b", "to-do")

        status, body, _ct = ui.dispatch(
            self.root, "GET", "/api/tasks/export", {"project": "project-proj-a", "status": "done"},
            None, token_ok=True,
        )
        self.assertEqual(status, 200)
        rows = json.loads(body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Task A2")

    def test_api_repair_respects_no_push_without_confirm(self) -> None:
        with mock.patch("ctx.repair.repair_ci", return_value={"ok": True, "pushed": False}) as m_rep:
            status, body, _ct = ui.dispatch(
                self.root, "POST", "/api/repair", {},
                {"contribution": "contribution-1", "no_push": True}, token_ok=True, tasks=None,
            )
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["ok"])
            self.assertEqual(m_rep.call_args.kwargs["push"], False)

    def test_api_onboard_respects_no_specify_flag(self) -> None:
        with mock.patch("ctx.onboard.onboard", return_value={"project": "project-x", "repo": "repo-x"}) as m_ob:
            status, _body, _ct = ui.dispatch(
                self.root, "POST", "/api/onboard", {},
                {"title": "X", "no_specify": True}, token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertFalse(m_ob.call_args.kwargs["run_specify_init"])

    def test_doctor_report_includes_object_type_and_id_for_links(self) -> None:
        _run_cli(self.root, ["project", "add", "--title", "DocProj"])
        # Write a task with empty body to trigger a warning carrying type & id
        tpath = self.root / "context" / "tasks" / "empty-task.md"
        objects.write_object(
            self.root, "task", tpath,
            {
                "id": "task-empty-task", "type": "task", "title": "Empty",
                "project": "project-docproj", "status": "to-do",
                "created": "2026-12-01", "updated": "2026-12-01",
            },
            "",
        )
        report = doctor.run(self.root)
        hits = [w for w in report["warnings"] if w.get("id") == "task-empty-task"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["type"], "task")

    def test_cockpit_renders_all_phase14c_hooks(self) -> None:
        html = ui.render_page()
        for token in (
            "reattachActiveTasks",
            "attachToTask",
            "data-cancel-task",
            "data-diff-refresh",
            "diff-ln",
            "diff-details",
            'name="wait_minutes"',
            'name="repair_rounds"',
            "data-review-independent",
            "data-no-push",
            "sync-digest",
            'name="no_specify"',
            "schedule-watch",
            "schedule-merge",
            "monitor-merge",
            "watch-publish",
            "watch-merge",
            "renderDoctorReport",
            "data-doctor-list",
            'id="wiki-search"',
            "data-wiki-edit-source",
            "fetchTimeline",
            "data-inbox-kind",
            "isViewer",
            "state.lastFocus",
            '"alert"',
            '"assertive"',
        ):
            self.assertIn(token, html, f"missing Phase 14C cockpit hook: {token}")


if __name__ == "__main__":
    unittest.main()
