"""Phase 0 local hardening, RBAC/header hygiene, and CLI-GUI parity tests."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from ctx import config, db, safety, ui, ui_server


class AtomicConfigWriteTests(unittest.TestCase):
    def test_all_config_mutators_use_atomic_write_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls: list[dict] = []
            real_write = config._write_config

            def spy(r: Path, payload: dict) -> None:
                calls.append(dict(payload))
                real_write(r, payload)

            with patch.object(config, "_write_config", side_effect=spy):
                tok = config.set_hook_token(root)
                self.assertTrue(tok)
                config.save_actor(root, "actor-alice")
                config.save_factory(root, {"max_builds_per_day": 5})
                config.save_sync_repos(root, ["acme/app"])
                config.save_model(root, {"provider": "openai", "name": "gpt-4o"})
                config.save_blocks(root, roles={"build": "fast"})

            self.assertEqual(len(calls), 6)
            raw = config.read_raw(root)
            self.assertEqual(raw["hook_token"], tok)
            self.assertEqual(raw["actor"], "actor-alice")
            self.assertEqual(raw["factory"]["max_builds_per_day"], 5)
            self.assertEqual(raw["sync"]["repos"], ["acme/app"])
            self.assertEqual(raw["model"]["name"], "gpt-4o")
            self.assertEqual(raw["roles"]["build"], "fast")


class DockerWorktreeMountTests(unittest.TestCase):
    def test_worktree_gitfile_mounts_gitdir_and_commondir_ro_on_posix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            common = base / "repo" / ".git"
            worktree_gitdir = common / "worktrees" / "wt1"
            worktree_gitdir.mkdir(parents=True)
            (worktree_gitdir / "commondir").write_text("../..\n", encoding="utf-8")

            code = base / "checkout"
            code.mkdir()
            (code / ".git").write_text(f"gitdir: {worktree_gitdir}\n", encoding="utf-8")

            with patch.object(safety, "_is_posix", return_value=True), \
                 patch.object(safety.os, "getuid", lambda: 1000, create=True), \
                 patch.object(safety.os, "getgid", lambda: 1000, create=True):
                argv = safety._docker_command(code, "pytest", "python:3.12-slim", {}, "test-ctr")

            self.assertIn(f"{code / '.git'}:/src/.git:ro", argv)
            self.assertIn(f"{worktree_gitdir.resolve()}:{worktree_gitdir.resolve()}:ro", argv)
            self.assertIn(f"{common.resolve()}:{common.resolve()}:ro", argv)


class RbacAndHeadersTests(unittest.TestCase):
    def test_admin_only_paths_match_live_routes(self) -> None:
        self.assertIn("/api/model/add", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/factory/new", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/factory/delete", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/prompt/promote", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/spec/draft", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/spec/draft-all", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/review", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/context/publish", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/schedule", ui_server.ADMIN_ONLY_PATHS)
        self.assertNotIn("/api/model/profile", ui_server.ADMIN_ONLY_PATHS)
        self.assertNotIn("/api/hook/set", ui_server.ADMIN_ONLY_PATHS)

        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/model/add"))
        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/factory/new"))
        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/spec/draft"))
        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/spec/draft-all"))
        self.assertIsNone(ui_server.check_permission("admin", "POST", "/api/model/add"))
        self.assertIsNone(ui_server.check_permission("admin", "POST", "/api/spec/draft-all"))

    def test_http_security_headers_sent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            server = ui_server.CockpitServer(root, ("127.0.0.1", 0), "test-token")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
                    csp = resp.headers.get("Content-Security-Policy") or ""
                    self.assertIn("default-src 'self'", csp)
                    self.assertIn("frame-ancestors 'none'", csp)
            finally:
                server.shutdown()
                server.server_close()


class Phase0ParityTests(unittest.TestCase):
    def test_run_log_endpoint_and_cockpit_form(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            status, body, _ctype = ui.dispatch(
                root, "POST", "/api/run/log", {},
                payload={
                    "factory": "weekly-project-status",
                    "task": "project-demo",
                    "prompt_version": "v1",
                    "verdict": "approved",
                    "output": "All green.",
                },
                token_ok=True,
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data["ok"])
            self.assertGreater(data["id"], 0)

            conn = db.connect(root)
            try:
                row = conn.execute(
                    "SELECT factory, task_ref, prompt_version, verdict, output FROM runs WHERE id = ?",
                    (data["id"],),
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(row)
            self.assertEqual(row["factory"], "weekly-project-status")
            self.assertEqual(row["verdict"], "approved")
            self.assertEqual(row["output"], "All green.")

        html = ui.render_page()
        self.assertIn('id="log-run"', html)
        self.assertIn('name="project"', html)
        self.assertIn('name="mode"', html)
        self.assertIn("/api/run/log", html)

    def test_spec_approve_rejects_invalid_build_before_approving(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            with patch.object(ui, "approve_spec") as m_app:
                status, _body, _ctype = ui.dispatch(
                    root, "POST", "/api/spec/approve", {},
                    payload={"contribution": "contribution-demo-1", "build": True, "publish": True},
                    token_ok=True,
                )
            self.assertEqual(status, 400)
            m_app.assert_not_called()

            with patch.object(ui, "approve_spec") as m_app:
                status, _body, _ctype = ui.dispatch(
                    root, "POST", "/api/spec/approve", {},
                    payload={"contribution": "contribution-demo-1", "build": True, "max_steps": "bad"},
                    token_ok=True,
                )
            self.assertEqual(status, 400)
            m_app.assert_not_called()

    def test_context_publish_accepts_custom_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            custom_dir = root / "export-out"
            with patch("ctx.stead_publish.publish_stead_dir",
                       return_value={"ok": True, "dir": str(custom_dir)}) as mock_pub:
                status, body, _ctype = ui.dispatch(
                    root, "POST", "/api/context/publish", {},
                    payload={"repo": "repo-demo", "dir": str(custom_dir)},
                    token_ok=True,
                )
            self.assertEqual(status, 200)
            mock_pub.assert_called_once_with(root, "repo-demo", target_dir=custom_dir)
            self.assertTrue(json.loads(body)["ok"])

    def test_spec_approve_with_build_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            with patch.object(ui, "approve_spec", return_value={"ok": True, "approved": True}) as m_app, \
                 patch.object(ui, "build_task", return_value={"ok": True, "task_id": "t-1"}) as m_bld:
                status, body, _ctype = ui.dispatch(
                    root, "POST", "/api/spec/approve", {},
                    payload={"contribution": "contribution-demo-1", "build": True},
                    token_ok=True,
                )
            self.assertEqual(status, 200)
            m_app.assert_called_once_with(root, "contribution-demo-1")
            m_bld.assert_called_once()
            data = json.loads(body)
            self.assertTrue(data["approved"])
            self.assertEqual(data["task_id"], "t-1")


if __name__ == "__main__":
    unittest.main()
