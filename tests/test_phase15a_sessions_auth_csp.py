"""Phase 15A tests: persistent SQLite sessions, hardened auth, CSP nonces, HTTP keep-alive & /healthz."""

from __future__ import annotations

import http.client
import io
import json
import os
import re
import sqlite3
import tempfile
import threading
import unittest
import unittest.mock as mock
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from ctx import accounts, cli, db, sessions, ui, ui_server
from ctx.accounts import AccountError


def _req(
    port: int,
    method: str,
    path: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read().decode("utf-8", errors="replace")


def _extract_cookie(headers: dict[str, str]) -> tuple[str, str]:
    for k, v in headers.items():
        if k.lower() == "set-cookie":
            return v.split(";", 1)[0], v
    return "", ""


class Phase15ASessionStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        db.init_db(self.root)
        ui.add_actor(self.root, "Ada", "human")
        ui.add_actor(self.root, "Bob", "human")
        accounts.add(self.root, "ada", "actor-ada", password="secret-ada-1234", role="admin")
        accounts.add(self.root, "ada-mobile", "actor-ada", password="secret-mob-1234", role="editor")
        accounts.add(self.root, "bob", "actor-bob", password="secret-bob-1234", role="viewer")

    def test_sessions_store_hash_only_and_slide_expiry(self) -> None:
        t0 = 1_700_000_000.0
        created = sessions.create_session(self.root, "ada", "actor-ada", ttl=3600, now=t0)
        raw_tok = created["token"]
        conn = sqlite3.connect(db.db_path(self.root))
        try:
            rows = conn.execute("SELECT token_hash, account_name, csrf_token FROM sessions").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertNotEqual(rows[0][0], raw_tok)
        self.assertNotIn(raw_tok, rows[0][0])

        # Activity past SLIDING_TOUCH_INTERVAL slides last_seen & expires forward.
        t1 = t0 + 120.0
        info = sessions.validate_session(self.root, raw_tok, ttl=3600, now=t1)
        self.assertIsNotNone(info)
        self.assertEqual(info["last_seen"], t1)
        self.assertEqual(info["expires"], t1 + 3600)

        # Past expiry returns None and removes the row.
        self.assertIsNone(sessions.validate_session(self.root, raw_tok, ttl=3600, now=t1 + 4000))
        self.assertEqual(sessions.list_sessions(self.root, now=t1 + 4000), [])

    def test_revoke_account_sessions_keys_on_account_name_not_actor(self) -> None:
        s1 = sessions.create_session(self.root, "ada", "actor-ada")
        s2 = sessions.create_session(self.root, "ada-mobile", "actor-ada")
        # Both accounts share actor-ada; revoking ada-mobile must NOT revoke ada.
        removed = sessions.revoke_account_sessions(self.root, "ada-mobile")
        self.assertEqual(removed, 1)
        self.assertIsNone(sessions.validate_session(self.root, s2["token"]))
        self.assertIsNotNone(sessions.validate_session(self.root, s1["token"]))

    def test_account_lifecycle_cli_and_last_admin_protection(self) -> None:
        # Cannot disable or demote the last active admin.
        with self.assertRaises(AccountError):
            accounts.set_disabled(self.root, "ada", True)
        with self.assertRaises(AccountError):
            accounts.set_role(self.root, "ada", "editor")
        with self.assertRaises(AccountError):
            accounts.delete(self.root, "ada")

        # CLI disable + re-enable + password change + delete + sessions
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "account", "disable", "--name", "bob"])
        self.assertEqual(rc, 0)
        self.assertIsNone(accounts.verify(self.root, "bob", "secret-bob-1234"))
        self.assertTrue(accounts.is_disabled(self.root, "bob"))

        with redirect_stdout(io.StringIO()):
            rc = cli.main(["--root", str(self.root), "account", "disable", "--name", "bob", "--enable"])
        self.assertEqual(rc, 0)
        self.assertIsNotNone(accounts.verify(self.root, "bob", "secret-bob-1234"))

        with redirect_stdout(io.StringIO()):
            rc = cli.main([
                "--root", str(self.root), "account", "password",
                "--name", "bob", "--current", "secret-bob-1234", "--new", "brand-new-bob-pw99",
            ])
        self.assertEqual(rc, 0)
        self.assertIsNone(accounts.verify(self.root, "bob", "secret-bob-1234"))
        self.assertIsNotNone(accounts.verify(self.root, "bob", "brand-new-bob-pw99"))

        s_ada = sessions.create_session(self.root, "ada", "actor-ada")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.main(["--root", str(self.root), "account", "sessions", "--json"])
        self.assertEqual(rc, 0)
        listed = json.loads(out.getvalue())
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], s_ada["id"])

        with redirect_stdout(io.StringIO()):
            rc = cli.main(["--root", str(self.root), "account", "sessions", "--revoke-all"])
        self.assertEqual(rc, 0)
        self.assertEqual(sessions.list_sessions(self.root), [])

        with redirect_stdout(io.StringIO()):
            rc = cli.main(["--root", str(self.root), "account", "delete", "--name", "bob"])
        self.assertEqual(rc, 0)
        self.assertNotIn("bob", [a["name"] for a in accounts.public_list(self.root)])


class Phase15ASharedServerHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        db.init_db(self.root)
        ui.add_actor(self.root, "Alice", "human")
        ui.add_actor(self.root, "Bob", "human")
        self.alice_pw = accounts.add(self.root, "alice", "actor-alice", role="admin")
        self.bob_pw = accounts.add(self.root, "bob", "actor-bob", role="viewer")

    def _start_server(self, *, deployment: str = "multi", trusted_proxies: frozenset[str] = frozenset(),
                      allowed_hosts: frozenset[str] = frozenset(), sso_header: str = "") -> ui_server.CockpitServer:
        srv = ui_server.CockpitServer(self.root, ("127.0.0.1", 0), "server-static-tok")
        srv.deployment = deployment
        srv.trusted_proxies = trusted_proxies
        srv.allowed_hosts = allowed_hosts
        srv.sso_header = sso_header
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        def _stop() -> None:
            srv.shutdown()
            t.join(timeout=2)
            srv.server_close()

        self.addCleanup(_stop)
        return srv

    def test_sessions_persist_across_restart_and_per_session_csrf(self) -> None:
        srv1 = self._start_server()
        p1 = srv1.server_address[1]

        # Login Alice and Bob on server #1.
        st, hdrs_a, raw_a = _req(p1, "POST", "/api/session", {"name": "alice", "password": self.alice_pw})
        self.assertEqual(st, 200)
        cookie_a, full_cookie_a = _extract_cookie(hdrs_a)
        csrf_a = json.loads(raw_a)["csrf_token"]
        self.assertIn("SameSite=Strict", full_cookie_a)
        self.assertIn("Max-Age=", full_cookie_a)

        st, hdrs_b, raw_b = _req(p1, "POST", "/api/session", {"name": "bob", "password": self.bob_pw})
        self.assertEqual(st, 200)
        cookie_b, _ = _extract_cookie(hdrs_b)
        csrf_b = json.loads(raw_b)["csrf_token"]
        self.assertNotEqual(csrf_a, csrf_b)

        # Cross-session CSRF token and static server token must both be rejected.
        st, _, _ = _req(p1, "POST", "/api/capture", {"title": "Cross"},
                        headers={"Cookie": cookie_a, "X-Ctx-Token": csrf_b})
        self.assertEqual(st, 403)
        st, _, _ = _req(p1, "POST", "/api/capture", {"title": "Static"},
                        headers={"Cookie": cookie_a, "X-Ctx-Token": "server-static-tok"})
        self.assertEqual(st, 403)

        # Own per-session CSRF token succeeds.
        st, _, _ = _req(p1, "POST", "/api/capture", {"title": "Valid"},
                        headers={"Cookie": cookie_a, "X-Ctx-Token": csrf_a})
        self.assertEqual(st, 200)

        # Viewer self-service password change succeeds with Bob's own session CSRF.
        st, _, _ = _req(
            p1, "POST", "/api/account/password",
            {"current_password": self.bob_pw, "new_password": "bob-new-strong-pw-99"},
            headers={"Cookie": cookie_b, "X-Ctx-Token": csrf_b},
        )
        self.assertEqual(st, 200)

        # Start a brand new server #2 (simulating process restart) against the same root:
        # Alice's session and CSRF token continue working!
        srv2 = self._start_server()
        p2 = srv2.server_address[1]
        st, _, _ = _req(p2, "GET", "/api/snapshot", headers={"Cookie": cookie_a})
        self.assertEqual(st, 200)
        st, _, _ = _req(p2, "POST", "/api/capture", {"title": "After restart"},
                        headers={"Cookie": cookie_a, "X-Ctx-Token": csrf_a})
        self.assertEqual(st, 200)

        # Admin disables Bob -> Bob's active session is invalidated immediately.
        st, _, _ = _req(p2, "POST", "/api/account/disable", {"name": "bob", "disabled": True},
                        headers={"Cookie": cookie_a, "X-Ctx-Token": csrf_a})
        self.assertEqual(st, 200)
        st, _, _ = _req(p2, "GET", "/api/snapshot", headers={"Cookie": cookie_b})
        self.assertEqual(st, 401)

    def test_origin_referer_allowed_hosts_proxy_https_and_sso(self) -> None:
        srv = self._start_server(
            trusted_proxies=frozenset({"127.0.0.1"}),
            allowed_hosts=frozenset({"stead.example.com"}),
            sso_header="Remote-User",
        )
        port = srv.server_address[1]

        # /healthz works unauthenticated even on loopback when STEAD_ALLOWED_HOSTS is restricted.
        st, hdrs, raw = _req(port, "GET", "/healthz")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["ok"])
        self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")

        # Unauthorized Host rejected on API.
        st, _, _ = _req(port, "GET", "/api/snapshot", headers={"Host": "evil.example.com"})
        self.assertEqual(st, 403)

        # Proxy X-Forwarded-Proto: https from trusted proxy triggers HSTS & Secure cookie.
        st, hdrs, raw = _req(
            port, "POST", "/api/session",
            {"name": "alice", "password": self.alice_pw},
            headers={"Host": "stead.example.com", "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(st, 200)
        _, full_cookie = _extract_cookie(hdrs)
        self.assertIn("; Secure", full_cookie)
        self.assertIn("max-age=", hdrs.get("Strict-Transport-Security", ""))

        # Cross-origin POST blocked with 403.
        st, _, _ = _req(
            port, "POST", "/api/session",
            {"name": "alice", "password": self.alice_pw},
            headers={"Host": "stead.example.com", "Origin": "https://attacker.example"},
        )
        self.assertEqual(st, 403)

        st, _, _ = _req(
            port, "POST", "/api/session",
            {"name": "alice", "password": self.alice_pw},
            headers={"Host": "stead.example.com", "Referer": "https://attacker.example/phish"},
        )
        self.assertEqual(st, 403)

        # Reverse-proxy SSO header authenticates active account without cookie.
        st, _, raw = _req(
            port, "GET", "/api/snapshot",
            headers={"Host": "stead.example.com", "Remote-User": "alice"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["signed_in"], "actor-alice")

        # Untrusted peer cannot spoof Remote-User or X-Forwarded-Proto.
        srv.trusted_proxies = frozenset({"10.0.0.1"})
        st, _, _ = _req(
            port, "GET", "/api/snapshot",
            headers={"Host": "stead.example.com", "Remote-User": "alice"},
        )
        self.assertEqual(st, 401)

    def test_csp_nonces_keep_alive_and_unified_headers(self) -> None:
        srv = self._start_server(deployment="single")
        port = srv.server_address[1]
        self.assertTrue(srv.daemon_threads)

        # Two GET / requests get distinct cryptographic nonces and zero unsafe-inline in script/style-elem.
        st1, h1, body1 = _req(port, "GET", "/")
        st2, h2, body2 = _req(port, "GET", "/")
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        csp1 = h1.get("Content-Security-Policy", "")
        csp2 = h2.get("Content-Security-Policy", "")
        self.assertNotIn("script-src 'self' 'unsafe-inline'", csp1)
        m1 = re.search(r"script-src 'self' 'nonce-([^']+)'", csp1)
        m2 = re.search(r"script-src 'self' 'nonce-([^']+)'", csp2)
        self.assertIsNotNone(m1)
        self.assertIsNotNone(m2)
        self.assertNotEqual(m1.group(1), m2.group(1))
        self.assertIn(f'<script nonce="{m1.group(1)}">', body1)
        self.assertIn(f'<style nonce="{m1.group(1)}">', body1)

        # True HTTP/1.1 keep-alive reuses a single TCP connection across requests.
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", "/healthz")
            r1 = conn.getresponse()
            r1.read()
            self.assertEqual(r1.status, 200)
            self.assertEqual((r1.getheader("Connection") or "").lower(), "keep-alive")
            sock1 = conn.sock

            conn.request("GET", "/api/snapshot")
            r2 = conn.getresponse()
            r2.read()
            self.assertEqual(r2.status, 200)
            self.assertIs(conn.sock, sock1)
        finally:
            conn.close()

        # Multi-user gate page also gets nonce CSP and 429 carries unified security headers.
        srv_m = self._start_server(deployment="multi")
        srv_m.rate_limiter = ui_server.RateLimiter(limits={"auth": (1, 60.0), "write": (60, 60.0)})
        pm = srv_m.server_address[1]
        st_g, h_g, body_g = _req(pm, "GET", "/")
        self.assertEqual(st_g, 200)
        mg = re.search(r"style-src-elem 'self' 'nonce-([^']+)'", h_g.get("Content-Security-Policy", ""))
        self.assertIsNotNone(mg)
        self.assertIn(f'<style nonce="{mg.group(1)}">', body_g)

        _req(pm, "POST", "/api/session", {"name": "alice", "password": "wrong"})
        st_429, h_429, _ = _req(pm, "POST", "/api/session", {"name": "alice", "password": "wrong"})
        self.assertEqual(st_429, 429)
        self.assertEqual(h_429.get("X-Frame-Options"), "DENY")
        self.assertIn("Retry-After", h_429)

    def test_make_server_reads_allowed_hosts_and_sso_env(self) -> None:
        with mock.patch.dict(os.environ, {
            "STEAD_ALLOWED_HOSTS": "Stead.Example.com, internal.local:8765",
            "STEAD_SSO_HEADER": "X-Forwarded-User",
            "STEAD_TRUSTED_PROXIES": "127.0.0.1",
        }):
            httpd = ui.make_server(self.root, "127.0.0.1", 0, deploy=True)
            try:
                self.assertEqual(httpd.allowed_hosts, frozenset({"stead.example.com", "internal.local"}))
                self.assertEqual(httpd.sso_header, "X-Forwarded-User")
                self.assertEqual(httpd.trusted_proxies, frozenset({"127.0.0.1"}))
            finally:
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
