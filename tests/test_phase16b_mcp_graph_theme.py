"""Phase 16B tests: built-in stdlib MCP server, cross-repo graph, federated queries & light theme."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, config, db, frontmatter, graph, mcp_server, objects, ui
from tests.test_ctx import make_root


class Phase16BMcpGraphThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        cli.cmd_repo_add(self.root, "Frontend App", url="https://github.com/acme/frontend")
        cli.cmd_repo_add(self.root, "Backend API", url="https://github.com/acme/backend")

        # Create a shared project + cross-repo documents + contributions
        ui.create_object(self.root, {"type": "project", "title": "Platform Auth"})
        ui.create_object(self.root, {
            "type": "document",
            "title": "API Token Contract",
            "project": "project-platform-auth",
            "repo": "repo-acme-backend",
            "body": "Shared JWT contract between frontend and backend services.",
        })
        ui.create_object(self.root, {
            "type": "document",
            "title": "Frontend Login Flow",
            "project": "project-platform-auth",
            "repo": "repo-acme-frontend",
            "body": "Consumes API Token Contract for OAuth login.",
        })
        # Link Frontend Login Flow -> API Token Contract via frontmatter `related:`
        p, meta, body = objects.find(self.root, "document", "document-frontend-login-flow")
        meta["related"] = ["document-api-token-contract"]
        objects.write_object(self.root, "document", p, meta, body)

        ui.create_contribution(self.root, {
            "title": "Add token refresh endpoint",
            "repo": "repo-acme-backend",
            "kind": "issue",
            "number": 42,
            "description": "Implement refresh endpoint for API Token Contract.",
            "criteria": "Returns fresh token\nTests pass",
        })
        # Also mark one doc public for --public-only verification
        p2, meta2, body2 = objects.find(self.root, "document", "document-api-token-contract")
        self.assertIsNotNone(p2)
        self.assertEqual(meta2["repo"], "repo-acme-backend")
        self.assertIn("JWT", body2)
        # Ensure frontmatter module works cleanly
        self.assertTrue(frontmatter.dumps(meta2, body2))

    def test_mcp_stdio_jsonl_and_content_length_protocols(self) -> None:
        # 1. Newline-delimited JSON-RPC stdio round-trip
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "context_search", "arguments": {"query": "Token", "repos": ["repo-acme-backend", "repo-acme-frontend"]}},
            },
            {
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "context_bundle", "arguments": {"contribution": "contribution-acme-backend-issue-42"}},
            },
            {
                "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                "params": {"name": "context_timeline", "arguments": {"repos": ["repo-acme-backend", "repo-acme-frontend"], "limit": 10}},
            },
            {
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "context_read", "arguments": {"id": "document-api-token-contract", "type": "document"}},
            },
            {
                "jsonrpc": "2.0", "id": 8, "method": "tools/call",
                "params": {"name": "context_graph", "arguments": {"id": "document-frontend-login-flow", "depth": 2}},
            },
            {
                "jsonrpc": "2.0", "id": 9, "method": "tools/call",
                "params": {"name": "status", "arguments": {"project": "project-platform-auth"}},
            },
            {
                "jsonrpc": "2.0", "id": 10, "method": "tools/call",
                "params": {"name": "doctor", "arguments": {}},
            },
        ]
        stdin_buf = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
        stdout_buf = io.BytesIO()
        rc = mcp_server.serve_stdio(self.root, stdin=stdin_buf, stdout=stdout_buf)
        self.assertEqual(rc, 0)

        replies = [json.loads(line) for line in stdout_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
        # 10 requests with IDs + 1 notification (no reply) = 10 replies
        self.assertEqual(len(replies), 10)
        by_id = {r["id"]: r for r in replies}
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "stead")
        tool_names = {t["name"] for t in by_id[3]["result"]["tools"]}
        self.assertLessEqual({"context_search", "context_bundle", "context_timeline", "context_read", "context_graph", "status", "doctor"}, tool_names)
        self.assertGreaterEqual(by_id[4]["result"]["structuredContent"]["count"], 2)
        self.assertIn("markdown", by_id[5]["result"]["structuredContent"])
        self.assertGreaterEqual(by_id[6]["result"]["structuredContent"]["count"], 2)
        self.assertIn("JWT", by_id[7]["result"]["structuredContent"]["body"])
        self.assertTrue(by_id[8]["result"]["structuredContent"]["cross_repo"])
        self.assertEqual(by_id[9]["result"]["structuredContent"]["id"], "project-platform-auth")
        self.assertEqual(by_id[10]["result"]["structuredContent"]["errors"], [])
        self.assertGreaterEqual(by_id[10]["result"]["structuredContent"]["checked"], 1)

        # 2. Content-Length framed JSON-RPC & --public-only enforcement
        req_payload = json.dumps({
            "jsonrpc": "2.0", "id": 99, "method": "tools/call",
            "params": {"name": "context_read", "arguments": {"id": "document-api-token-contract", "type": "document"}},
        }).encode("utf-8")
        framed_in = io.BytesIO(f"Content-Length: {len(req_payload)}\r\n\r\n".encode("ascii") + req_payload)
        framed_out = io.BytesIO()
        mcp_server.serve_stdio(self.root, public_only=True, stdin=framed_in, stdout=framed_out)
        raw_out = framed_out.getvalue().decode("utf-8")
        self.assertTrue(raw_out.startswith("Content-Length: "))
        parsed_pub = json.loads(raw_out.split("\r\n\r\n", 1)[1])
        self.assertTrue(parsed_pub["result"]["isError"])
        self.assertIn("public-only", parsed_pub["result"]["content"][0]["text"])

        # Path traversal outside context/ must be refused
        trav = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 100, "method": "tools/call",
            "params": {"name": "context_read", "arguments": {"path": "../stead.json"}},
        })
        self.assertTrue(trav["result"]["isError"])

    def test_cross_repo_graph_and_federated_search_timeline_cli_and_api(self) -> None:
        g = graph.traverse_relations(self.root, "document-frontend-login-flow", depth=2)
        self.assertTrue(g["cross_repo"])
        self.assertEqual(g["repos_spanned"], ["repo-acme-backend", "repo-acme-frontend"])
        node_ids = {n["id"] for n in g["nodes"]}
        self.assertIn("document-api-token-contract", node_ids)
        self.assertIn("project-platform-auth", node_ids)

        # CLI parity: stead context graph / search --repos / timeline --repos
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "context", "graph", "document-frontend-login-flow", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["cross_repo"])

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc = cli.main(["--root", str(self.root), "context", "search", "Token",
                           "--repos", "repo-acme-frontend,repo-acme-backend", "--json"])
        self.assertEqual(rc, 0)
        hits = json.loads(buf2.getvalue())
        self.assertGreaterEqual(len(hits), 2)

        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc = cli.main(["--root", str(self.root), "context", "timeline",
                           "--repos", "repo-acme-frontend,repo-acme-backend", "--json"])
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(len(json.loads(buf3.getvalue())), 2)

        # API parity: GET /api/context/graph & ACL scoping
        st, raw, _ct = ui.dispatch(
            self.root, "GET", "/api/context/graph",
            {"id": "document-frontend-login-flow", "depth": "2"}, None, token_ok=True,
        )
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["cross_repo"])

        # ACL-restricted user scoped only to frontend cannot see backend repo nodes in graph!
        st2, raw2, _ct2 = ui.dispatch(
            self.root, "GET", "/api/context/graph",
            {"id": "document-frontend-login-flow", "depth": "2"}, None,
            token_ok=True, allowed_repos={"repo-acme-frontend"},
        )
        self.assertEqual(st2, 200)
        scoped = json.loads(raw2)
        self.assertFalse(scoped["cross_repo"])
        self.assertNotIn("document-api-token-contract", {n["id"] for n in scoped["nodes"]})

    def test_light_theme_cli_api_and_css_parity(self) -> None:
        self.assertEqual(config.ui_theme(self.root), "system")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "settings", "theme", "--mode", "light"])
        self.assertEqual(rc, 0)
        self.assertEqual(config.ui_theme(self.root), "light")

        st, raw, _ct = ui.dispatch(
            self.root, "POST", "/api/settings/theme", {}, {"theme": "dark"}, token_ok=True,
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["theme"], "dark")
        self.assertEqual(ui.snapshot(self.root)["ui_theme"], "dark")

        html = ui.render_page()
        self.assertIn("prefers-color-scheme: light", html)
        self.assertIn('[data-theme="light"]', html)
        self.assertIn("data-ui-theme", html)


if __name__ == "__main__":
    unittest.main()
