"""Phase 30A tests: MCP 2.0 protocol negotiation, stateless HTTP, verification gate tools,
resource templates, subscriptions, completions, elicitation, and MCP App spec cards."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from ctx import autonomy, cli, db, factory, mcp_server, objects, spec, ui, writeback
from tests.test_ctx import make_root


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


class Phase30AMcpV2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = make_root(self.base / "ws")
        db.init_db(self.root)

        # Create a real local git checkout for branch-diff verification gate tests.
        self.repo_dir = self.base / "acme-core-git"
        self.repo_dir.mkdir(parents=True)
        _git(self.repo_dir, "init", "-b", "main")
        _git(self.repo_dir, "config", "user.email", "dev@example.com")
        _git(self.repo_dir, "config", "user.name", "Dev")
        (self.repo_dir / "app.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
        (self.repo_dir / "tests").mkdir()
        (self.repo_dir / "tests" / "test_app.py").write_text(
            "from app import greet\n\ndef test_greet():\n    assert greet('world') == 'hi world'\n",
            encoding="utf-8",
        )
        _git(self.repo_dir, "add", ".")
        _git(self.repo_dir, "commit", "-m", "init")

        # Register a public repo pointing to the local checkout and a private repo.
        cli.cmd_repo_add(self.root, "Core App", url="https://github.com/acme/core")
        cpath, cmeta, cbody = objects.find(self.root, "repo", "repo-acme-core")
        cmeta["code_path"] = str(self.repo_dir)
        cmeta["default_branch"] = "main"
        objects.write_object(self.root, "repo", cpath, cmeta, cbody)

        cli.cmd_repo_add(self.root, "Secret Vault", url="https://github.com/acme/secret")
        spath, smeta, sbody = objects.find(self.root, "repo", "repo-acme-secret")
        smeta["visibility"] = "private"
        objects.write_object(self.root, "repo", spath, smeta, sbody)

        # Public contribution with a clean, build-ready spec body.
        ui.create_contribution(self.root, {
            "title": "Add token verifier",
            "repo": "repo-acme-core",
            "kind": "issue",
            "number": 7,
            "description": (
                "Implement deterministic token signature verification in the core application "
                "so invalid or expired payloads fail closed with a clear error message before "
                "reaching downstream handlers."
            ),
            "criteria": "Rejects malformed tokens with ValueError\nAccepts valid signed tokens",
        })
        p_pub, m_pub, b_pub = objects.find(self.root, "contribution", "contribution-acme-core-issue-7")
        m_pub["stage"] = "spec"
        b_pub = b_pub.rstrip() + "\n\n## Plan\n\nEdit `app.py` to add `verify_token()` and add tests in `tests/test_verify.py`.\n"
        objects.write_object(self.root, "contribution", p_pub, m_pub, b_pub)

        # Private contribution (visibility: private) for public_only guards.
        ui.create_contribution(self.root, {
            "title": "Internal billing rotation",
            "repo": "repo-acme-core",
            "kind": "issue",
            "number": 8,
            "description": "Rotate internal billing signing keys safely across environments without downtime.",
            "criteria": "Rotates active signing key cleanly",
        })
        p_priv, m_priv, b_priv = objects.find(self.root, "contribution", "contribution-acme-core-issue-8")
        m_priv["visibility"] = "private"
        objects.write_object(self.root, "contribution", p_priv, m_priv, b_priv)

        # Contribution attached to a private repo (even if contribution itself omits visibility).
        ui.create_contribution(self.root, {
            "title": "Secret infra bootstrap",
            "repo": "repo-acme-secret",
            "kind": "issue",
            "number": 9,
            "description": "Bootstrap isolated private infrastructure clusters with strict policy defaults.",
            "criteria": "Bootstraps private cluster",
        })

        db.init_db(self.root)

    def _create_branch_for_issue_7(self, *, app_code: str, test_code: str) -> str:
        _p, meta, _b = objects.find(self.root, "contribution", "contribution-acme-core-issue-7")
        branch = factory.branch_for(meta)
        _git(self.repo_dir, "checkout", "-b", branch)
        (self.repo_dir / "app.py").write_text(app_code, encoding="utf-8")
        (self.repo_dir / "tests" / "test_verify.py").write_text(test_code, encoding="utf-8")
        _git(self.repo_dir, "add", ".")
        _git(self.repo_dir, "commit", "-m", "feat: add verifier")
        _git(self.repo_dir, "checkout", "main")
        return branch

    def test_protocol_version_negotiation_and_capabilities(self) -> None:
        self.assertEqual(mcp_server.PROTOCOL_VERSION, "2024-11-05")
        self.assertEqual(
            mcp_server.SUPPORTED_PROTOCOL_VERSIONS,
            ("2024-11-05", "2025-03-26", "2025-06-18", "2026-07-28"),
        )

        # Default / empty params keeps PROTOCOL_VERSION ("2024-11-05")
        r_default = mcp_server.handle_rpc(self.root, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(r_default["result"]["protocolVersion"], "2024-11-05")

        # Unsupported version falls back to PROTOCOL_VERSION
        r_unknown = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 2, "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        })
        self.assertEqual(r_unknown["result"]["protocolVersion"], "2024-11-05")

        # Every supported version is echoed back with full MCP 2.0 capabilities
        for ver in mcp_server.SUPPORTED_PROTOCOL_VERSIONS:
            with self.subTest(version=ver):
                reply = mcp_server.handle_rpc(self.root, {
                    "jsonrpc": "2.0", "id": 3, "method": "initialize",
                    "params": {"protocolVersion": ver},
                })
                res = reply["result"]
                self.assertEqual(res["protocolVersion"], ver)
                caps = res["capabilities"]
                self.assertEqual(caps["resources"], {"subscribe": True, "listChanged": False})
                self.assertEqual(caps["completions"], {})
                self.assertEqual(caps["tools"], {})
                self.assertEqual(caps["prompts"], {})

        # stdio session negotiating 2026-07-28 exposes verification gate tools too
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        stdin_buf = io.BytesIO(("\n".join(json.dumps(r) for r in reqs) + "\n").encode("utf-8"))
        stdout_buf = io.BytesIO()
        rc = mcp_server.serve_stdio(self.root, stdin=stdin_buf, stdout=stdout_buf)
        self.assertEqual(rc, 0)
        replies = [json.loads(line) for line in stdout_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2026-07-28")
        names = {t["name"] for t in replies[1]["result"]["tools"]}
        self.assertLessEqual({"slop_check", "test_quality_check", "spec_validate", "metrics_summary"}, names)

    def test_stateless_http_header_routing_and_jsonrpc_envelope(self) -> None:
        # 1. Header-routed tools/list with empty bytes body (no prior initialize!)
        res_list = mcp_server.handle_stateless_http(
            self.root, b"", headers={"Mcp-Method": "tools/list"},
        )
        tool_names = {t["name"] for t in res_list["result"]["tools"]}
        self.assertLessEqual(
            {"context_search", "slop_check", "test_quality_check", "spec_validate", "metrics_summary"},
            tool_names,
        )

        # 2. Header-routed tools/call using Mcp-Method + Mcp-Name and direct argument bytes
        res_call = mcp_server.handle_stateless_http(
            self.root,
            json.dumps({"contribution": "contribution-acme-core-issue-7"}).encode("utf-8"),
            headers={"Mcp-Method": "tools/call", "Mcp-Name": "spec_validate"},
        )
        self.assertFalse(res_call["result"]["isError"])
        data = res_call["result"]["structuredContent"]
        self.assertEqual(data["id"], "contribution-acme-core-issue-7")
        self.assertEqual(data["criteria_count"], 2)

        # 3. Header-routed resources/read via Mcp-Name
        res_read = mcp_server.handle_stateless_http(
            self.root, {}, headers={"Mcp-Method": "resources/read", "Mcp-Name": "stead://repos"},
            public_only=True,
        )
        repos_payload = json.loads(res_read["result"]["contents"][0]["text"])
        self.assertEqual(repos_payload["count"], 1)
        self.assertEqual(repos_payload["repos"][0]["id"], "repo-acme-core")

        # 4. Standard JSON-RPC envelope (dict and bytes) works statelessly too
        env_res = mcp_server.handle_stateless_http(
            self.root,
            {"jsonrpc": "2.0", "id": 11, "method": "resources/templates/list"},
        )
        self.assertEqual(env_res["id"], 11)
        self.assertEqual(len(env_res["result"]["resourceTemplates"]), 3)

        # 5. Header/body mismatch, missing method, and invalid JSON return JSON-RPC errors
        mismatch = mcp_server.handle_stateless_http(
            self.root,
            {"jsonrpc": "2.0", "id": 12, "method": "ping"},
            headers={"Mcp-Method": "tools/list"},
        )
        self.assertEqual(mismatch["error"]["code"], -32600)

        missing = mcp_server.handle_stateless_http(self.root, {"foo": "bar"})
        self.assertEqual(missing["error"]["code"], -32600)

        bad_json = mcp_server.handle_stateless_http(self.root, b"{broken")
        self.assertEqual(bad_json["error"]["code"], -32700)

        # 6. Respects allow_writes / public_only on stateless HTTP
        denied = mcp_server.handle_stateless_http(
            self.root,
            {"title": "Stateless note"},
            headers={"Mcp-Method": "tools/call", "Mcp-Name": "inbox_capture"},
            allow_writes=False,
        )
        self.assertTrue(denied["result"]["isError"])

    def test_tool_annotations_and_output_schemas(self) -> None:
        all_tools = mcp_server.list_tools(allow_writes=True)
        by_name = {t["name"]: t for t in all_tools}
        self.assertEqual(len(all_tools), 14)

        for name, tool in by_name.items():
            with self.subTest(tool=name):
                self.assertEqual(tool["outputSchema"], {"type": "object"})
                ann = tool["annotations"]
                if name in mcp_server.WRITE_TOOL_NAMES:
                    self.assertEqual(ann, {
                        "readOnlyHint": False,
                        "destructiveHint": False,
                        "idempotentHint": False,
                        "openWorldHint": False,
                    })
                else:
                    self.assertEqual(ann, {
                        "readOnlyHint": True,
                        "destructiveHint": False,
                        "idempotentHint": True,
                        "openWorldHint": False,
                    })

    def test_slop_check_tool_containment_and_public_only(self) -> None:
        # Workspace-anchored file with bare except fails hard gate
        bad_file = self.root / "scratch_bad.py"
        bad_file.write_text("def f():\n    try:\n        return 1\n    except:\n        return 0\n", encoding="utf-8")
        res_bad = mcp_server.call_tool(self.root, "slop_check", {"path": "scratch_bad.py"})
        self.assertFalse(res_bad["ok"])
        self.assertGreaterEqual(res_bad["hard_count"], 1)
        self.assertTrue(any(f["rule"] == "bare-except" for f in res_bad["findings"]))

        # Registered repo checkout file is allowed and clean
        res_repo = mcp_server.call_tool(self.root, "slop_check", {"path": str(self.repo_dir / "app.py")})
        self.assertTrue(res_repo["ok"])
        self.assertEqual(res_repo["hard_count"], 0)

        # Arbitrary path outside workspace and registered repos is rejected!
        outside = self.base / "outside_secret.py"
        outside.write_text("x = 1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "must stay inside"):
            mcp_server.call_tool(self.root, "slop_check", {"path": str(outside)})

        # Traversal via .. is rejected
        with self.assertRaisesRegex(ValueError, "must stay inside"):
            mcp_server.call_tool(self.root, "slop_check", {"path": "../outside_secret.py"})

        # File path slop checks are disabled in --public-only mode
        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(self.root, "slop_check", {"path": "scratch_bad.py"}, public_only=True)

        # Contribution branch diff check finds hard slop added on branch
        self._create_branch_for_issue_7(
            app_code="def greet(name: str) -> str:\n    try:\n        return f'hi {name}'\n    except:\n        return ''\n",
            test_code="def test_hollow():\n    assert True\n",
        )
        res_contrib = mcp_server.call_tool(
            self.root, "slop_check", {"contribution": "contribution-acme-core-issue-7"},
        )
        self.assertFalse(res_contrib["ok"])
        self.assertEqual(res_contrib["mode"], "contribution")
        self.assertTrue(any(f["rule"] == "bare-except" for f in res_contrib["findings"]))

        # Private contribution blocked in --public-only mode
        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(
                self.root, "slop_check", {"contribution": "contribution-acme-core-issue-8"}, public_only=True,
            )

    def test_test_quality_check_tool(self) -> None:
        self._create_branch_for_issue_7(
            app_code="def verify_token(tok: str) -> bool:\n    return bool(tok)\n",
            test_code="import app\n\ndef test_smoke():\n    assert True\n",
        )

        # Branch diff detects tautological-assert
        res = mcp_server.call_tool(
            self.root, "test_quality_check", {"contribution": "contribution-acme-core-issue-7"},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["mode"], "contribution")
        self.assertEqual(res["finding_count"], 1)
        self.assertEqual(res["findings"][0]["rule"], "tautological-assert")

        # Workspace-anchored test file check works and enforces containment & public_only
        hollow_file = self.root / "tests" / "test_hollow_local.py"
        hollow_file.parent.mkdir(parents=True, exist_ok=True)
        hollow_file.write_text("def test_noop():\n    x = 1 + 1\n", encoding="utf-8")
        res_file = mcp_server.call_tool(self.root, "test_quality_check", {"path": "tests/test_hollow_local.py"})
        self.assertFalse(res_file["ok"])
        self.assertEqual(res_file["findings"][0]["rule"], "hollow-test")

        outside_test = self.base / "test_escape.py"
        outside_test.write_text("def test_x():\n    assert True\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "must stay inside"):
            mcp_server.call_tool(self.root, "test_quality_check", {"path": str(outside_test)})

        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(
                self.root, "test_quality_check", {"path": "tests/test_hollow_local.py"}, public_only=True,
            )

        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(
                self.root, "test_quality_check", {"contribution": "contribution-acme-core-issue-8"}, public_only=True,
            )

    def test_spec_validate_tool(self) -> None:
        # Unapproved but clean spec
        res_unapproved = mcp_server.call_tool(
            self.root, "spec_validate", {"contribution": "contribution-acme-core-issue-7"},
        )
        self.assertTrue(res_unapproved["ready_to_approve"])
        self.assertFalse(res_unapproved["approved"])
        self.assertFalse(res_unapproved["ok"])
        self.assertEqual(res_unapproved["approval_state"], "unapproved")
        self.assertEqual(res_unapproved["criteria_count"], 2)
        self.assertEqual(res_unapproved["flags"], [])

        # Approve spec -> ok becomes True
        spec.approve(self.root, "contribution-acme-core-issue-7")
        res_approved = mcp_server.call_tool(
            self.root, "spec_validate", {"contribution": "contribution-acme-core-issue-7"},
        )
        self.assertTrue(res_approved["ok"])
        self.assertTrue(res_approved["approved"])
        self.assertEqual(res_approved["approval_state"], "approved")

        # Edit body after approval -> stale
        p, m, b = objects.find(self.root, "contribution", "contribution-acme-core-issue-7")
        objects.write_object(self.root, "contribution", p, m, b + "\nExtra unapproved edit.\n")
        res_stale = mcp_server.call_tool(
            self.root, "spec_validate", {"contribution": "contribution-acme-core-issue-7"},
        )
        self.assertFalse(res_stale["approved"])
        self.assertFalse(res_stale["ok"])
        self.assertEqual(res_stale["approval_state"], "stale")

        # Vague spec without criteria reports gate flags
        ui.create_contribution(self.root, {
            "title": "Tiny vague idea",
            "repo": "repo-acme-core",
            "kind": "issue",
            "number": 99,
            "description": "Short.",
            "criteria": "",
        })
        res_vague = mcp_server.call_tool(
            self.root, "spec_validate", {"contribution": "contribution-acme-core-issue-99"},
        )
        self.assertFalse(res_vague["ready_to_approve"])
        self.assertIn("missing-acceptance-criteria", res_vague["flags"])
        self.assertIn("vague-spec", res_vague["flags"])

        # Private contribution blocked in --public-only mode
        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(
                self.root, "spec_validate", {"contribution": "contribution-acme-core-issue-8"}, public_only=True,
            )

    def test_metrics_summary_tool_and_public_only_guard(self) -> None:
        # Empty workspace has no private records -> works even in public_only
        empty = mcp_server.call_tool(self.root, "metrics_summary", {}, public_only=True)
        self.assertEqual(empty["builds"], 0)

        # Create a build-record document (defaults to visibility: private)
        ui.create_object(self.root, {
            "type": "document",
            "title": "Build record: Add token verifier",
            "tags": [writeback.RECORD_TAG, "repo:repo-acme-core"],
            "body": "Build completed cleanly.",
        })
        p_doc, m_doc, b_doc = objects.find(self.root, "document", "document-build-record-add-token-verifier")
        m_doc["outcome"] = "merged"
        m_doc["created"] = "2026-07-01"
        objects.write_object(self.root, "document", p_doc, m_doc, b_doc)

        # Full mode collects metrics accurately
        full = mcp_server.call_tool(
            self.root, "metrics_summary", {"repo": "repo-acme-core", "since": "2026-06-01"},
        )
        self.assertEqual(full["builds"], 1)
        self.assertEqual(full["outcomes"]["merged"], 1)

        # --public-only refuses when private build records exist
        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(self.root, "metrics_summary", {}, public_only=True)

        # Marking the record public allows public_only metrics collection
        m_doc["visibility"] = "public"
        objects.write_object(self.root, "document", p_doc, m_doc, b_doc)
        pub = mcp_server.call_tool(
            self.root, "metrics_summary", {"repo": "repo-acme-core"}, public_only=True,
        )
        self.assertEqual(pub["builds"], 1)

        # Private repo filter still blocked in --public-only
        with self.assertRaisesRegex(PermissionError, "public-only"):
            mcp_server.call_tool(
                self.root, "metrics_summary", {"repo": "repo-acme-secret"}, public_only=True,
            )

    def test_resource_templates_subscriptions_and_spec_ui_card(self) -> None:
        # resources/templates/list
        tpl_rpc = mcp_server.handle_rpc(self.root, {"jsonrpc": "2.0", "id": 1, "method": "resources/templates/list"})
        templates = tpl_rpc["result"]["resourceTemplates"]
        by_tpl = {t["uriTemplate"]: t for t in templates}
        self.assertIn("stead://repo/{repo}", by_tpl)
        self.assertIn("stead://wiki/{repo}/{+page}", by_tpl)
        self.assertIn("stead://ui/spec/{contribution}", by_tpl)
        self.assertEqual(by_tpl["stead://ui/spec/{contribution}"]["mimeType"], "text/html")

        # stead://ui/spec/<id> renders self-contained offline HTML card
        card = mcp_server.read_resource(self.root, "stead://ui/spec/contribution-acme-core-issue-7")
        self.assertEqual(card["mimeType"], "text/html")
        body_html = card["text"]
        self.assertIn("<!doctype html>", body_html)
        self.assertIn("Add token verifier", body_html)
        self.assertIn("stage: spec", body_html)
        self.assertIn("Rejects malformed tokens with ValueError", body_html)
        self.assertIn("approval: unapproved", body_html)
        self.assertIn("all-gates-clear", body_html)
        self.assertNotIn("https://", body_html)
        self.assertNotIn("http://", body_html)

        # XSS escaping on title/criteria
        p, m, b = objects.find(self.root, "contribution", "contribution-acme-core-issue-7")
        m["title"] = '<script>alert("xss")</script> Safe Title'
        objects.write_object(self.root, "contribution", p, m, b)
        esc_card = mcp_server.read_resource(self.root, "stead://ui/spec/contribution-acme-core-issue-7")
        self.assertNotIn('<script>alert("xss")</script>', esc_card["text"])
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", esc_card["text"])

        # --public-only blocks private contributions and contributions under private repos
        for priv_uri in (
            "stead://ui/spec/contribution-acme-core-issue-8",
            "stead://ui/spec/contribution-acme-secret-issue-9",
        ):
            with self.subTest(uri=priv_uri):
                with self.assertRaises(PermissionError):
                    mcp_server.read_resource(self.root, priv_uri, public_only=True)
                err_rpc = mcp_server.handle_rpc(
                    self.root,
                    {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": priv_uri}},
                    public_only=True,
                )
                self.assertEqual(err_rpc["error"]["code"], -32001)

        # resources/subscribe & resources/unsubscribe
        sub = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 3, "method": "resources/subscribe",
            "params": {"uri": "stead://ui/spec/contribution-acme-core-issue-7"},
        })
        self.assertEqual(sub["result"], {"subscribed": "stead://ui/spec/contribution-acme-core-issue-7"})

        unsub = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 4, "method": "resources/unsubscribe",
            "params": {"uri": "stead://ui/spec/contribution-acme-core-issue-7"},
        })
        self.assertEqual(unsub["result"], {"unsubscribed": "stead://ui/spec/contribution-acme-core-issue-7"})

        # Subscribing to a private spec in --public-only mode is refused
        sub_priv = mcp_server.handle_rpc(
            self.root,
            {
                "jsonrpc": "2.0", "id": 5, "method": "resources/subscribe",
                "params": {"uri": "stead://ui/spec/contribution-acme-core-issue-8"},
            },
            public_only=True,
        )
        self.assertEqual(sub_priv["error"]["code"], -32001)

    def test_completion_complete_and_public_only(self) -> None:
        # ref/prompt repo completion (full mode sees both repos)
        r_all = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 1, "method": "completion/complete",
            "params": {
                "ref": {"type": "ref/prompt", "name": "stead:draft-spec"},
                "argument": {"name": "repo", "value": "repo-acme"},
            },
        })
        vals_all = r_all["result"]["completion"]["values"]
        self.assertEqual(vals_all, ["repo-acme-core", "repo-acme-secret"])
        self.assertEqual(r_all["result"]["completion"]["total"], 2)
        self.assertFalse(r_all["result"]["completion"]["hasMore"])

        # ref/resource repo completion under --public-only hides private repo
        r_pub = mcp_server.handle_rpc(
            self.root,
            {
                "jsonrpc": "2.0", "id": 2, "method": "completion/complete",
                "params": {
                    "ref": {"type": "ref/resource", "uri": "stead://repo/{repo}"},
                    "argument": {"name": "repo", "value": "repo-acme"},
                },
            },
            public_only=True,
        )
        self.assertEqual(r_pub["result"]["completion"]["values"], ["repo-acme-core"])

        # ref/resource contribution completion under --public-only hides private + private-repo specs
        c_all = mcp_server.handle_rpc(self.root, {
            "jsonrpc": "2.0", "id": 3, "method": "completion/complete",
            "params": {
                "ref": {"type": "ref/resource", "uri": "stead://ui/spec/{contribution}"},
                "argument": {"name": "contribution", "value": "contribution-acme"},
            },
        })
        self.assertEqual(len(c_all["result"]["completion"]["values"]), 3)

        c_pub = mcp_server.handle_rpc(
            self.root,
            {
                "jsonrpc": "2.0", "id": 4, "method": "completion/complete",
                "params": {
                    "ref": {"type": "ref/prompt", "name": "stead:review-branch"},
                    "argument": {"name": "contribution", "value": "contribution-acme"},
                },
            },
            public_only=True,
        )
        self.assertEqual(c_pub["result"]["completion"]["values"], ["contribution-acme-core-issue-7"])

    def test_build_spec_elicitation(self) -> None:
        req = mcp_server.build_spec_elicitation(self.root, "contribution-acme-core-issue-7")
        self.assertEqual(req["jsonrpc"], "2.0")
        self.assertEqual(req["method"], "elicitation/create")
        params = req["params"]
        self.assertEqual(params["mode"], "form")
        self.assertIn("Add token verifier", params["message"])
        self.assertIn("contribution-acme-core-issue-7", params["message"])

        schema = params["requestedSchema"]
        self.assertEqual(schema["type"], "object")
        props = schema["properties"]
        self.assertEqual(props["approve"]["type"], "boolean")
        self.assertEqual(props["reach"]["type"], "string")
        self.assertEqual(props["reach"]["enum"], list(autonomy.INSTALL_REACHES))
        self.assertNotIn("merge", props["reach"]["enum"])
        self.assertEqual(props["steer_note"]["type"], "string")
        self.assertEqual(schema["required"], ["approve"])

        # Never requests secrets, credentials, tokens, or passwords
        prop_names = {k.lower() for k in props}
        for forbidden in ("password", "secret", "token", "api_key", "credential", "credentials"):
            self.assertNotIn(forbidden, prop_names)

        # Missing contribution raises ValueError; private blocked in public_only
        with self.assertRaises(ValueError):
            mcp_server.build_spec_elicitation(self.root, "contribution-does-not-exist")
        with self.assertRaises(PermissionError):
            mcp_server.build_spec_elicitation(
                self.root, "contribution-acme-core-issue-8", public_only=True,
            )


if __name__ == "__main__":
    unittest.main()
