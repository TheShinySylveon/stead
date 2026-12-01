"""Phase 15B tests: complete RBAC matrix, per-repo ACLs, audit log, GET/account rate limits & optimistic concurrency."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from ctx import accounts, audit, cli, config, db, ui, ui_server
from tests.test_ctx import make_root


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


def _login(port: int, name: str, password: str) -> tuple[str, str]:
    st, hdrs, raw = _req(port, "POST", "/api/session", {"name": name, "password": password})
    assert st == 200, (st, raw)
    cookie = ""
    for k, v in hdrs.items():
        if k.lower() == "set-cookie":
            cookie = v.split(";", 1)[0]
            break
    csrf = json.loads(raw)["csrf_token"]
    return cookie, csrf


class Phase15BRbacAclAuditConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        ui.add_actor(self.root, "Alice", "human")
        ui.add_actor(self.root, "Bob", "human")
        ui.add_actor(self.root, "Carol", "human")
        self.alice_pw = accounts.add(self.root, "alice", "actor-alice", role="admin")
        self.bob_pw = accounts.add(self.root, "bob", "actor-bob", role="editor")
        self.carol_pw = accounts.add(self.root, "carol", "actor-carol", role="viewer")

        # Two separate repos + linked docs/contributions + one unlinked private doc
        cli.cmd_repo_add(self.root, "Alpha App", url="https://github.com/acme/alpha")
        cli.cmd_repo_add(self.root, "Beta Secret", url="https://github.com/acme/beta")
        ui.create_object(self.root, {
            "type": "document", "title": "Alpha Design",
            "repo": "repo-acme-alpha", "body": "Alpha architecture details.",
        })
        ui.create_object(self.root, {
            "type": "document", "title": "Beta Secret Plan",
            "repo": "repo-acme-beta", "body": "Top secret beta roadmap.",
        })
        ui.create_object(self.root, {
            "type": "document", "title": "Global Private Strategy",
            "body": "Internal global strategy memo.",
        })
        ui.create_contribution(self.root, {
            "title": "Alpha issue", "repo": "repo-acme-alpha", "kind": "issue", "number": 1,
        })
        ui.create_contribution(self.root, {
            "title": "Beta issue", "repo": "repo-acme-beta", "kind": "issue", "number": 2,
        })

    def _start_multi(self, *, limits: dict | None = None) -> ui_server.CockpitServer:
        srv = ui_server.CockpitServer(self.root, ("127.0.0.1", 0), "static-tok")
        srv.deployment = "multi"
        if limits is not None:
            srv.rate_limiter = ui_server.RateLimiter(limits=limits)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        def _stop() -> None:
            srv.shutdown()
            t.join(timeout=2)
            srv.server_close()

        self.addCleanup(_stop)
        return srv

    def test_complete_rbac_matrix_and_force_delete(self) -> None:
        # Newly closed ADMIN_ONLY_PATHS must block editors and viewers, allow admins.
        for path in (
            "/api/sync", "/api/model/test", "/api/model/list", "/api/task/cancel",
            "/api/actor", "/api/actor/use", "/api/improve/accept", "/api/improve/reject",
            "/api/improve/edit", "/api/build", "/api/review/address", "/api/spec/approve",
            "/api/spec/acceptance", "/api/factory/publish", "/api/factory/merge",
            "/api/factory/comment", "/api/contribution/file", "/api/account/repos",
        ):
            self.assertIn(path, ui_server.ADMIN_ONLY_PATHS)
            self.assertIsNotNone(ui_server.check_permission("viewer", "POST", path))
            self.assertIsNotNone(ui_server.check_permission("editor", "POST", path))
            self.assertIsNone(ui_server.check_permission("admin", "POST", path))

        # GET /api/audit is admin-only.
        self.assertIsNotNone(ui_server.check_permission("viewer", "GET", "/api/audit"))
        self.assertIsNotNone(ui_server.check_permission("editor", "GET", "/api/audit"))
        self.assertIsNone(ui_server.check_permission("admin", "GET", "/api/audit"))

        # Editor cannot force-delete an object (HTTP 403).
        status, raw, _ct = ui.dispatch(
            self.root, "POST", "/api/object/delete", {},
            {"type": "repo", "id": "repo-acme-alpha", "force": True},
            token_ok=True, session_role="editor",
        )
        self.assertEqual(status, 403, raw)

    def test_per_repo_acls_scope_snapshot_search_wiki_and_object_detail(self) -> None:
        # Scope bob (editor) strictly to repo-acme-alpha via CLI parity.
        with redirect_stdout(io.StringIO()):
            rc = cli.main(["--root", str(self.root), "account", "repos", "--name", "bob", "--repos", "repo-acme-alpha"])
        self.assertEqual(rc, 0)
        self.assertEqual(accounts.allowed_repos_for(self.root, "bob"), {"repo-acme-alpha"})

        srv = self._start_multi()
        port = srv.server_address[1]
        bob_cookie, _bob_csrf = _login(port, "bob", self.bob_pw)
        alice_cookie, _alice_csrf = _login(port, "alice", self.alice_pw)

        # Bob's snapshot sees ONLY repo-acme-alpha and its linked docs/contribs; never Beta or unlinked private doc.
        st, _, raw = _req(port, "GET", "/api/snapshot", headers={"Cookie": bob_cookie})
        self.assertEqual(st, 200)
        snap = json.loads(raw)
        self.assertEqual([r["id"] for r in snap["repos"]], ["repo-acme-alpha"])
        doc_titles = [d["title"] for d in snap["documents"]]
        self.assertIn("Alpha Design", doc_titles)
        self.assertNotIn("Beta Secret Plan", doc_titles)
        self.assertNotIn("Global Private Strategy", doc_titles)
        self.assertEqual([c["title"] for c in snap["contributions"]], ["Alpha issue"])

        # Direct object_detail & wiki access to Beta -> 403 for Bob, 200 for Alice.
        st, _, _ = _req(port, "GET", "/api/object?type=document&id=document-beta-secret-plan",
                        headers={"Cookie": bob_cookie})
        self.assertEqual(st, 403)
        st, _, _ = _req(port, "GET", "/api/wiki?repo=repo-acme-beta", headers={"Cookie": bob_cookie})
        self.assertEqual(st, 403)
        st, _, _ = _req(port, "GET", "/api/wiki?repo=repo-acme-alpha", headers={"Cookie": bob_cookie})
        self.assertEqual(st, 200)
        st, _, _ = _req(port, "GET", "/api/object?type=document&id=document-beta-secret-plan",
                        headers={"Cookie": alice_cookie})
        self.assertEqual(st, 200)

        # Search for "secret" returns nothing for Bob, hits Beta Secret Plan for Alice.
        st, _, raw = _req(port, "GET", "/api/search?q=secret", headers={"Cookie": bob_cookie})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw), [])
        st, _, raw = _req(port, "GET", "/api/search?q=secret", headers={"Cookie": alice_cookie})
        self.assertEqual(st, 200)
        self.assertTrue(any(h["id"] == "document-beta-secret-plan" for h in json.loads(raw)))

    def test_audit_log_records_shared_mutations_and_cli_api_parity(self) -> None:
        srv = self._start_multi()
        port = srv.server_address[1]
        alice_cookie, alice_csrf = _login(port, "alice", self.alice_pw)
        bob_cookie, bob_csrf = _login(port, "bob", self.bob_pw)

        st, _, _ = _req(
            port, "POST", "/api/capture", {"title": "Audited note"},
            headers={"Cookie": bob_cookie, "X-Ctx-Token": bob_csrf},
        )
        self.assertEqual(st, 200)

        # Editor cannot read /api/audit (403); admin reads full log (200).
        st, _, _ = _req(port, "GET", "/api/audit", headers={"Cookie": bob_cookie})
        self.assertEqual(st, 403)
        st, _, raw = _req(port, "GET", "/api/audit?limit=20", headers={"Cookie": alice_cookie})
        self.assertEqual(st, 200)
        entries = json.loads(raw)["entries"]
        self.assertTrue(any(e["path"] == "/api/capture" and e["account"] == "bob" and e["status"] == 200 for e in entries))
        # Passwords must never appear in audit.jsonl.
        audit_text = audit.audit_path(self.root).read_text(encoding="utf-8")
        self.assertNotIn(self.alice_pw, audit_text)
        self.assertNotIn(self.bob_pw, audit_text)

        # CLI parity: stead audit list --json
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "audit", "list", "--account", "bob", "--json"])
        self.assertEqual(rc, 0)
        cli_rows = json.loads(buf.getvalue())
        self.assertTrue(any(r["path"] == "/api/capture" for r in cli_rows))

    def test_get_and_per_account_rate_limiting(self) -> None:
        srv = self._start_multi(limits={"auth": (20, 60.0), "write": (20, 60.0), "read": (2, 60.0)})
        port = srv.server_address[1]
        alice_cookie, _ = _login(port, "alice", self.alice_pw)

        st1, _, _ = _req(port, "GET", "/api/snapshot", headers={"Cookie": alice_cookie})
        st2, _, _ = _req(port, "GET", "/api/snapshot", headers={"Cookie": alice_cookie})
        st3, hdrs3, _ = _req(port, "GET", "/api/snapshot", headers={"Cookie": alice_cookie})
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertEqual(st3, 429)
        self.assertIn("Retry-After", hdrs3)

    def test_optimistic_concurrency_returns_409_and_rmw_locks_preserve_concurrent_writes(self) -> None:
        detail = ui.object_detail(self.root, "document", "document-alpha-design")
        sha1 = detail["content_sha"]
        self.assertTrue(sha1)

        # First edit succeeds with matching content_sha.
        res1 = ui.save_body(
            self.root, "document", "document-alpha-design", "Updated v1\n",
            expected_sha=sha1,
        )
        self.assertTrue(res1["ok"])
        self.assertNotEqual(res1["content_sha"], sha1)

        # Second edit with stale content_sha fails with 409 Conflict!
        st, raw, _ct = ui.dispatch(
            self.root, "POST", "/api/object/body", {},
            {"type": "document", "id": "document-alpha-design", "body": "Stale overwrite", "expected_sha": sha1},
            token_ok=True,
        )
        self.assertEqual(st, 409, raw)

        # Stale expected_updated also returns 409 Conflict.
        st2, raw2, _ct2 = ui.dispatch(
            self.root, "POST", "/api/title", {},
            {"type": "document", "id": "document-alpha-design", "title": "Conflict", "expected_updated": "1999-01-01"},
            token_ok=True,
        )
        self.assertEqual(st2, 409, raw2)

        # Concurrent stead.json config RMW updates do not corrupt JSON under file lock.
        errors: list[Exception] = []

        def _worker(idx: int) -> None:
            try:
                config.save_actor(self.root, f"actor-{idx}")
                config.save_ui_mode(self.root, "advanced" if idx % 2 else "simplified")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        raw_cfg = config.read_raw(self.root)
        self.assertIn(raw_cfg["ui"]["mode"], ("simplified", "advanced"))


if __name__ == "__main__":
    unittest.main()
