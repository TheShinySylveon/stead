"""Tests for Phase 8A: persisted progress lines, per-task cancel, SSE Last-Event-ID."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ctx import db, ui
from ctx.tasks import TaskRunner


class TestPhase8ATasksCancelAndProgress(unittest.TestCase):
    def test_persisted_progress_survives_reload_and_cancel_marks_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db.init_db(root)
            runner = TaskRunner(root=root)
            gate = threading.Event()
            started_ev = threading.Event()

            def work(progress):
                progress("step 1 of 5", {"step": 1, "max_steps": 5})
                started_ev.set()
                gate.wait(timeout=2.0)
                return {"ok": True}

            tid = runner.start("build", "contrib-1", work)
            self.assertTrue(started_ev.wait(timeout=2.0))

            # Cancel via HTTP dispatch
            status, body, _ = ui.dispatch(
                root, "POST", "/api/task/cancel", "", {"id": tid},
                token_ok=True, tasks=runner,
            )
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertEqual(payload["task"]["status"], "cancelled")
            gate.set()
            time.sleep(0.05)

            # Reload from SQLite in a fresh TaskRunner instance: progress lines preserved!
            fresh = TaskRunner(root=root)
            loaded = fresh.get(tid)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["status"], "cancelled")
            self.assertIn("step 1 of 5", loaded["progress"])
            self.assertGreaterEqual(loaded["progress_total"], 2)


if __name__ == "__main__":
    unittest.main()
