"""Phase 27 tests: quick capture CLI, CI/git hook generators, and recent workspaces."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

from ctx import ci_hooks, cli, config, db, objects, ui_routes


class CiHooksAndQuickCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "ws"
        self.repo_dir = Path(self.tmp.name) / "my-repo"
        self.cfg_dir = Path(self.tmp.name) / "cfg"
        self.root.mkdir(parents=True)
        (self.repo_dir / ".git" / "hooks").mkdir(parents=True)
        db.init_db(self.root)
        objects.write_object(
            self.root,
            "repo",
            self.root / "context" / "repos" / "my-repo.md",
            {
                "id": "repo-my-repo",
                "type": "repo",
                "title": "My Repo",
                "created": "2026-12-03",
                "updated": "2026-12-03",
                "status": "active",
                "kind": "own",
                "code_path": str(self.repo_dir),
            },
            "# My Repo\n",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_snippets_and_pre_push_hook_install_with_safety_guard(self) -> None:
        wf = ci_hooks.render_github_action()
        self.assertIn("stead doctor --drift", wf)
        self.assertIn("stead slop", wf)

        hook = ci_hooks.render_pre_push_hook()
        self.assertIn(ci_hooks.STEAD_HOOK_MARKER, hook)

        # Install into empty hooks dir
        res = ci_hooks.install_pre_push_hook(self.root, "repo-my-repo")
        self.assertTrue(res["ok"])
        hook_path = Path(res["hook_path"])
        self.assertTrue(hook_path.is_file())

        # Re-installing over a Stead-managed hook succeeds without force
        res2 = ci_hooks.install_pre_push_hook(self.root, "repo-my-repo")
        self.assertTrue(res2["ok"])

        # Custom user hook is protected unless force=True
        hook_path.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
        with self.assertRaises(ci_hooks.HookError):
            ci_hooks.install_pre_push_hook(self.root, "repo-my-repo")
        res3 = ci_hooks.install_pre_push_hook(self.root, "repo-my-repo", force=True)
        self.assertTrue(res3["ok"])
        self.assertIn(ci_hooks.STEAD_HOOK_MARKER, hook_path.read_text(encoding="utf-8"))

        # API routes
        st, body, _ct = ui_routes.dispatch_request(self.root, "GET", "/api/hooks/snippets", {}, None, token_ok=True)
        self.assertEqual(st, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("github_action", data)
        self.assertIn("pre_push", data)

    def test_quick_capture_and_recent_workspaces_cli(self) -> None:
        ws2 = Path(self.tmp.name) / "ws2"
        ws2.mkdir()
        with unittest.mock.patch.dict(os.environ, {"STEAD_CONFIG_DIR": str(self.cfg_dir)}):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "capture", "Remember to add rate-limit metrics"])
            self.assertEqual(rc, 0)
            self.assertIn("captured -> inbox/", buf.getvalue())
            inbox_files = list((self.root / "inbox").glob("*.md"))
            self.assertEqual(len(inbox_files), 1)

            config.save_default_workspace(self.root)
            config.record_recent_workspace(ws2)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "workspace", "list", "--json"])
            self.assertEqual(rc, 0)
            recents = json.loads(buf.getvalue())["recent_roots"]
            self.assertEqual(recents[0], str(ws2.resolve()))
            self.assertIn(str(self.root.resolve()), recents)

            # hooks CLI
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "hooks", "github-action"])
            self.assertEqual(rc, 0)
            self.assertIn("Stead Quality Gates", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
