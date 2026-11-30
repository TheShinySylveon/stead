"""Tests for live SSE task streaming, structured build metrics, and persistence (#235)."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from ctx import db, tasks, ui, ui_server


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    event_name = "message"
    data_lines: list[str] = []
    for line in raw.splitlines():
        if line.startswith(":"):
            continue
        if not line.strip():
            if data_lines:
                events.append((event_name, json.loads("\n".join(data_lines))))
                event_name = "message"
                data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    if data_lines:
        events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class TaskStreamingTests(unittest.TestCase):
    def test_structured_metrics_and_sqlite_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            runner = tasks.TaskRunner(root)

            def job(progress):
                progress("step 1/5 read", {"step": 1, "max_steps": 5, "tokens": 1200, "cost_usd": 0.01})
                progress("step 2/5 edit")
                return {"ok": True, "branch": "stead/1-demo"}

            tid = runner.start("build", "contribution-demo-1", job)
            for _ in range(50):
                snap = runner.get(tid)
                if snap and snap["status"] != "running":
                    break
                time.sleep(0.02)

            snap = runner.get(tid)
            self.assertIsNotNone(snap)
            self.assertEqual(snap["status"], "done")
            self.assertEqual(snap["metrics"]["step"], 2)
            self.assertEqual(snap["metrics"]["max_steps"], 5)
            self.assertEqual(snap["metrics"]["tokens"], 1200)
            self.assertEqual(snap["metrics"]["cost_usd"], 0.01)

            # A fresh TaskRunner (simulating server restart) still sees the persisted task.
            restarted = tasks.TaskRunner(root)
            persisted = restarted.get(tid)
            self.assertIsNotNone(persisted)
            self.assertEqual(persisted["status"], "done")
            self.assertEqual(persisted["metrics"]["tokens"], 1200)
            self.assertEqual(persisted["result"]["branch"], "stead/1-demo")
            self.assertTrue(any(t["id"] == tid for t in restarted.list()))

            # CLI parity: `stead run tasks --json` returns the same saved task history.
            import io
            from contextlib import redirect_stdout
            from ctx import cli
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "run", "tasks", "--json"])
            self.assertEqual(rc, 0)
            cli_tasks = json.loads(buf.getvalue())["tasks"]
            self.assertTrue(any(t["id"] == tid and t["metrics"]["tokens"] == 1200 for t in cli_tasks))

    def test_sse_stream_progress_done_failed_and_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            server = ui_server.CockpitServer(root, ("127.0.0.1", 0), "tok")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                gate = threading.Event()

                def ok_job(progress):
                    gate.wait(timeout=3.0)
                    progress("step 1/2 edit", {"step": 1, "max_steps": 2, "tokens": 500, "max_tokens": 10000})
                    time.sleep(0.05)
                    return {"ok": True}

                tid = server.tasks.start("build", "contribution-1", ok_job)

                def release():
                    time.sleep(0.08)
                    gate.set()

                threading.Thread(target=release, daemon=True).start()
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/task/stream?id={tid}", timeout=5
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("text/event-stream", resp.headers.get("Content-Type") or "")
                    raw = resp.read().decode("utf-8")

                events = _parse_sse(raw)
                self.assertGreaterEqual(len(events), 2)
                self.assertEqual(events[-1][0], "done")
                self.assertEqual(events[-1][1]["status"], "done")
                self.assertEqual(events[-1][1]["metrics"]["tokens"], 500)

                # Failed task streams a failed event
                def fail_job(progress):
                    progress("starting")
                    raise RuntimeError("boom")

                fail_id = server.tasks.start("build", "contribution-2", fail_job)
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/task/stream?id={fail_id}", timeout=5
                ) as resp:
                    fail_events = _parse_sse(resp.read().decode("utf-8"))
                self.assertEqual(fail_events[-1][0], "failed")
                self.assertIn("boom", fail_events[-1][1]["error"])

                # Unknown task id returns 404
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/task/stream?id=nonexistent", timeout=5
                    )
                self.assertEqual(ctx.exception.code, 404)

                # /api/tasks lists both tasks
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tasks", timeout=5) as resp:
                    listing = json.loads(resp.read().decode("utf-8"))
                ids = {t["id"] for t in listing["tasks"]}
                self.assertIn(tid, ids)
                self.assertIn(fail_id, ids)
            finally:
                server.shutdown()
                server.server_close()

    def test_cockpit_renders_sse_client(self) -> None:
        html = ui.render_page()
        self.assertIn("/api/task/stream?id=", html)
        self.assertIn("EventSource", html)
        self.assertIn("formatTaskMetrics", html)


if __name__ == "__main__":
    unittest.main()
