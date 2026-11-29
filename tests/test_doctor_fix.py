"""Tests for opt-in safe auto-repair (`stead doctor --fix` and `/api/doctor/fix`, #242)."""

from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from ctx import cli, db, doctor, frontmatter, ui


class DoctorFixTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "context/projects/alpha.md").write_text(
            frontmatter.dumps({
                "id": "project-alpha",
                "type": "project",
                "title": "Alpha",
                "created": "2026-01-10",
                "updated": "2026-01-10",
                "status": "active",
            }, "# Alpha\n\nProject notes.\n"),
            encoding="utf-8",
        )

    def test_dry_run_makes_zero_disk_writes(self) -> None:
        doc_path = self.root / "context/documents/plan.md"
        original = (
            "---\n"
            "id: document-plan\n"
            "created: 2026-02-01\n"
            "updated:\n"
            "---\n\n"
            "# Architecture Plan\n\n"
            "Keep this body intact.\n"
        )
        doc_path.write_text(original, encoding="utf-8")
        self.assertFalse(db.db_path(self.root).exists())

        result = doctor.fix(self.root, dry_run=True)

        self.assertTrue(result["ok"])
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["reindexed"])
        self.assertFalse(db.db_path(self.root).exists())
        self.assertEqual(doc_path.read_text(encoding="utf-8"), original)
        self.assertEqual(len(result["fixed"]), 1)
        self.assertEqual(result["fixed"][0]["path"], "context/documents/plan.md")
        changes = result["fixed"][0]["changes"]
        self.assertTrue(any(c.startswith("updated=") for c in changes))
        self.assertIn("type=document", changes)
        self.assertIn("title='Architecture Plan'", changes)
        # Report still reflects the unfixed state on disk.
        self.assertTrue(result["report"]["errors"])

    def test_fix_repairs_safe_fields_preserves_identity_and_body_and_keeps_runs(self) -> None:
        db.init_db(self.root)
        conn = db.connect(self.root)
        try:
            conn.execute(
                "INSERT INTO runs (factory, task_ref, prompt_version, mode, output, verdict, created) "
                "VALUES ('weekly-contribution-digest', 'digest', 'v1', 'shadow', 'Draft', 'approved', '2026-11-27T00:00:00Z')"
            )
            conn.commit()
        finally:
            conn.close()

        # File 1: missing updated (blank), missing type, missing title -> heading
        doc_heading = self.root / "context/documents/design-notes.md"
        doc_heading.write_text(
            "---\n"
            "id: document-design-notes\n"
            "created: 2026-03-05\n"
            "updated:\n"
            "project: project-alpha\n"
            "---\n\n"
            "# Design Notes\n\n"
            "Exact body line 1.\n"
            "Exact body line 2.\n",
            encoding="utf-8",
        )

        # File 2: missing updated (absent), missing title (no heading -> filename stem)
        task_stem = self.root / "context/tasks/ship-release.md"
        task_stem.write_text(
            "---\n"
            "id: task-ship-release\n"
            "type: task\n"
            "created: 2026-03-06\n"
            "project: project-alpha\n"
            "status: to-do\n"
            "---\n\n"
            "No H1 heading here, just details.\n",
            encoding="utf-8",
        )

        result = doctor.fix(self.root)
        today = date.today().isoformat()

        self.assertTrue(result["ok"])
        self.assertFalse(result["dry_run"])
        self.assertTrue(result["reindexed"])
        self.assertEqual(result["report"]["errors"], [])
        self.assertEqual(len(result["fixed"]), 2)

        meta1, body1 = frontmatter.parse(doc_heading.read_text(encoding="utf-8"))
        self.assertEqual(meta1["id"], "document-design-notes")
        self.assertEqual(meta1["created"], "2026-03-05")
        self.assertEqual(meta1["updated"], today)
        self.assertEqual(meta1["type"], "document")
        self.assertEqual(meta1["title"], "Design Notes")
        self.assertEqual(body1, "# Design Notes\n\nExact body line 1.\nExact body line 2.")

        meta2, body2 = frontmatter.parse(task_stem.read_text(encoding="utf-8"))
        self.assertEqual(meta2["id"], "task-ship-release")
        self.assertEqual(meta2["created"], "2026-03-06")
        self.assertEqual(meta2["updated"], today)
        self.assertEqual(meta2["type"], "task")
        self.assertEqual(meta2["title"], "ship-release")
        self.assertEqual(body2, "No H1 heading here, just details.")

        # Index was rebuilt with the repaired task while preserving runs.
        conn = db.connect(self.root)
        try:
            task_row = conn.execute(
                "SELECT title, updated FROM tasks WHERE id = 'task-ship-release'"
            ).fetchone()
            self.assertIsNotNone(task_row)
            self.assertEqual(task_row["title"], "ship-release")
            self.assertEqual(task_row["updated"], today)
            runs_count = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            self.assertEqual(runs_count, 1)
        finally:
            conn.close()

    def test_broken_relations_and_missing_id_remain_errors(self) -> None:
        bad_task = self.root / "context/tasks/orphan.md"
        bad_task.write_text(
            "---\n"
            "id: task-orphan\n"
            "created: 2026-04-01\n"
            "project: project-does-not-exist\n"
            "status: to-do\n"
            "---\n\n"
            "# Orphan Task\n",
            encoding="utf-8",
        )
        result = doctor.fix(self.root)
        self.assertEqual(len(result["fixed"]), 1)
        messages = [e["message"] for e in result["report"]["errors"]]
        self.assertTrue(any("project points at missing object" in m for m in messages))
        # Relation was not altered.
        meta, _ = frontmatter.parse(bad_task.read_text(encoding="utf-8"))
        self.assertEqual(meta["project"], "project-does-not-exist")
        self.assertEqual(meta["id"], "task-orphan")
        self.assertEqual(meta["created"], "2026-04-01")

    def test_cli_doctor_fix_json_and_exit_codes(self) -> None:
        doc = self.root / "context/documents/note.md"
        doc.write_text(
            "---\n"
            "id: document-note\n"
            "created: 2026-05-01\n"
            "---\n\n"
            "# Quick Note\n",
            encoding="utf-8",
        )

        # Dry-run via CLI returns 1 because errors remain on disk.
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["--root", str(self.root), "doctor", "--fix", "--dry-run", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["reindexed"])
        self.assertEqual(len(payload["fixed"]), 1)

        # Actual fix via CLI repairs everything and returns 0.
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["--root", str(self.root), "doctor", "--fix", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["dry_run"])
        self.assertTrue(payload["reindexed"])
        self.assertEqual(payload["report"]["errors"], [])

    def test_ui_dispatch_doctor_fix_and_permissions_and_html_parity(self) -> None:
        doc = self.root / "context/documents/guide.md"
        doc.write_text(
            "---\n"
            "id: document-guide\n"
            "created: 2026-06-01\n"
            "---\n\n"
            "# User Guide\n",
            encoding="utf-8",
        )

        # Rejects missing CSRF token.
        status, _, _ = ui.dispatch(self.root, "POST", "/api/doctor/fix", {}, {}, token_ok=False)
        self.assertEqual(status, 403)

        # Dry-run via API makes no writes.
        status, body, _ = ui.dispatch(
            self.root, "POST", "/api/doctor/fix", {}, {"dry_run": True}, token_ok=True
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["dry_run"])
        self.assertEqual(len(data["fixed"]), 1)
        self.assertFalse(data["reindexed"])

        # Real fix via API repairs file and rebuilds index.
        status, body, _ = ui.dispatch(
            self.root, "POST", "/api/doctor/fix", {}, {}, token_ok=True
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertFalse(data["dry_run"])
        self.assertTrue(data["reindexed"])
        self.assertEqual(data["report"]["errors"], [])

        # Admin-only permission check.
        self.assertIsNotNone(ui.check_permission("viewer", "POST", "/api/doctor/fix"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/doctor/fix"))
        self.assertIsNone(ui.check_permission("admin", "POST", "/api/doctor/fix"))

        # Cockpit HTML exposes the controls (preview + fix) and API route.
        html = ui.render_page()
        self.assertIn("data-doctor-preview", html)
        self.assertIn("data-doctor-fix", html)
        self.assertIn("/api/doctor/fix", html)

    def test_fix_preserves_frontmatter_comments_line_endings_and_body_bytes(self) -> None:
        doc = self.root / "context/documents/preserved.md"
        body_bytes = b"\r\n\r\n# Preserved Body  \r\n\r\nLine with trailing spaces   \r\n\tindented\r\n"
        original_bytes = (
            b"---\r\n"
            b"# frontmatter comment must stay\r\n"
            b"id: document-preserved\r\n"
            b"\r\n"
            b"created: 2026-07-01\r\n"
            b"updated:\r\n"
            b"---\r\n"
        ) + body_bytes
        doc.write_bytes(original_bytes)

        result = doctor.fix(self.root)
        self.assertEqual(result["report"]["errors"], [])

        after_bytes = doc.read_bytes()
        # Closing delimiter + entire body must be byte-for-byte identical.
        sep = b"---\r\n"
        parts = after_bytes.split(sep, 2)
        self.assertEqual(len(parts), 3)
        fm_block = parts[1]
        self.assertIn(b"# frontmatter comment must stay\r\n", fm_block)
        self.assertIn(b"\r\n\r\n", fm_block)
        self.assertIn(f"updated: {date.today().isoformat()}\r\n".encode("utf-8"), fm_block)
        self.assertIn(b"type: document\r\n", fm_block)
        self.assertIn(b"title: Preserved Body\r\n", fm_block)
        self.assertEqual(parts[2], body_bytes)

    def test_fix_surfaces_index_rebuild_failure_in_report(self) -> None:
        doc = self.root / "context/documents/rebuild-fail.md"
        doc.write_text(
            "---\n"
            "id: document-rebuild-fail\n"
            "created: 2026-07-02\n"
            "---\n\n"
            "# Rebuild Fail\n",
            encoding="utf-8",
        )
        with patch("ctx.db.init_db", side_effect=sqlite3.OperationalError("database is locked")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(["--root", str(self.root), "doctor", "--fix", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["reindexed"])
        errors = payload["report"]["errors"]
        self.assertTrue(
            any(e["path"] == "state.db" and "database is locked" in e["message"] for e in errors),
            errors,
        )

    def test_infer_title_preserves_hash_without_preceding_whitespace(self) -> None:
        doc = self.root / "context/documents/csharp.md"
        doc.write_text(
            "---\n"
            "id: document-csharp\n"
            "type: document\n"
            "created: 2026-07-03\n"
            "updated: 2026-07-03\n"
            "---\n\n"
            "# C#\n\n"
            "Notes on C#.\n",
            encoding="utf-8",
        )
        doc_closed = self.root / "context/documents/csharp-closed.md"
        doc_closed.write_text(
            "---\n"
            "id: document-csharp-closed\n"
            "type: document\n"
            "created: 2026-07-03\n"
            "updated: 2026-07-03\n"
            "---\n\n"
            "# C# ##\n",
            encoding="utf-8",
        )
        result = doctor.fix(self.root)
        self.assertEqual(result["report"]["errors"], [])
        meta1, _ = frontmatter.parse(doc.read_text(encoding="utf-8"))
        meta2, _ = frontmatter.parse(doc_closed.read_text(encoding="utf-8"))
        self.assertEqual(meta1["title"], "C#")
        self.assertEqual(meta2["title"], "C#")


if __name__ == "__main__":
    unittest.main()
