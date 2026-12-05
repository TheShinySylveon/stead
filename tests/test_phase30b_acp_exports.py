"""Phase 30B tests: Zero-dep ACP stdio server and universal multi-harness instruction sync."""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from ctx import acp_server, agent_exports, db, demo, frontmatter, models, objects, slop


def _frame(payload: dict) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw


def _read_all_framed(data: bytes) -> list[dict]:
    stream = io.BytesIO(data)
    out: list[dict] = []
    while True:
        msg, _mode = acp_server._read_message(stream)
        if msg is None:
            break
        out.append(msg)
    return out


class AcpServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db.init_db(self.root)
        demo.seed_demo(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_acp_self_test_round_trip(self) -> None:
        res = acp_server.run_acp_self_test(self.root)
        self.assertTrue(res["ok"])
        self.assertEqual(res["protocol_version"], "2025-11-01")
        self.assertTrue(res["session_id"].startswith("acp-"))
        self.assertEqual(res["stop_reason"], "end_turn")
        self.assertIn("plan", res["update_kinds"])
        self.assertIn("agent_message_chunk", res["update_kinds"])
        self.assertGreaterEqual(res["history_count"], 2)

    def test_initialize_capabilities_and_agent_info(self) -> None:
        server = acp_server.AcpServer(self.root)
        resp = server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(resp)
        result = resp["result"]
        self.assertEqual(result["protocolVersion"], "2025-11-01")
        self.assertEqual(result["agentInfo"]["name"], "stead")
        self.assertTrue(result["agentInfo"]["version"])
        self.assertTrue(result["capabilities"]["loadSession"])
        self.assertTrue(result["capabilities"]["promptCapabilities"]["embeddedContext"])

    def test_session_new_resolves_repo_by_code_path_and_nested_cwd(self) -> None:
        repo_dir = Path(self.tmp.name) / "repos" / "acme-api"
        nested_dir = repo_dir / "src" / "handlers"
        nested_dir.mkdir(parents=True)

        # Bind demo repo's code_path to repo_dir.
        rpath, rmeta, rbody = objects.find(self.root, "repo", demo.DEMO_REPO_ID)
        rmeta["code_path"] = str(repo_dir)
        rpath.write_text(frontmatter.dumps(rmeta, rbody), encoding="utf-8")

        server = acp_server.AcpServer(self.root)
        # Exact directory match.
        r1 = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "session/new",
            "params": {"cwd": str(repo_dir)},
        })
        self.assertEqual(r1["result"]["repo"], demo.DEMO_REPO_ID)

        # Nested subdirectory match.
        r2 = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/new",
            "params": {"cwd": str(nested_dir)},
        })
        self.assertEqual(r2["result"]["repo"], demo.DEMO_REPO_ID)

        # Unrelated cwd does not match.
        other_dir = Path(self.tmp.name) / "other"
        other_dir.mkdir()
        r3 = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/new",
            "params": {"cwd": str(other_dir)},
        })
        self.assertEqual(r3["result"]["repo"], "")

    def test_session_prompt_streams_notifications_and_supports_offline_modes(self) -> None:
        server = acp_server.AcpServer(self.root)
        sid = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "session/new",
            "params": {"repo": demo.DEMO_REPO_ID},
        })["result"]["sessionId"]

        # 1. Federated search prompt
        notes_search: list[dict] = []
        resp_search = server.handle_rpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/prompt",
                "params": {
                    "sessionId": sid,
                    "prompt": [{"type": "text", "text": "token bucket rate limiting"}],
                },
            },
            notify=notes_search.append,
        )
        self.assertEqual(resp_search["result"]["stopReason"], "end_turn")
        self.assertEqual(resp_search["result"]["mode"], "search")
        self.assertIn("ADR-001", resp_search["result"]["summary"])
        kinds = [n["params"]["update"]["sessionUpdate"] for n in notes_search]
        self.assertIn("plan", kinds)
        self.assertIn("agent_message_chunk", kinds)
        self.assertTrue(all(n["method"] == "session/update" for n in notes_search))
        self.assertTrue(all(n["params"]["sessionId"] == sid for n in notes_search))

        # 2. Contribution bundle prompt
        notes_bundle: list[dict] = []
        resp_bundle = server.handle_rpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {
                    "sessionId": sid,
                    "prompt": [
                        {"type": "text", "text": "Assemble context for contribution-demo-acme-api-issue-42"},
                    ],
                },
            },
            notify=notes_bundle.append,
        )
        self.assertEqual(resp_bundle["result"]["stopReason"], "end_turn")
        self.assertEqual(resp_bundle["result"]["mode"], "bundle")
        self.assertIn("contribution-demo-acme-api-issue-42", resp_bundle["result"]["summary"])
        self.assertTrue(any(p["id"] == "contribution-demo-acme-api-issue-42" for p in resp_bundle["result"]["provenance"]))

        # 3. Doctor --drift prompt
        resp_doc = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "session/prompt",
            "params": {
                "sessionId": sid,
                "prompt": [{"type": "text", "text": "run doctor --drift"}],
            },
        })
        self.assertEqual(resp_doc["result"]["stopReason"], "end_turn")
        self.assertEqual(resp_doc["result"]["mode"], "doctor")
        self.assertIn("Stead doctor report (with drift)", resp_doc["result"]["summary"])

        # 4. Repo status summary prompt
        resp_status = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "session/prompt",
            "params": {
                "sessionId": sid,
                "prompt": [{"type": "text", "text": "Summarize repo status"}],
            },
        })
        self.assertEqual(resp_status["result"]["stopReason"], "end_turn")
        self.assertEqual(resp_status["result"]["mode"], "status")
        self.assertIn("Acme API", resp_status["result"]["summary"])
        self.assertIn("ADR-001", resp_status["result"]["summary"])

        # 5. session/load returns all recorded history messages (4 prompts -> 8 turns).
        loaded = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 6,
            "method": "session/load",
            "params": {"sessionId": sid},
        })
        self.assertEqual(len(loaded["result"]["history"]), 8)
        self.assertEqual(len(loaded["result"]["messages"]), 8)
        self.assertEqual(loaded["result"]["repo"], demo.DEMO_REPO_ID)

    def test_session_prompt_with_model_drafting_and_provenance(self) -> None:
        models.add_model(
            self.root,
            "local-draft",
            provider="ollama",
            name="qwen2.5-coder",
            base_url="http://127.0.0.1:11434/v1",
        )
        models.set_role(self.root, "draft", "local-draft")

        captured: list[dict] = []

        def fake_transport(body: dict, _settings: dict) -> dict:
            captured.append(body)
            return {
                "choices": [{
                    "message": {
                        "content": "Per `document-adr-001-token-bucket-rate-limiting`, use an in-memory token bucket.",
                    },
                }],
            }

        server = acp_server.AcpServer(self.root, use_model=True, model_transport=fake_transport)
        sid = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "session/new",
            "params": {"repo": demo.DEMO_REPO_ID},
        })["result"]["sessionId"]

        resp = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/prompt",
            "params": {
                "sessionId": sid,
                "use_model": True,
                "prompt": [
                    {"type": "text", "text": "How should we handle rate limiting?"},
                    {
                        "type": "resource",
                        "resource": {"uri": "file:///app/rate_limit.py", "text": "class Limiter: pass"},
                    },
                ],
            },
        })
        self.assertEqual(resp["result"]["stopReason"], "end_turn")
        self.assertEqual(resp["result"]["mode"], "model")
        self.assertTrue(resp["result"]["usedModel"])
        self.assertIn("document-adr-001-token-bucket-rate-limiting", resp["result"]["summary"])
        self.assertEqual(len(captured), 1)
        user_msg = captured[0]["messages"][-1]["content"]
        self.assertIn("file:///app/rate_limit.py", user_msg)

    def test_session_cancel_direct_and_mid_prompt(self) -> None:
        server = acp_server.AcpServer(self.root)
        sid = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "session/new",
            "params": {},
        })["result"]["sessionId"]

        # Cancel mid-prompt as soon as the first plan notification fires.
        seen_updates: list[dict] = []

        def cancel_on_plan(note: dict) -> None:
            seen_updates.append(note)
            if note["params"]["update"].get("sessionUpdate") == "plan":
                server.handle_rpc({
                    "jsonrpc": "2.0",
                    "method": "session/cancel",
                    "params": {"sessionId": sid},
                })

        resp = server.handle_rpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/prompt",
                "params": {
                    "sessionId": sid,
                    "prompt": [{"type": "text", "text": "Summarize workspace status"}],
                },
            },
            notify=cancel_on_plan,
        )
        self.assertEqual(resp["result"]["stopReason"], "cancelled")
        self.assertGreaterEqual(len(seen_updates), 1)

        # Direct request form of session/cancel returns acknowledgement and updates session/load.
        cancel_reply = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/cancel",
            "params": {"sessionId": sid},
        })
        self.assertTrue(cancel_reply["result"]["cancelled"])
        loaded = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "session/load",
            "params": {"sessionId": sid},
        })
        self.assertTrue(loaded["result"]["cancelled"])

    def test_content_length_framed_stdio_round_trip(self) -> None:
        server = acp_server.AcpServer(self.root)
        in1 = io.BytesIO(
            _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            + _frame({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"repo": demo.DEMO_REPO_ID}})
        )
        out1 = io.BytesIO()
        rc1 = acp_server.serve_stdio(self.root, stdin=in1, stdout=out1, server=server)
        self.assertEqual(rc1, 0)
        self.assertIn(b"Content-Length:", out1.getvalue())
        msgs1 = _read_all_framed(out1.getvalue())
        sid = msgs1[1]["result"]["sessionId"]

        in2 = io.BytesIO(
            _frame({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "token bucket"}]},
            })
        )
        out2 = io.BytesIO()
        rc2 = acp_server.serve_stdio(self.root, stdin=in2, stdout=out2, server=server)
        self.assertEqual(rc2, 0)
        msgs2 = _read_all_framed(out2.getvalue())
        self.assertTrue(any(m.get("method") == "session/update" for m in msgs2))
        final_reply = [m for m in msgs2 if m.get("id") == 3][0]
        self.assertEqual(final_reply["result"]["stopReason"], "end_turn")

    def test_error_handling_and_dead_ends_surfacing(self) -> None:
        # Append a Dead ends section to the demo spec so ACP surfaces it.
        cpath, cmeta, cbody = objects.find(self.root, "contribution", "contribution-demo-acme-api-issue-42")
        cbody = cbody + "\n\n## Dead ends\n- Redis dependency was rejected for single-node installs.\n"
        cpath.write_text(frontmatter.dumps(cmeta, cbody), encoding="utf-8")

        server = acp_server.AcpServer(self.root)
        # Unknown method -> -32601
        err_method = server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "session/nope"})
        self.assertEqual(err_method["error"]["code"], -32601)

        # Unknown session -> -32004
        err_sess = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/load",
            "params": {"sessionId": "acp-missing"},
        })
        self.assertEqual(err_sess["error"]["code"], -32004)

        sid = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/new",
            "params": {"repo": demo.DEMO_REPO_ID},
        })["result"]["sessionId"]

        # Empty prompt -> -32602
        err_empty = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "session/prompt",
            "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "   "}]},
        })
        self.assertEqual(err_empty["error"]["code"], -32602)

        # Status prompt surfaces dead ends section
        status_resp = server.handle_rpc({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "session/prompt",
            "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "repo status"}]},
        })
        self.assertIn("Redis dependency was rejected", status_resp["result"]["summary"])

        # Malformed JSON on stdio -> -32700 parse error without crashing loop
        bad_in = io.BytesIO(b"{not-valid-json\n")
        bad_out = io.BytesIO()
        rc = acp_server.serve_stdio(self.root, stdin=bad_in, stdout=bad_out)
        self.assertEqual(rc, 0)
        err_reply = json.loads(bad_out.getvalue().decode("utf-8").strip())
        self.assertEqual(err_reply["error"]["code"], -32700)


class UniversalAgentExportsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "stead-ws"
        self.root.mkdir()
        self.dest = Path(self.tmp.name) / "checkout"
        self.dest.mkdir()
        db.init_db(self.root)
        demo.seed_demo(self.root)

        # Configure repo checks and custom protected_paths on demo repo.
        rpath, rmeta, rbody = objects.find(self.root, "repo", demo.DEMO_REPO_ID)
        rmeta["checks"] = "pytest -q"
        rmeta["protected_paths"] = ["migrations/**", "deploy/prod.yml"]
        rpath.write_text(frontmatter.dumps(rmeta, rbody), encoding="utf-8")

        # Add a custom anti-slop rule in context/slop-rules.json.
        slop.add_custom_rule(self.root, {
            "id": "no-raw-sql-format",
            "extensions": [".py", ".sql"],
            "pattern": r"SELECT\s+\*\s+FROM\s+\{",
            "message": "avoid interpolating raw SQL strings; use parameterized queries",
            "hard": True,
        })

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_export_targets_and_all_renderers(self) -> None:
        self.assertEqual(
            agent_exports.EXPORT_TARGETS,
            ("agents", "skill", "claude", "gemini", "cursor", "copilot", "windsurf", "all"),
        )

        # CLAUDE.md
        claude = agent_exports.render_claude_md(self.root, demo.DEMO_REPO_ID)
        self.assertIn("@AGENTS.md", claude)
        self.assertIn("stead:draft-spec", claude)
        self.assertIn("stead:review-branch", claude)
        self.assertIn("pytest -q", claude)

        # GEMINI.md
        gemini = agent_exports.render_gemini_md(self.root, demo.DEMO_REPO_ID)
        self.assertIn("@AGENTS.md", gemini)
        self.assertIn("context_bundle", gemini)
        self.assertIn("propose_decision", gemini)

        # GitHub Copilot instructions
        copilot = agent_exports.render_copilot_instructions(self.root, demo.DEMO_REPO_ID)
        self.assertIn("Fail-before test rule", copilot)
        self.assertIn(".github/**", copilot)
        self.assertIn("migrations/**", copilot)
        self.assertIn("bare-except", copilot)
        self.assertIn("no-raw-sql-format", copilot)
        self.assertIn("ADR-001", copilot)

        # Cursor .mdc rules
        cursor_files = agent_exports.render_cursor_rules(self.root, demo.DEMO_REPO_ID)
        self.assertIn(".cursor/rules/stead-core.mdc", cursor_files)
        self.assertIn(".cursor/rules/stead-anti-slop.mdc", cursor_files)

        core_mdc = cursor_files[".cursor/rules/stead-core.mdc"]
        self.assertTrue(core_mdc.startswith("---\n"))
        self.assertIn("alwaysApply: true", core_mdc)
        self.assertIn("observe", core_mdc)
        self.assertIn("context_search", core_mdc)

        slop_mdc = cursor_files[".cursor/rules/stead-anti-slop.mdc"]
        self.assertTrue(slop_mdc.startswith("---\n"))
        self.assertIn("globs:", slop_mdc)
        self.assertIn("**/*.py", slop_mdc)
        self.assertIn("**/*.sql", slop_mdc)
        self.assertIn("bare-except", slop_mdc)
        self.assertIn("no-raw-sql-format", slop_mdc)
        self.assertIn("[custom]", slop_mdc)

        # Windsurf rules
        windsurf = agent_exports.render_windsurf_rules(self.root, demo.DEMO_REPO_ID)
        self.assertIn("Windsurf Rules", windsurf)
        self.assertIn("AGENTS.md", windsurf)
        self.assertIn("no-raw-sql-format", windsurf)

    def test_export_to_directory_sha_headers_determinism_and_overwrite_flag(self) -> None:
        res1 = agent_exports.export_to_directory(
            self.root, self.dest, repo_id=demo.DEMO_REPO_ID, target="all", overwrite=True,
        )
        self.assertTrue(res1["ok"])
        expected_paths = {
            "AGENTS.md",
            "SKILL.md",
            "CLAUDE.md",
            "GEMINI.md",
            ".github/copilot-instructions.md",
            ".cursor/rules/stead-core.mdc",
            ".cursor/rules/stead-anti-slop.mdc",
            ".windsurf/rules/stead.md",
        }
        self.assertEqual(set(res1["written"]), expected_paths)
        self.assertEqual(res1["skipped"], [])

        sha_re = re.compile(r"<!-- stead-export-sha256: ([0-9a-f]{64}) -->")
        snapshot_first: dict[str, str] = {}
        for rel in expected_paths:
            text = (self.dest / rel).read_text(encoding="utf-8")
            snapshot_first[rel] = text
            self.assertIsNotNone(sha_re.search(text), f"missing sha header in {rel}")
            if rel.endswith(".mdc") or rel == "SKILL.md":
                self.assertTrue(text.startswith("---\n"), f"frontmatter broken in {rel}")
            else:
                self.assertTrue(text.startswith("<!-- stead-export-sha256: "), f"header not at top of {rel}")

        # Re-export is byte-for-byte deterministic.
        agent_exports.export_to_directory(
            self.root, self.dest, repo_id=demo.DEMO_REPO_ID, target="all", overwrite=True,
        )
        for rel in expected_paths:
            self.assertEqual((self.dest / rel).read_text(encoding="utf-8"), snapshot_first[rel])

        # overwrite=False skips existing files.
        res_skip = agent_exports.export_to_directory(
            self.root, self.dest, repo_id=demo.DEMO_REPO_ID, target="claude", overwrite=False,
        )
        self.assertEqual(res_skip["written"], [])
        self.assertEqual(res_skip["skipped"], ["CLAUDE.md"])

    def test_export_to_directory_refuses_symlinks_and_path_traversal(self) -> None:
        # 1. Path traversal helper check (runs on all platforms).
        with self.assertRaises(ValueError):
            agent_exports._validate_safe_rel_path("../escape.md")
        with self.assertRaises(ValueError):
            agent_exports._validate_safe_rel_path("/etc/passwd")

        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()

        # 2. Symlink destination directory refused.
        sym_dest = Path(self.tmp.name) / "sym-dest"
        try:
            os.symlink(outside, sym_dest)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable in this environment: {exc}")
        with self.assertRaises(ValueError):
            agent_exports.export_to_directory(self.root, sym_dest, target="claude")

        # 3. Symlink intermediate directory (.cursor -> outside) refused.
        sym_parent_dest = Path(self.tmp.name) / "sym-parent"
        sym_parent_dest.mkdir()
        os.symlink(outside, sym_parent_dest / ".cursor")
        with self.assertRaises(ValueError):
            agent_exports.export_to_directory(self.root, sym_parent_dest, target="cursor")
        self.assertFalse((outside / "rules").exists())

        # 4. Symlink target file (CLAUDE.md -> outside/pwn.md) refused.
        sym_file_dest = Path(self.tmp.name) / "sym-file"
        sym_file_dest.mkdir()
        target_outside = outside / "pwn.md"
        target_outside.write_text("original", encoding="utf-8")
        os.symlink(target_outside, sym_file_dest / "CLAUDE.md")
        with self.assertRaises(ValueError):
            agent_exports.export_to_directory(self.root, sym_file_dest, target="claude")
        self.assertEqual(target_outside.read_text(encoding="utf-8"), "original")

    def test_check_export_drift_detects_manual_edits_context_changes_and_symlinks(self) -> None:
        agent_exports.export_to_directory(
            self.root, self.dest, repo_id=demo.DEMO_REPO_ID, target="all",
        )
        self.assertEqual(
            agent_exports.check_export_drift(self.root, self.dest, repo_id=demo.DEMO_REPO_ID),
            [],
        )

        # 1. Manual edit on disk -> status == "modified".
        claude_path = self.dest / "CLAUDE.md"
        claude_path.write_text(claude_path.read_text(encoding="utf-8") + "\n# hand edit\n", encoding="utf-8")
        drift_edit = agent_exports.check_export_drift(self.root, self.dest, repo_id=demo.DEMO_REPO_ID)
        by_path = {d["path"]: d for d in drift_edit}
        self.assertIn("CLAUDE.md", by_path)
        self.assertEqual(by_path["CLAUDE.md"]["status"], "modified")

        # Re-export restores clean state.
        agent_exports.export_to_directory(
            self.root, self.dest, repo_id=demo.DEMO_REPO_ID, target="all",
        )
        self.assertEqual(
            agent_exports.check_export_drift(self.root, self.dest, repo_id=demo.DEMO_REPO_ID),
            [],
        )

        # 2. Canonical context change (new custom slop rule) -> affected exports become "stale".
        slop.add_custom_rule(self.root, {
            "id": "no-eval-call",
            "extensions": [".py"],
            "pattern": r"\beval\s*\(",
            "message": "avoid eval() on untrusted input",
            "hard": True,
        })
        drift_stale = agent_exports.check_export_drift(self.root, self.dest, repo_id=demo.DEMO_REPO_ID)
        stale_by_path = {d["path"]: d for d in drift_stale}
        self.assertIn(".cursor/rules/stead-anti-slop.mdc", stale_by_path)
        self.assertEqual(stale_by_path[".cursor/rules/stead-anti-slop.mdc"]["status"], "stale")
        self.assertIn(".github/copilot-instructions.md", stale_by_path)
        self.assertEqual(stale_by_path[".github/copilot-instructions.md"]["status"], "stale")
        self.assertNotIn("CLAUDE.md", stale_by_path)

        # 3. Missing file detection when include_missing=True (runs on all platforms).
        (self.dest / "GEMINI.md").unlink()
        drift_missing = agent_exports.check_export_drift(
            self.root, self.dest, repo_id=demo.DEMO_REPO_ID, target="gemini", include_missing=True,
        )
        self.assertEqual(len(drift_missing), 1)
        self.assertEqual(drift_missing[0]["status"], "missing")

        # 4. Symlink replacement -> status == "symlink".
        outside_file = Path(self.tmp.name) / "outside.md"
        outside_file.write_text("sneaky", encoding="utf-8")
        try:
            os.symlink(outside_file, self.dest / "GEMINI.md")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable in this environment: {exc}")
        drift_sym = agent_exports.check_export_drift(self.root, self.dest, repo_id=demo.DEMO_REPO_ID)
        sym_by_path = {d["path"]: d for d in drift_sym}
        self.assertEqual(sym_by_path["GEMINI.md"]["status"], "symlink")


if __name__ == "__main__":
    unittest.main()
