"""Check the local onboarding commands across separate app and data folders."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, urlopen


SOURCE = Path(__file__).resolve().parents[1]


def _rmtree(path: Path) -> None:
    """Remove a directory tree even when Windows read-only attributes are set."""
    def _clear_ro(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass  # best-effort attribute reset before retry
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_ro)
    else:
        shutil.rmtree(path, onerror=_clear_ro)


class WorkspaceTest(unittest.TestCase):
    def run_stead(self, app, *args):
        return subprocess.check_output(
            [sys.executable, "-B", "-m", "stead", *args], cwd=app,
            env=self.env, encoding="utf-8", timeout=20,
        )

    @contextmanager
    def cockpit(self, app, workspace):
        log_path = app / "cockpit.log"
        with log_path.open("wb") as output:
            process = subprocess.Popen(
                [sys.executable, "-B", "-u", "-m", "stead", "--root", str(workspace),
                 "ui", "--no-browser", "--port", "0"],
                cwd=app, env=self.env, stdout=output, stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 15
                log = ""
                while time.monotonic() < deadline:
                    log = log_path.read_text(encoding="utf-8", errors="replace")
                    match = re.search(r"http://127\.0\.0\.1:\d+/", log)
                    if match:
                        yield match[0]
                        return
                    if process.poll() is not None:
                        break
                    time.sleep(0.05)
                self.fail(f"Cockpit did not start: {log}")
            finally:
                process.terminate()
                process.wait(timeout=10)

    @staticmethod
    def fetch(url, route="", payload=None, token=None):
        headers = {} if token is None else {
            "X-Ctx-Token": token, "Content-Type": "application/json",
        }
        request = Request(url + route, data=None if payload is None else json.dumps(payload).encode(),
                          headers=headers)
        with urlopen(request, timeout=5) as response:
            return response.read().decode("utf-8")

    def test_cockpit_and_cli_reopen_workspace_from_replacement_app(self):
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("STEAD_") and key not in ("PYTHONPATH", "PYTHONHOME")}
        self.env["PYTHONIOENCODING"] = "utf-8"
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            workspace = base / "Stead Workspace"
            workspace.mkdir()
            app = base / "First App"
            replacement = base / "Replacement App"
            for checkout in (app, replacement):
                for folder in ("ctx", "stead", "factories"):
                    shutil.copytree(SOURCE / folder, checkout / folder,
                                    ignore=shutil.ignore_patterns("__pycache__", "runs", "results"))

            self.run_stead(app, "--root", str(workspace), "init")
            with self.cockpit(app, workspace) as url:
                snapshot = json.loads(self.fetch(url, "api/snapshot"))
                self.assertTrue(snapshot["first_run"])
                token = re.search(r'<meta name="ctx-token" content="([^"]+)">', self.fetch(url))[1]
                welcome = json.loads(self.fetch(url, "api/welcome", {"title": "My Project"}, token))
                self.fetch(url, "api/task", {"title": "Check saved task", "project": welcome["project"]}, token)
                snapshot = json.loads(self.fetch(url, "api/snapshot"))
                shipped = {"context-maintenance", "feature-builder", "weekly-contribution-digest",
                           "weekly-project-status"}
                self.assertEqual({item["name"] for item in snapshot["factories"]}, shipped)
                for name in shipped:
                    self.assertTrue((workspace / "factories" / name / "FACTORY.md").is_file())
            markdown = workspace / "context/tasks/check-saved-task.md"
            self.assertIn("# Check saved task", markdown.read_text(encoding="utf-8"))
            self.assertFalse((app / "state.db").exists())
            self.assertFalse((app / "context").exists())
            # Remove the old app entirely; only the data folder survives replacement.
            _rmtree(app)
            tasks = self.run_stead(replacement, "--root", str(workspace), "task", "list")
            self.assertIn("Check saved task", tasks)
            with self.cockpit(replacement, workspace) as url:
                snapshot = json.loads(self.fetch(url, "api/snapshot"))
                self.assertFalse(snapshot["first_run"])
                self.assertIn("Check saved task", [task["title"] for task in snapshot["tasks"]])
            self.assertFalse((replacement / "state.db").exists())
            self.assertFalse((replacement / "context").exists())

            restored = base / "Restored Workspace"
            shutil.copytree(workspace, restored, ignore=shutil.ignore_patterns("state.db*"))
            self.run_stead(replacement, "--root", str(restored), "init")
            tasks = self.run_stead(replacement, "--root", str(restored), "task", "list")
            self.assertIn("Check saved task", tasks)
            self.assertEqual(markdown.read_bytes(), (restored / markdown.relative_to(workspace)).read_bytes())

            self.run_stead(replacement, "init")
            self.run_stead(replacement, "welcome", "--title", "Default Root")
            self.assertTrue((replacement / "context/projects/default-root.md").is_file())
            self.assertFalse((workspace / "context/projects/default-root.md").exists())
