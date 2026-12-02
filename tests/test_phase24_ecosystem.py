"""Phase 24 tests: CLI executor presets, MCP prompts, Streamable HTTP /mcp, AGENTS/SKILL export."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import agent_exports, cli, db, demo, executor, mcp_server, ui_routes


class ExecutorPresetsTests(unittest.TestCase):
    def test_named_presets_resolve_command_and_keep_containment_gate(self) -> None:
        for preset in ("claude-code", "codex", "gemini-cli", "opencode", "aider"):
            # Refused without sandbox or trust_checks: host
            with self.assertRaises(executor.ExecutorError):
                executor.validate_executor({"executor": preset})

            kind, cmd = executor.validate_executor({
                "executor": preset,
                "trust_checks": "host",
            })
            self.assertEqual(kind, "cli")
            self.assertIn("{prompt_file}", cmd)

        # Explicit executor_command overrides preset
        kind, cmd = executor.validate_executor({
            "executor": "claude-code",
            "executor_command": "custom-agent {prompt_file}",
            "trust_checks": "host",
        })
        self.assertEqual(kind, "cli")
        self.assertEqual(cmd, "custom-agent {prompt_file}")


class McpV2AndAgentExportsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db.init_db(self.root)
        demo.seed_demo(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_mcp_prompts_list_and_get(self) -> None:
        init = mcp_server.handle_rpc(self.root, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIn("prompts", init["result"]["capabilities"])

        plist = mcp_server.handle_rpc(self.root, {"jsonrpc": "2.0", "id": 2, "method": "prompts/list"})
        names = [p["name"] for p in plist["result"]["prompts"]]
        self.assertIn("stead:draft-spec", names)
        self.assertIn("stead:review-branch", names)
        self.assertIn("stead:triage-inbox", names)
        self.assertIn("stead:onboard-repo", names)

        got = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "prompts/get",
            "params": {"name": "stead:draft-spec", "arguments": {"repo": demo.DEMO_REPO_ID, "title": "OAuth"}},
        })
        text = got["result"]["messages"][0]["content"]["text"]
        self.assertIn(demo.DEMO_REPO_ID, text)
        self.assertIn("OAuth", text)

    def test_streamable_http_mcp_endpoint(self) -> None:
        status, body, _ct = ui_routes.dispatch_request(
            self.root,
            "POST",
            "/mcp",
            {},
            {"jsonrpc": "2.0", "id": 7, "method": "prompts/list"},
            token_ok=True,
        )
        self.assertEqual(status, 200)
        parsed = json.loads(body.decode("utf-8"))
        self.assertEqual(parsed["id"], 7)
        self.assertGreaterEqual(len(parsed["result"]["prompts"]), 4)

    def test_agents_md_and_skill_md_exports_api_and_cli(self) -> None:
        agents_text = agent_exports.render_agents_md(self.root, demo.DEMO_REPO_ID)
        self.assertIn("AGENTS.md", agents_text)
        self.assertIn("ADR-001", agents_text)
        self.assertIn("context_search", agents_text)

        skill_text = agent_exports.render_skill_md(self.root, demo.DEMO_REPO_ID)
        self.assertIn("name: stead-context", skill_text)
        self.assertIn("propose_decision", skill_text)

        # HTTP API
        st, body, _ct = ui_routes.dispatch_request(
            self.root, "GET", "/api/mcp/export", {"kind": "agents", "repo": demo.DEMO_REPO_ID}, None, token_ok=True,
        )
        self.assertEqual(st, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["filename"], "AGENTS.md")
        self.assertIn("ADR-001", data["content"])

        # CLI parity
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "mcp", "export", "--kind", "skill", "--repo", demo.DEMO_REPO_ID])
        self.assertEqual(rc, 0)
        self.assertIn("name: stead-context", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
