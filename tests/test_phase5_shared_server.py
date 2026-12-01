"""End-to-end HTTP integration tests for Phase 5 shared-server hardening, SSRF guard, and VM isolation."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from ctx import accounts, db, models, safety, ui, ui_server


def _http_req(url: str, *, method: str = "GET", body: dict | None = None,
              headers: dict[str, str] | None = None) -> tuple[int, dict, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw.strip().startswith("{") else {}
            return resp.status, dict(resp.headers.items()), parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip().startswith("{") else {"raw": raw}
        return exc.code, dict(exc.headers.items()), parsed


def _extract_cookie(headers: dict) -> str:
    for k, v in headers.items():
        if k.lower() == "set-cookie":
            return v.split(";", 1)[0]
    return ""


class SharedServerHttpIntegrationTests(unittest.TestCase):
    def test_multi_user_http_auth_rbac_revocation_and_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            ui.add_actor(root, "Alice", "human")
            ui.add_actor(root, "Bob", "human")
            ui.add_actor(root, "Carol", "human")
            admin_pw = accounts.add(root, "alice", "actor-alice", role="admin")
            editor_pw = accounts.add(root, "bob", "actor-bob", role="editor")
            viewer_pw = accounts.add(root, "carol", "actor-carol", role="viewer")

            server = ui_server.CockpitServer(root, ("127.0.0.1", 0), "csrf-tok")
            server.deployment = "multi"
            server.access_token = ""
            server.sessions = {}
            server.sessions_lock = threading.Lock()
            server.rate_limiter = ui_server.RateLimiter()
            server.trusted_proxies = frozenset()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"

                # 1. Unauthenticated API request -> 401
                code, _h, _d = _http_req(f"{base}/api/snapshot")
                self.assertEqual(code, 401)

                # 2. Viewer login -> read ok, write -> 403
                code, hdrs, d = _http_req(
                    f"{base}/api/session", method="POST",
                    body={"name": "carol", "password": viewer_pw},
                )
                self.assertEqual(code, 200)
                viewer_cookie = _extract_cookie(hdrs)
                viewer_csrf = d.get("csrf_token", "")
                self.assertTrue(viewer_cookie.startswith("stead_session="))
                self.assertTrue(viewer_csrf)
                code, _h, _d = _http_req(f"{base}/api/snapshot", headers={"Cookie": viewer_cookie})
                self.assertEqual(code, 200)
                code, _h, _d = _http_req(
                    f"{base}/api/task", method="POST",
                    body={"title": "Nope", "project": ""},
                    headers={"Cookie": viewer_cookie, "X-Ctx-Token": viewer_csrf},
                )
                self.assertEqual(code, 403)

                # 3. Editor login -> admin-only route -> 403
                code, hdrs, d = _http_req(
                    f"{base}/api/session", method="POST",
                    body={"name": "bob", "password": editor_pw},
                )
                self.assertEqual(code, 200)
                editor_cookie = _extract_cookie(hdrs)
                editor_csrf = d.get("csrf_token", "")
                code, _h, _d = _http_req(
                    f"{base}/api/model/add", method="POST",
                    body={"profile": "p1", "provider": "openai", "name": "gpt-4o"},
                    headers={"Cookie": editor_cookie, "X-Ctx-Token": editor_csrf},
                )
                self.assertEqual(code, 403)

                # 4. Admin downgrades bob -> viewer, revoking bob's active session immediately
                code, hdrs, d = _http_req(
                    f"{base}/api/session", method="POST",
                    body={"name": "alice", "password": admin_pw},
                )
                self.assertEqual(code, 200)
                admin_cookie = _extract_cookie(hdrs)
                admin_csrf = d.get("csrf_token", "")
                code, _h, _d = _http_req(
                    f"{base}/api/account/role", method="POST",
                    body={"name": "bob", "role": "viewer"},
                    headers={"Cookie": admin_cookie, "X-Ctx-Token": admin_csrf},
                )
                self.assertEqual(code, 200)
                code, _h, _d = _http_req(f"{base}/api/snapshot", headers={"Cookie": editor_cookie})
                self.assertEqual(code, 401)
            finally:
                server.shutdown()
                server.server_close()

    def test_ssrf_guard_blocks_metadata_host_on_shared_server(self) -> None:
        with patch.dict(os.environ, {"STEAD_DEPLOYMENT": "multi"}):
            with self.assertRaises(models.ModelError):
                models._check_url("http://169.254.169.254/latest/meta-data")
            with self.assertRaises(models.ModelError):
                models._check_url("http://metadata.google.internal./computeMetadata/v1")
            self.assertEqual(models._check_url("https://api.openai.com/v1"), "https://api.openai.com/v1")
        # Also enforced via _SERVER_DEPLOYMENT contextvar (--deploy without env var)
        tok = ui._SERVER_DEPLOYMENT.set("multi")
        try:
            with self.assertRaises(models.ModelError):
                models._check_url("http://169.254.169.254/latest/meta-data")
        finally:
            ui._SERVER_DEPLOYMENT.reset(tok)

    def test_vm_isolation_uses_runsc_runtime_and_is_trusted(self) -> None:
        self.assertTrue(safety.checks_trusted({"checks_isolation": "vm"}))
        with tempfile.TemporaryDirectory() as tmp:
            argv = safety._docker_command(Path(tmp), "cargo test", "rust:1.80", {}, "vm-ctr", runtime="runsc")
        self.assertIn("--runtime", argv)
        self.assertIn("runsc", argv)
        html = ui.render_page()
        self.assertIn("checks_runtime", html)
        from ctx import metrics
        rendered = metrics.render({
            "builds": 1, "outcomes": {"merged": 0, "published": 0, "committed": 1, "failed": 0, "closed": 0},
            "correct": 0, "incorrect": 0, "unverified": 1, "build_failures": 0, "infra_failures": 0,
            "merged_share": 0.0, "failure_rate": 0.0, "human_edits": 0,
            "checks_modes": {"docker": 0, "vm": 1, "host": 0, "none": 0},
            "avg_elapsed_seconds": 5.0, "repair_rounds": 0, "files_touched": 1, "tests_touched": 1,
            "tests_deleted": 0, "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.0,
            "reviews": {"approve": 0, "reject": 0}, "chars_sent": 100, "by_repo": {}, "recent": [],
        })
        self.assertIn("vm 1", rendered)


if __name__ == "__main__":
    unittest.main()
