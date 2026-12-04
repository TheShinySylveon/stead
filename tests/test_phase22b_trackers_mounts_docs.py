"""Phase 22B tests: read-only Linear/Jira TrackerAdapter, peer .stead/ mounts & CLI/Cockpit parity."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import autonomy, cli, db, doctor, federation, frontmatter, graph, objects, tracker, ui
from tests.test_ctx import make_root


class Phase22BTrackersMountsDocsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        cli.cmd_repo_add(self.root, "Core Service", kind="own", url="https://github.com/acme/core")

    def test_linear_adapter_syncs_and_preserves_approved_spec_and_passes_doctor(self) -> None:
        autonomy.set_repo(
            self.root,
            "repo-acme-core",
            extra={"tracker": "linear", "tracker_project": "ENG"},
        )
        seen_calls: list[tuple[str, str, dict, dict]] = []

        def fake_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            payload = json.loads(body.decode("utf-8")) if body else {}
            seen_calls.append((method, url, headers, payload))
            return {
                "data": {
                    "issues": {
                        "nodes": [
                            {
                                "identifier": "ENG-42",
                                "number": 42,
                                "title": "Support offline cache",
                                "description": "Cache tracker metadata cleanly.",
                                "url": "https://linear.app/acme/issue/ENG-42/support-offline-cache",
                                "state": {"name": "In Progress", "type": "started"},
                            }
                        ]
                    }
                }
            }

        with patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "lin_api_test_secret"}, clear=False):
            res = tracker.sync_tracker(self.root, "repo-acme-core", transport=fake_transport)

        self.assertEqual(res["fetched"], 1)
        self.assertEqual(res["new"], 1)
        self.assertEqual(len(seen_calls), 1)
        method, url, headers, payload = seen_calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, tracker.LINEAR_DEFAULT_URL)
        self.assertEqual(headers["Authorization"], "lin_api_test_secret")
        self.assertEqual(payload["variables"]["teamKey"], "ENG")

        cpath = self.root / "context/contributions/contribution-acme-core-linear-eng-42.md"
        self.assertTrue(cpath.is_file())
        meta, body = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        self.assertEqual(meta["external_tracker"], "linear")
        self.assertEqual(meta["external_key"], "ENG-42")
        self.assertEqual(int(meta["number"]), 42)
        self.assertEqual(meta["kind"], "issue")
        self.assertEqual(meta["visibility"], "private")
        self.assertNotIn("lin_api_test_secret", cpath.read_text(encoding="utf-8"))

        # Doctor and init must pass cleanly
        rep = doctor.run(self.root)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["warnings"], [])
        db.init_db(self.root)
        conn = db.connect(self.root)
        try:
            row = conn.execute(
                "SELECT number, state, repo FROM contributions WHERE id = ?",
                ("contribution-acme-core-linear-eng-42",),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["number"], 42)
        finally:
            conn.close()

        # Simulate user approving spec & editing local fields; re-sync must preserve them!
        approved_body = (
            "# Support offline cache\n\n"
            "Detailed authored spec description exceeding twenty five words so it is clean.\n\n"
            "## Acceptance criteria\n\n- [ ] Offline cache works\n\n## Plan\n\n1. Add cache.\n"
        )
        from ctx import spec as spec_mod
        sha = spec_mod.body_hash(approved_body, "pytest -q")
        meta.update({
            "role": "assignee",
            "method": "builtin",
            "profile": "micro",
            "tags": ["stead-build"],
            "acceptance": "pytest -q",
            "spec_sha": sha,
            "spec_approved": "2026-12-01",
            "created": "2026-11-01",
        })
        objects.write_object(self.root, "contribution", cpath, meta, approved_body)

        def updated_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            return {
                "data": {
                    "issues": {
                        "nodes": [
                            {
                                "identifier": "ENG-42",
                                "number": 42,
                                "title": "Support offline cache v2",
                                "description": "Remote changed description should NOT clobber approved spec.",
                                "url": "https://linear.app/acme/issue/ENG-42/support-offline-cache",
                                "state": {"name": "Todo", "type": "unstarted"},
                            }
                        ]
                    }
                }
            }

        with patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "lin_api_test_secret"}, clear=False):
            res2 = tracker.sync_tracker(self.root, "repo-acme-core", transport=updated_transport)
        self.assertEqual(res2["updated"], 1)
        meta2, body2 = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        self.assertEqual(meta2["title"], "Support offline cache v2")
        self.assertEqual(meta2["spec_sha"], sha)
        self.assertEqual(meta2["role"], "assignee")
        self.assertEqual(meta2["method"], "builtin")
        self.assertEqual(meta2["profile"], "micro")
        self.assertEqual(meta2["created"], "2026-11-01")
        self.assertEqual(body2.strip(), approved_body.strip())
        self.assertEqual(spec_mod.body_hash(body2, "pytest -q"), sha)

    def test_jira_adapter_parses_adf_and_rest_search(self) -> None:
        cli.cmd_repo_add(self.root, "OSS Tool", kind="oss", url="https://github.com/oss/tool")
        autonomy.set_repo(
            self.root,
            "repo-oss-tool",
            extra={
                "tracker": "jira",
                "tracker_url": "https://acme.atlassian.net/",
                "tracker_project": "ENG",
            },
        )
        seen: list[tuple[str, str, dict]] = []

        def fake_jira(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            seen.append((method, url, headers))
            return {
                "issues": [
                    {
                        "key": "ENG-42",
                        "self": "https://acme.atlassian.net/rest/api/3/issue/10042",
                        "fields": {
                            "summary": "Fix Jira ADF parser",
                            "description": {
                                "type": "doc",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "Extract ADF text safely."}],
                                    }
                                ],
                            },
                            "status": {"name": "Open", "statusCategory": {"key": "new"}},
                        },
                    }
                ]
            }

        with patch.dict(
            os.environ,
            {"STEAD_JIRA_TOKEN": "jira-secret-tok", "STEAD_JIRA_EMAIL": "dev@acme.example"},
            clear=False,
        ):
            res = tracker.sync_tracker(self.root, "repo-oss-tool", transport=fake_jira)

        self.assertEqual(res["fetched"], 1)
        self.assertEqual(seen[0][0], "GET")
        self.assertIn("https://acme.atlassian.net/rest/api/3/search?", seen[0][1])
        self.assertTrue(seen[0][2]["Authorization"].startswith("Basic "))

        cpath = self.root / "context/contributions/contribution-oss-tool-jira-eng-42.md"
        self.assertTrue(cpath.is_file())
        meta, body = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        self.assertEqual(meta["external_tracker"], "jira")
        self.assertEqual(meta["external_key"], "ENG-42")
        self.assertEqual(int(meta["number"]), 42)
        self.assertEqual(meta["visibility"], "public")
        self.assertEqual(meta["url"], "https://acme.atlassian.net/browse/ENG-42")
        self.assertIn("Extract ADF text safely.", body)

        rep = doctor.run(self.root)
        self.assertEqual(rep["errors"], [])

    def test_tracker_ssrf_and_scheme_guards(self) -> None:
        for bad in (
            "http://169.254.169.254/latest/meta-data",
            "https://169.254.169.254/graphql",
            "http://127.0.0.1:8080/graphql",
            "https://127.0.0.1/rest/api/3/search",
            "https://localhost/graphql",
            "http://acme.atlassian.net",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(tracker.TrackerError):
                    tracker.validate_tracker_url(bad)
                with self.assertRaises(autonomy.AutonomyError):
                    autonomy.set_repo(self.root, "repo-acme-core", extra={"tracker_url": bad})
                with self.assertRaises(ui.UiError):
                    ui.set_repo(self.root, "repo-acme-core", {"tracker_url": bad})

        with patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "k"}, clear=False):
            with self.assertRaises(tracker.TrackerError):
                tracker.LinearTrackerAdapter().fetch_issues(
                    project="ENG", url="http://169.254.169.254/graphql"
                )

    def test_peer_mounts_auto_discovery_symlink_guard_and_global_queries(self) -> None:
        peer_root = Path(self._tmp.name) / "peer-checkout"
        peer_stead = peer_root / ".stead"
        (peer_stead / "specs").mkdir(parents=True)
        (peer_stead / "decisions").mkdir(parents=True)
        (peer_stead / "history").mkdir(parents=True)
        # Private parent file that MUST NEVER be exposed
        (peer_root / "secret-notes.md").write_text("TOP SECRET PEER KEY token123", encoding="utf-8")
        (peer_stead / "repo.md").write_text("# Peer Service\n\nProvides federated billing.\n", encoding="utf-8")
        (peer_stead / "specs" / "spec-billing.md").write_text(
            frontmatter.dumps({
                "id": "contribution-peer-issue-9",
                "type": "contribution",
                "title": "Billing webhook verification",
                "updated": "2026-12-01",
            }, "# Billing webhook verification\n\nVerify federated billing HMAC.\n"),
            encoding="utf-8",
        )
        (peer_stead / "history" / "events.jsonl").write_text(
            json.dumps({
                "timestamp": "2026-12-01T10:00:00Z",
                "kind": "build_merged",
                "target": "contribution-peer-issue-9",
                "summary": "Merged federated billing webhook",
                "visibility": "public",
            }) + "\n",
            encoding="utf-8",
        )

        # Auto-discovered mount via repo code_path
        auto_checkout = Path(self._tmp.name) / "auto-checkout"
        (auto_checkout / ".stead").mkdir(parents=True)
        (auto_checkout / ".stead" / "glossary.md").write_text("# Auto Glossary\n\nFederated auto term.\n", encoding="utf-8")
        autonomy.set_repo(self.root, "repo-acme-core", code_path=str(auto_checkout))

        # Symlink inside peer .stead/ pointing to private parent file must be skipped!
        escaped_link = peer_stead / "decisions" / "leak.md"
        try:
            escaped_link.symlink_to(peer_root / "secret-notes.md")
        except OSError:
            pass  # Windows without Developer Mode may forbid file symlinks; test dir escape below too

        # Mount via CLI
        res = federation.mount_stead(self.root, "repo-peer-billing", peer_root)
        self.assertTrue(res["ok"])
        mounts = federation.list_mounts(self.root)
        by_id = {m["repo"]: m for m in mounts}
        self.assertIn("repo-peer-billing", by_id)
        self.assertFalse(by_id["repo-peer-billing"]["auto"])
        self.assertIn("repo-acme-core", by_id)
        self.assertTrue(by_id["repo-acme-core"]["auto"])

        # Local search without include_mounts does not include peer mount
        local_hits = graph.federated_search(self.root, "federated", include_mounts=False)
        self.assertEqual(local_hits, [])

        # Global search includes both explicit peer mount and auto-discovered mount, never secret-notes.md
        global_hits = graph.federated_search(self.root, "federated", include_mounts=True)
        self.assertGreaterEqual(len(global_hits), 2)
        self.assertTrue(all(h.get("mounted") for h in global_hits))
        self.assertTrue(all(h.get("visibility") == "public" for h in global_hits))
        self.assertEqual(graph.federated_search(self.root, "TOP SECRET PEER KEY", include_mounts=True), [])

        # Global timeline returns peer spec + peer event
        tl = graph.federated_timeline(self.root, include_mounts=True, limit=20)
        titles = {item["title"] for item in tl}
        self.assertIn("Billing webhook verification", titles)
        self.assertIn("Merged federated billing webhook", titles)

        # Unmount removes explicit mount
        self.assertTrue(federation.unmount_stead(self.root, "repo-peer-billing"))
        self.assertNotIn("repo-peer-billing", {m["repo"] for m in federation.list_mounts(self.root)})

        # Symlinked .stead directory itself is refused
        bad_checkout = Path(self._tmp.name) / "bad-checkout"
        bad_checkout.mkdir()
        try:
            (bad_checkout / ".stead").symlink_to(peer_stead, target_is_directory=True)
            with self.assertRaises(federation.FederationError):
                federation.mount_stead(self.root, "repo-evil", bad_checkout)
        except OSError:
            # Windows without Developer Mode may forbid directory symlinks.
            pass

    def test_cli_and_cockpit_api_parity(self) -> None:
        peer_dir = Path(self._tmp.name) / "peer2" / ".stead"
        (peer_dir / "specs").mkdir(parents=True)
        (peer_dir / "specs" / "s1.md").write_text(
            frontmatter.dumps({
                "id": "contribution-peer2-1",
                "type": "contribution",
                "title": "Peer2 quantum telemetry",
                "updated": "2026-12-01",
            }, "# Peer2 quantum telemetry\n\nEmit quantum metrics.\n"),
            encoding="utf-8",
        )

        # CLI mount / mounts / search --global / timeline --global / unmount
        self.assertEqual(
            cli.main(["--root", str(self.root), "context", "mount", "--repo", "repo-peer2", "--path", str(peer_dir)]),
            0,
        )
        with redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(
                cli.main(["--root", str(self.root), "context", "search", "quantum", "--global", "--json"]),
                0,
            )
        search_data = json.loads(buf.getvalue())
        self.assertEqual(len(search_data), 1)
        self.assertEqual(search_data[0]["repo"], "repo-peer2")

        with redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(
                cli.main(["--root", str(self.root), "context", "timeline", "--global", "--json"]),
                0,
            )
        tl_data = json.loads(buf.getvalue())
        self.assertTrue(any(e.get("id") == "contribution-peer2-1" for e in tl_data))

        # Cockpit GET/POST routes + RBAC
        status, raw, _ = ui.dispatch(self.root, "GET", "/api/context/mounts", {}, None, token_ok=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["mounts"][0]["repo"], "repo-peer2")

        status, raw, _ = ui.dispatch(self.root, "GET", "/api/search", {"q": "quantum", "global": "1"}, None, token_ok=True)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)), 1)

        status, raw, _ = ui.dispatch(self.root, "GET", "/api/context/timeline", {"global": "1"}, None, token_ok=True)
        self.assertEqual(status, 200)
        self.assertTrue(any(e.get("mounted") for e in json.loads(raw)))

        # Editor/viewer roles refused on admin-only mount/unmount/tracker routes
        for route in ("/api/sync/tracker", "/api/context/mount", "/api/context/unmount"):
            self.assertIn(route, ui.ADMIN_ONLY_PATHS)
            self.assertIsNotNone(ui.check_permission("editor", "POST", route))
            self.assertIsNotNone(ui.check_permission("viewer", "POST", route))
            self.assertIsNone(ui.check_permission("admin", "POST", route))

        # Cockpit POST /api/context/mount & /api/context/unmount
        status, raw, _ = ui.dispatch(
            self.root, "POST", "/api/context/mount", {},
            {"repo": "repo-peer3", "path": str(peer_dir)}, token_ok=True,
        )
        self.assertEqual(status, 200, raw)
        self.assertTrue(json.loads(raw)["ok"])
        status, raw, _ = ui.dispatch(
            self.root, "POST", "/api/context/unmount", {},
            {"repo": "repo-peer3"}, token_ok=True,
        )
        self.assertEqual(status, 200, raw)
        self.assertTrue(json.loads(raw)["removed"])

        # CLI sync tracker --json & Cockpit POST /api/sync/tracker
        with patch("ctx.tracker._default_transport", return_value={"data": {"issues": {"nodes": []}}}):
            autonomy.set_repo(self.root, "repo-acme-core", extra={"tracker": "linear", "tracker_project": "ENG"})
            with patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "test-key"}, clear=False):
                with redirect_stdout(io.StringIO()) as buf:
                    self.assertEqual(
                        cli.main(["--root", str(self.root), "sync", "tracker", "--repo", "repo-acme-core", "--json"]),
                        0,
                    )
                sync_res = json.loads(buf.getvalue())
                self.assertTrue(sync_res["ok"])
                self.assertEqual(sync_res["repos"], ["repo-acme-core"])

                status, raw, _ = ui.dispatch(
                    self.root, "POST", "/api/sync/tracker", {},
                    {"repo": "repo-acme-core"}, token_ok=True,
                )
                self.assertEqual(status, 200, raw)
                self.assertEqual(json.loads(raw)["repos"], ["repo-acme-core"])

        # Cockpit HTML parity markers
        html = ui.render_page()
        for needle in (
            "data-sync-tracker",
            "/api/sync/tracker",
            'select("tracker",',
            'input("tracker_url",',
            'input("tracker_project",',
            'id="timeline-global"',
            'id="wiki-search-global"',
            'id="mounts-card"',
            "/api/context/mount",
        ):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()
