"""Tests for `stead gc` (#236) and scheduled job health (#237)."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, db, gc, schedule, ui, ui_server


class GcTests(unittest.TestCase):
    def test_gc_dry_run_and_apply_preserves_keep_last_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            runs_dir = root / "factories" / "feature-builder" / "runs"
            runs_dir.mkdir(parents=True, exist_ok=True)
            (runs_dir / ".gitkeep").write_text("", encoding="utf-8")

            # Create 4 run dirs: 3 old (60d, 50d, 40d), 1 fresh (1d)
            now = 1_800_000_000.0
            ages = [("run-old-1", 60), ("run-old-2", 50), ("run-old-3", 40), ("run-new-1", 1)]
            for name, age_days in ages:
                d = runs_dir / name
                d.mkdir()
                (d / "bundle.md").write_text("x" * 100, encoding="utf-8")
                ts = now - age_days * 86400.0
                os.utime(d, (ts, ts))

            # Build record in context/documents/ must never be touched
            docs = root / "context" / "documents"
            docs.mkdir(parents=True, exist_ok=True)
            rec = docs / "build-1.md"
            rec.write_text("# Build record\n", encoding="utf-8")

            # Dry-run with older_than=30, keep_last=2 -> keeps run-new-1 + run-old-3, prunes 2 oldest
            preview = gc.collect_runs(root, older_than_days=30, keep_last=2, dry_run=True, now=now)
            self.assertTrue(preview["dry_run"])
            self.assertEqual(preview["pruned_count"], 2)
            self.assertEqual(preview["kept_count"], 2)
            self.assertGreaterEqual(preview["bytes_reclaimed"], 200)
            self.assertTrue((runs_dir / "run-old-1").exists())

            # Apply actually deletes only the 2 oldest
            applied = gc.collect_runs(root, older_than_days=30, keep_last=2, dry_run=False, now=now)
            self.assertFalse(applied["dry_run"])
            self.assertEqual(applied["pruned_count"], 2)
            self.assertFalse((runs_dir / "run-old-1").exists())
            self.assertFalse((runs_dir / "run-old-2").exists())
            self.assertTrue((runs_dir / "run-old-3").exists())
            self.assertTrue((runs_dir / "run-new-1").exists())
            self.assertTrue((runs_dir / ".gitkeep").exists())
            self.assertTrue(rec.exists())

    def test_gc_cli_and_api_require_confirm_for_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "gc", "--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertTrue(parsed["dry_run"])

            # API refuses dry_run=False without confirm=True
            status, _body, _ctype = ui.dispatch(
                root, "POST", "/api/gc", {},
                payload={"dry_run": False, "older_than_days": 30, "keep_last": 10},
                token_ok=True,
            )
            self.assertEqual(status, 400)

            # API dry_run=True succeeds without confirm
            status, body, _ctype = ui.dispatch(
                root, "POST", "/api/gc", {},
                payload={"dry_run": True, "older_than_days": 30, "keep_last": 10},
                token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["dry_run"])
            self.assertIn("/api/gc", ui_server.ADMIN_ONLY_PATHS)


class ScheduleHealthTests(unittest.TestCase):
    def test_record_and_read_schedule_health_cli_and_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            schedule.record_job_run(root, "weekly", ok=True, summary="digest assembled",
                                    timestamp="2026-11-28T16:00:00+00:00")
            schedule.record_job_run(root, "monitor", ok=False, error="gh auth expired",
                                    timestamp="2026-11-29T09:00:00+00:00")
            schedule.record_job_run(root, "monitor", ok=False, error="rate limited",
                                    timestamp="2026-11-29T10:00:00+00:00")

            st = schedule.job_status(root)
            self.assertFalse(st["healthy"])
            self.assertTrue(st["jobs"]["weekly"]["last_ok"])
            self.assertEqual(st["jobs"]["monitor"]["consecutive_failures"], 2)
            self.assertEqual(st["jobs"]["monitor"]["last_error"], "rate limited")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "schedule", "status", "--json"])
            self.assertEqual(rc, 0)
            cli_data = json.loads(buf.getvalue())
            self.assertEqual(cli_data["jobs"]["monitor"]["consecutive_failures"], 2)

            status, body, _ctype = ui.dispatch(
                root, "GET", "/api/schedule/status", {}, None, token_ok=True
            )
            self.assertEqual(status, 200)
            api_data = json.loads(body)
            self.assertFalse(api_data["healthy"])

            snap = ui.snapshot(root)
            self.assertIn("schedule_health", snap)
            self.assertFalse(snap["schedule_health"]["healthy"])

        html = ui.render_page()
        self.assertIn("data-gc-preview", html)
        self.assertIn("data-gc-apply", html)
        self.assertIn('id="gc-factory"', html)
        self.assertIn("Scheduled job health", html)

    def test_launchers_and_cron_wire_schedule_record_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            shown = schedule.show(root)
            self.assertIn("schedule record --job weekly --ok", shown)
            self.assertIn("schedule record --job weekly --failed", shown)

            mon = schedule.monitor_show(root, interval="hourly")
            self.assertIn("schedule record --job monitor --ok", mon)
            self.assertIn("schedule record --job monitor --failed", mon)

            schedule.install(root, runner=lambda _argv: "", platform="win32")
            launcher_text = (root / "private" / "run-weekly.cmd").read_text(encoding="utf-8")
            self.assertIn("schedule record --job weekly --failed", launcher_text)
            self.assertIn("schedule record --job weekly --ok", launcher_text)

            rc = cli.main(["--root", str(root), "schedule", "record", "--job", "weekly", "--failed", "--error", "sync error"])
            self.assertEqual(rc, 0)
            st = schedule.job_status(root)
            self.assertFalse(st["healthy"])
            self.assertEqual(st["jobs"]["weekly"]["last_error"], "sync error")


if __name__ == "__main__":
    unittest.main()
