"""Phase 18A tests: MCP resources, opt-in inbox/task write tools, IDE config generator & self-test."""

from __future__ import annotations

import io
import json
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import cli, commands, db, inbox_import, mcp_server, objects, ui, ui_server
from tests.test_ctx import make_root


class Phase18AMcpResourcesConfigWritesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)

        cli.cmd_repo_add(self.root, "Core App", url="https://github.com/acme/core")
        # Mark a second repo private to verify public_only resource filtering.
        cli.cmd_repo_add(self.root, "Secret Infra", url="https://github.com/acme/secret")
        sec_path, sec_meta, sec_body = objects.find(self.root, "repo", "repo-acme-secret")
        sec_meta["visibility"] = "private"
        objects.write_object(self.root, "repo", sec_path, sec_meta, sec_body)

        ui.create_object(self.root, {
            "type": "project",
            "title": "Core Platform",
            "body": "Private internal roadmap notes for Core Platform.",
        })
        # Link repo-acme-core -> project-core-platform
        core_path, core_meta, _core_body = objects.find(self.root, "repo", "repo-acme-core")
        core_meta["project"] = "project-core-platform"
        objects.write_object(self.root, "repo", core_path, core_meta, "# Core App\n\nPublic repository overview.\n")

        ui.create_object(self.root, {
            "type": "document",
            "title": "Private Storage ADR",
            "project": "project-core-platform",
            "tags": ["decision"],
            "body": "Internal database choice rationale.",
        })
        ui.create_object(self.root, {
            "type": "document",
            "title": "Public API Versioning ADR",
            "project": "project-core-platform",
            "tags": ["decision"],
            "visibility": "public",
            "body": "Public v2 endpoint compatibility commitment.",
        })
        ui.create_contribution(self.root, {
            "title": "Add streaming export",
            "repo": "repo-acme-core",
            "kind": "issue",
            "number": 12,
            "description": "Support chunked NDJSON export.",
            "criteria": "Streams rows\nHandles disconnect",
        })
        commands.cmd_task_add(self.root, "Wire MCP resources", "project-core-platform", "to-do")
        db.init_db(self.root)

    def test_capabilities_and_resources_list_read_and_public_only(self) -> None:
        init_reply = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {},
        })
        caps = init_reply["result"]["capabilities"]
        self.assertIn("tools", caps)
        self.assertIn("resources", caps)

        # Full mode lists both repos + wiki homes
        res_all = mcp_server.list_resources(self.root)
        uris_all = {r["uri"] for r in res_all}
        self.assertIn("stead://repos", uris_all)
        self.assertIn("stead://repo/repo-acme-core", uris_all)
        self.assertIn("stead://repo/repo-acme-secret", uris_all)
        self.assertIn("stead://wiki/repo-acme-core/home", uris_all)
        self.assertIn("stead://wiki/repo-acme-secret/home", uris_all)

        # public_only hides private repos
        rpc_list = mcp_server.handle_rpc(
            self.root, {"jsonrpc": "2.0", "id": 2, "method": "resources/list"}, public_only=True,
        )
        uris_pub = {r["uri"] for r in rpc_list["result"]["resources"]}
        self.assertIn("stead://repos", uris_pub)
        self.assertIn("stead://repo/repo-acme-core", uris_pub)
        self.assertIn("stead://wiki/repo-acme-core/home", uris_pub)
        self.assertNotIn("stead://repo/repo-acme-secret", uris_pub)
        self.assertNotIn("stead://wiki/repo-acme-secret/home", uris_pub)

        # Read stead://repos
        repos_item = mcp_server.read_resource(self.root, "stead://repos", public_only=True)
        self.assertEqual(repos_item["mimeType"], "application/json")
        repos_json = json.loads(repos_item["text"])
        self.assertEqual(repos_json["count"], 1)
        self.assertEqual(repos_json["repos"][0]["id"], "repo-acme-core")

        # Read stead://repo/<id>
        repo_item = mcp_server.read_resource(self.root, "stead://repo/repo-acme-core")
        self.assertEqual(repo_item["mimeType"], "text/markdown")
        self.assertIn("Public repository overview.", repo_item["text"])
        with self.assertRaises(PermissionError):
            mcp_server.read_resource(self.root, "stead://repo/repo-acme-secret", public_only=True)

        # Read wiki home & child pages
        home_full = mcp_server.read_resource(self.root, "stead://wiki/repo-acme-core/home")
        self.assertIn("Core App", home_full["text"])
        self.assertIn("Private Storage ADR", home_full["text"])

        home_pub = mcp_server.read_resource(self.root, "stead://wiki/repo-acme-core/home", public_only=True)
        self.assertIn("Public repository overview.", home_pub["text"])
        self.assertNotIn("Private Storage ADR", home_pub["text"])
        self.assertIn("Public API Versioning ADR", home_pub["text"])

        # Public spec & public ADR succeed under public_only
        spec_page = mcp_server.read_resource(
            self.root, "stead://wiki/repo-acme-core/specs/contribution-acme-core-issue-12", public_only=True,
        )
        self.assertIn("chunked NDJSON export", spec_page["text"])
        pub_adr = mcp_server.read_resource(
            self.root, "stead://wiki/repo-acme-core/decisions/document-public-api-versioning-adr",
            public_only=True,
        )
        self.assertIn("Public v2 endpoint", pub_adr["text"])

        # Private wiki pages/docs raise PermissionError in public_only mode
        for private_uri in (
            "stead://wiki/repo-acme-core/decisions/document-private-storage-adr",
            "stead://wiki/repo-acme-core/tasks/task-wire-mcp-resources",
            "stead://wiki/repo-acme-core/tasks",
            "stead://wiki/repo-acme-core/overview",
            "stead://wiki/repo-acme-secret/home",
        ):
            with self.subTest(uri=private_uri), self.assertRaises(PermissionError):
                mcp_server.read_resource(self.root, private_uri, public_only=True)

        # RPC resources/read wraps valid content and returns JSON-RPC error on blocked/missing
        ok_rpc = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 3, "method": "resources/read",
            "params": {"uri": "stead://wiki/repo-acme-core/decisions/document-private-storage-adr"},
        })
        self.assertIn("Internal database choice rationale.", ok_rpc["result"]["contents"][0]["text"])

        err_rpc = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 4, "method": "resources/read",
            "params": {"uri": "stead://wiki/repo-acme-core/decisions/document-private-storage-adr"},
        }, public_only=True)
        self.assertIn("error", err_rpc)

    def test_write_tools_require_allow_writes_and_respect_public_only(self) -> None:
        # Default read-only excludes write tools from tools/list and refuses calls
        ro_tools = mcp_server.handle_rpc(self.root, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        ro_names = {t["name"] for t in ro_tools["result"]["tools"]}
        self.assertFalse(ro_names & mcp_server.WRITE_TOOL_NAMES)

        for tool_name, tool_args in (
            ("inbox_capture", {"title": "Idea", "body": "Test"}),
            ("propose_decision", {"title": "Use SQLite", "summary": "Zero external DB."}),
            ("task_set_status", {"id": "task-wire-mcp-resources", "status": "doing"}),
        ):
            with self.assertRaisesRegex(PermissionError, "write tools require --allow-writes"):
                mcp_server.call_tool(self.root, tool_name, tool_args)
            rpc_err = mcp_server.handle_rpc(self.root, {
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": tool_name, "arguments": tool_args},
            })
            self.assertTrue(rpc_err["result"]["isError"])
            self.assertIn("--allow-writes", rpc_err["result"]["content"][0]["text"])

        # Even with allow_writes=True, public_only=True refuses write tools
        with self.assertRaises(PermissionError):
            mcp_server.call_tool(
                self.root, "inbox_capture", {"title": "Blocked"}, public_only=True, allow_writes=True,
            )

    def test_write_tools_when_allowed(self) -> None:
        rw_tools = mcp_server.handle_rpc(
            self.root, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, allow_writes=True,
        )
        rw_names = {t["name"] for t in rw_tools["result"]["tools"]}
        self.assertTrue(mcp_server.WRITE_TOOL_NAMES.issubset(rw_names))

        # 1. inbox_capture writes to inbox/ only
        docs_before = set((self.root / "context" / "documents").glob("*.md"))
        cap = mcp_server.call_tool(
            self.root,
            "inbox_capture",
            {"title": "Investigate cache TTL", "body": "Check stale index edge case.", "kind": "bug"},
            allow_writes=True,
        )
        self.assertTrue(cap["ok"])
        self.assertTrue(cap["path"].startswith("inbox/"))
        self.assertTrue((self.root / cap["path"]).is_file())
        self.assertEqual(set((self.root / "context" / "documents").glob("*.md")), docs_before)

        # 2. propose_decision writes structured proposal into inbox/ (never context/documents/)
        prop = mcp_server.call_tool(
            self.root,
            "propose_decision",
            {
                "title": "Adopt NDJSON framing",
                "summary": "Keep streaming responses line-delimited.",
                "repo": "repo-acme-core",
                "project": "project-core-platform",
            },
            allow_writes=True,
        )
        self.assertTrue(prop["ok"])
        self.assertTrue(prop["path"].startswith("inbox/propose-decision-"))
        prop_text = (self.root / prop["path"]).read_text(encoding="utf-8")
        self.assertIn("Adopt NDJSON framing", prop_text)
        self.assertIn("repo-acme-core", prop_text)
        self.assertEqual(set((self.root / "context" / "documents").glob("*.md")), docs_before)
        status, rows = inbox_import.list_notes(self.root)
        self.assertEqual(status, "ok")
        self.assertTrue(any(r["kind"] == "decision" and r["name"] == prop["name"] for r in rows))

        # 3. task_set_status updates markdown AND SQLite state.db
        res = mcp_server.call_tool(
            self.root,
            "task_set_status",
            {"id": "task-wire-mcp-resources", "status": "doing"},
            allow_writes=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "doing")
        _p, tmeta, _b = objects.find(self.root, "task", "task-wire-mcp-resources")
        self.assertEqual(tmeta["status"], "doing")
        conn = db.connect(self.root)
        try:
            row = conn.execute(
                "SELECT status FROM tasks WHERE id = 'task-wire-mcp-resources'"
            ).fetchone()
            self.assertEqual(row["status"], "doing")
        finally:
            conn.close()

    def test_generate_client_config_and_self_test(self) -> None:
        for client in ("claude-code", "cursor", "windsurf", "antigravity"):
            cfg = mcp_server.generate_client_config(
                self.root, client, public_only=True, allow_writes=False,
            )
            self.assertEqual(cfg["format"], "json")
            self.assertIn("--public-only", cfg["args"])
            self.assertNotIn("--allow-writes", cfg["args"])
            parsed = json.loads(cfg["snippet"])
            self.assertTrue(bool(cfg["command"]))
            self.assertEqual(parsed["mcpServers"]["stead"]["command"], cfg["command"])
            self.assertEqual(parsed["mcpServers"]["stead"]["args"], cfg["args"])

        self.assertEqual(
            mcp_server.generate_client_config(
                self.root, "claude-code", python_cmd="python"
            )["command"],
            "python",
        )

        codex_cfg = mcp_server.generate_client_config(
            self.root, "codex", public_only=False, allow_writes=True,
        )
        self.assertEqual(codex_cfg["format"], "toml")
        self.assertIn("[mcp_servers.stead]", codex_cfg["snippet"])
        parsed_toml = tomllib.loads(codex_cfg["snippet"])
        self.assertEqual(parsed_toml["mcp_servers"]["stead"]["args"], codex_cfg["args"])
        self.assertIn("--allow-writes", codex_cfg["args"])

        with self.assertRaises(ValueError):
            mcp_server.generate_client_config(self.root, "unknown-ide")

        ro_check = mcp_server.run_self_test(self.root)
        self.assertTrue(ro_check["ok"])
        self.assertEqual(ro_check["protocol_version"], mcp_server.PROTOCOL_VERSION)
        self.assertEqual(ro_check["tool_count"], 7)
        self.assertGreaterEqual(ro_check["resource_count"], 5)
        self.assertFalse(ro_check["allow_writes"])

        rw_check = mcp_server.run_self_test(self.root, public_only=True, allow_writes=True)
        self.assertTrue(rw_check["ok"])
        self.assertEqual(rw_check["tool_count"], 10)
        self.assertTrue(rw_check["public_only"])
        self.assertTrue(rw_check["allow_writes"])
        self.assertEqual(rw_check["resource_count"], 3)

    def test_cli_backward_compatibility_and_subcommands(self) -> None:
        with patch("ctx.mcp_server.serve_stdio", return_value=0) as mock_serve:
            rc = cli.main(["--root", str(self.root), "mcp"])
            self.assertEqual(rc, 0)
            mock_serve.assert_called_once_with(self.root.resolve(), public_only=False, allow_writes=False)

        with patch("ctx.mcp_server.serve_stdio", return_value=0) as mock_serve:
            rc = cli.main(["--root", str(self.root), "mcp", "--public-only"])
            self.assertEqual(rc, 0)
            mock_serve.assert_called_once_with(self.root.resolve(), public_only=True, allow_writes=False)

        with patch("ctx.mcp_server.serve_stdio", return_value=0) as mock_serve:
            rc = cli.main(["--root", str(self.root), "mcp", "serve", "--allow-writes"])
            self.assertEqual(rc, 0)
            mock_serve.assert_called_once_with(self.root.resolve(), public_only=False, allow_writes=True)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(self.root), "mcp", "--public-only",
                "config", "--client", "codex", "--allow-writes", "--json",
            ])
        self.assertEqual(rc, 0)
        cfg = json.loads(buf.getvalue())
        self.assertEqual(cfg["client"], "codex")
        self.assertEqual(cfg["format"], "toml")
        self.assertIn("--public-only", cfg["args"])
        self.assertIn("--allow-writes", cfg["args"])

        buf_chk = io.StringIO()
        with redirect_stdout(buf_chk):
            rc = cli.main(["--root", str(self.root), "mcp", "check", "--allow-writes", "--json"])
        self.assertEqual(rc, 0)
        chk = json.loads(buf_chk.getvalue())
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["tool_count"], 10)

    def test_cockpit_api_routes_and_rbac(self) -> None:
        st, raw, _ct = ui.dispatch(
            self.root, "GET", "/api/mcp/config",
            {"client": "cursor", "public_only": "1", "allow_writes": "1"},
            None, token_ok=True,
        )
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["client"], "cursor")
        self.assertIn("--public-only", data["args"])
        self.assertIn("--allow-writes", data["args"])

        st2, raw2, _ct2 = ui.dispatch(
            self.root, "POST", "/api/mcp/check",
            {}, {"public_only": True, "allow_writes": True}, token_ok=True,
        )
        self.assertEqual(st2, 200)
        chk = json.loads(raw2)
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["tool_count"], 10)

        self.assertIsNotNone(ui_server.check_permission("viewer", "POST", "/api/mcp/check"))
        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/mcp/check"))
        self.assertIsNone(ui_server.check_permission("admin", "POST", "/api/mcp/check"))

        html = ui.render_page()
        for needle in (
            'id="mcp-client"',
            'id="mcp-public-only"',
            'id="mcp-allow-writes"',
            "data-mcp-config",
            "data-mcp-copy",
            "data-mcp-check",
        ):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()
