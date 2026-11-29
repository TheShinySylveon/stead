"""Tests for shared-server hardening: roles, permissions, rate limiting, TLS (#64)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ctx import accounts, db, frontmatter, ui


class TestServerHardening(unittest.TestCase):
    def _root_with_actor(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / "context/actors").mkdir(parents=True)
        actor = {
            "id": "actor-sam", "type": "actor", "title": "Sam",
            "created": "2026-11-29", "updated": "2026-11-29", "kind": "human",
        }
        (root / "context/actors/sam.md").write_text(
            frontmatter.dumps(actor, "# Sam\n"), encoding="utf-8")
        db.init_db(root)
        return root

    def test_account_roles_add_verify_list_and_set_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root_with_actor(tmp)
            pw = accounts.add(root, "sam", "actor-sam", role="viewer")
            listed = accounts.public_list(root)
            self.assertEqual(listed[0]["role"], "viewer")
            verified = accounts.verify(root, "sam", pw)
            self.assertEqual(verified["role"], "viewer")

            updated = accounts.set_role(root, "sam", "editor")
            self.assertEqual(updated["role"], "editor")
            self.assertEqual(accounts.verify(root, "sam", pw)["role"], "editor")

            with self.assertRaises(accounts.AccountError):
                accounts.set_role(root, "sam", "superuser")

    def test_role_permissions_matrix(self):
        # Viewer: GET allowed, POST blocked except /api/session/end.
        self.assertIsNone(ui.check_permission("viewer", "GET", "/api/snapshot"))
        self.assertIsNone(ui.check_permission("viewer", "POST", "/api/session/end"))
        self.assertIsNotNone(ui.check_permission("viewer", "POST", "/api/task"))
        self.assertIsNotNone(ui.check_permission("viewer", "POST", "/api/account"))

        # Editor: context writes allowed, admin endpoints blocked.
        self.assertIsNone(ui.check_permission("editor", "POST", "/api/task"))
        self.assertIsNone(ui.check_permission("editor", "POST", "/api/inbox/capture"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/account"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/settings"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/account/role"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/hook"))

        # Admin: allowed.
        self.assertIsNone(ui.check_permission("admin", "POST", "/api/account"))
        self.assertIsNone(ui.check_permission("admin", "POST", "/api/settings"))
        self.assertIsNone(ui.check_permission("admin", "POST", "/api/hook"))

    def test_rate_limiter_enforces_window_and_recovers(self):
        limiter = ui.RateLimiter({"auth": (3, 60.0)})
        t0 = 1000.0
        self.assertEqual(limiter.allow("10.0.0.1", "auth", now=t0)[0], True)
        self.assertEqual(limiter.allow("10.0.0.1", "auth", now=t0 + 1)[0], True)
        self.assertEqual(limiter.allow("10.0.0.1", "auth", now=t0 + 2)[0], True)
        ok, retry = limiter.allow("10.0.0.1", "auth", now=t0 + 3)
        self.assertFalse(ok)
        self.assertGreaterEqual(retry, 1.0)
        # Different IP is unaffected.
        self.assertTrue(limiter.allow("10.0.0.2", "auth", now=t0 + 3)[0])
        # Window expires cleanly.
        self.assertTrue(limiter.allow("10.0.0.1", "auth", now=t0 + 61.0)[0])

    def test_tls_requires_both_cert_and_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root_with_actor(tmp)
            with self.assertRaises(SystemExit) as caught:
                ui.make_server(root, port=0, tls_cert="/nonexistent/cert.pem")
            self.assertIn("TLS requires both", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
