"""Phase 32 end-to-end integration tests across Phases 28–32 seams."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import subprocess
import tempfile
import time
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import (
    agent,
    backup,
    chatops,
    cli,
    config,
    db,
    devcontainer,
    frontmatter,
    isolation,
    models,
    objects,
    otel,
    safety,
    spec,
    spend,
    ui,
    ui_server,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(code: Path) -> None:
    code.mkdir(parents=True, exist_ok=True)
    _git(code, "init", "-b", "main")
    _git(code, "config", "user.email", "test@example.com")
    _git(code, "config", "user.name", "Test User")
    (code / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
    (code / "test_app.py").write_text(
        "import unittest\nfrom app import greet\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_greet(self):\n"
        "        self.assertEqual(greet(), 'hello')\n",
        encoding="utf-8",
    )
    _git(code, "add", ".")
    _git(code, "commit", "-m", "init")


class Phase32IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ws"
        for folder in (
            "projects", "tasks", "documents", "meetings",
            "repos", "contributions", "actors",
        ):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        db.init_db(self.root)
        chatops.clear_replay_cache()

    def _seed_repo_and_spec(self, code: Path | None = None, *, extra_repo: dict | None = None) -> str:
        repo_meta: dict = {
            "id": "repo-demo",
            "type": "repo",
            "title": "Demo",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "status": "active",
            "kind": "own",
            "default_branch": "main",
        }
        if code is not None:
            repo_meta["code_path"] = str(code)
        if extra_repo:
            repo_meta.update(extra_repo)
        (self.root / "context/repos/demo.md").write_text(
            frontmatter.dumps(repo_meta, "# Demo\n"),
            encoding="utf-8",
        )
        cid = "contribution-demo-issue-1"
        body = (
            "# Add greeting suffix\n\n"
            "Update `app.py` to support an optional greeting suffix and add unit tests covering "
            "both default and custom suffix behavior so callers can format friendly greetings.\n\n"
            "## Acceptance criteria\n"
            "- [ ] `greet()` still returns `'hello'` with no arguments.\n"
            "- [ ] `greet('world')` returns `'hello world'`.\n\n"
            "## Plan\n"
            "1. Update `app.py` to accept an optional `name` argument.\n"
            "2. Add a test in `test_app.py` asserting `greet('world') == 'hello world'`.\n"
        )
        cmeta = {
            "id": cid,
            "type": "contribution",
            "title": "Add greeting suffix",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "repo": "repo-demo",
            "kind": "issue",
            "number": 1,
            "role": "author",
            "state": "open",
            "visibility": "public",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/demo-issue-1.md").write_text(
            frontmatter.dumps(cmeta, body),
            encoding="utf-8",
        )
        db.init_db(self.root)
        return cid

    def test_phase28b_cli_executor_passes_root_contrib_progress_and_records_telemetry(self) -> None:
        code = Path(self._tmp.name) / "code"
        _init_git_repo(code)
        cid = self._seed_repo_and_spec(
            code,
            extra_repo={
                "executor": "cli",
                "executor_command": "echo simulated-cli {prompt_file}",
                "trust_checks": "host",
                "checks": "",
                "allow_test_edits": "true",
                "slop_gate": "false",
            },
        )
        spec.approve(self.root, cid)

        captured_kwargs: dict = {}

        def _fake_cli_exec(worktree: Path, _prompt: str, _repo_meta: dict, **kwargs):
            captured_kwargs.update(kwargs)
            cb = kwargs.get("on_progress")
            if callable(cb):
                cb("tool: edit (app.py)")
            (worktree / "app.py").write_text(
                "def greet(name=''):\n    return f'hello {name}'.strip()\n",
                encoding="utf-8",
            )
            (worktree / "test_suffix.py").write_text(
                "import unittest\nfrom app import greet\n\n"
                "class S(unittest.TestCase):\n"
                "    def test_suffix(self):\n"
                "        self.assertEqual(greet('world'), 'hello world')\n",
                encoding="utf-8",
            )
            ndjson = "\n".join([
                json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done"}]}}),
                json.dumps({
                    "type": "result",
                    "subtype": "success",
                    "usage": {
                        "input_tokens": 1200,
                        "cache_read_input_tokens": 400,
                        "output_tokens": 350,
                    },
                    "total_cost_usd": 0.0123,
                }),
            ])
            return True, ndjson, "host"

        progress_lines: list[str] = []
        with patch("ctx.executor.run_cli_executor", side_effect=_fake_cli_exec):
            res = agent.build(self.root, cid, progress=progress_lines.append)

        self.assertTrue(res["commit"])
        self.assertEqual(captured_kwargs.get("root"), self.root)
        self.assertEqual(captured_kwargs.get("contribution"), cid)
        self.assertTrue(callable(captured_kwargs.get("on_progress")))
        self.assertTrue(any("tool: edit (app.py)" in line for line in progress_lines))

        ledger_lines = spend.ledger_path(self.root).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(ledger_lines), 1)
        entry = json.loads(ledger_lines[0])
        self.assertEqual(entry["provider"], "cli")
        self.assertEqual(entry["prompt_tokens"], 1200)
        self.assertEqual(entry["completion_tokens"], 350)
        self.assertEqual(entry["cached_tokens"], 400)
        self.assertAlmostEqual(entry["cost_usd"], 0.0123, places=6)
        self.assertTrue(entry["provider_reported"])
        self.assertFalse(entry["estimated"])

    def test_phase29b_devcontainer_isolation_and_snapshot_choices(self) -> None:
        self.assertIn("devcontainer", isolation.ISOLATION_MODES)
        adapter = isolation.adapter_for("devcontainer")
        self.assertIsInstance(adapter, devcontainer.DevcontainerIsolationAdapter)
        self.assertIs(adapter, isolation.adapter_for_isolation("devcontainer"))
        self.assertTrue(safety.checks_trusted({"checks_isolation": "devcontainer"}))

        self._seed_repo_and_spec()
        snap = ui.snapshot(self.root)
        self.assertIn("devcontainer", snap["choices"]["checks_isolation"])
        provider_ids = {p["id"] for p in snap["choices"]["model_provider"]}
        self.assertIn("gemini", provider_ids)
        self.assertIn("lmstudio", provider_ids)

        status, body, _ct = ui.dispatch(
            self.root, "POST", "/api/repo", {},
            {"id": "repo-demo", "checks_isolation": "devcontainer"},
            token_ok=True,
        )
        self.assertEqual(status, 200, body)
        _p, rmeta, _b = objects.find(self.root, "repo", "repo-demo")
        self.assertEqual(rmeta["checks_isolation"], "devcontainer")

    def test_phase31a_models_complete_emits_otel_span_and_never_breaks_on_error(self) -> None:
        with patch("ctx.models._check_url", side_effect=lambda u, **_kw: u.rstrip("/")):
            otel.save_otel_config(
                self.root,
                enabled=True,
                endpoint="https://otel.example.com/v1/traces",
                service_name="stead-test",
            )
        settings = {
            "provider": "openai",
            "name": "gpt-4.1-mini",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "",
            "_root": str(self.root),
            "_role": "build",
        }
        fake_resp = {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 42, "completion_tokens": 8},
        }
        exported: list[dict] = []
        with patch("ctx.otel.export_span", side_effect=lambda _r, span: exported.append(span) or {"ok": True}):
            out = models.complete("hi", settings, transport=lambda _b, _s: fake_resp)
        self.assertEqual(out, "ok")
        self.assertEqual(len(exported), 1)
        span_attrs = {
            a["key"]: a["value"]
            for a in exported[0]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]
        }
        self.assertEqual(span_attrs["gen_ai.system"]["stringValue"], "openai")
        self.assertEqual(span_attrs["gen_ai.request.model"]["stringValue"], "gpt-4.1-mini")
        self.assertEqual(span_attrs["gen_ai.usage.input_tokens"]["intValue"], "42")

        # Telemetry exceptions must never abort a model call.
        with patch("ctx.otel.export_span", side_effect=RuntimeError("collector down")):
            out2 = models.complete("hi again", settings, transport=lambda _b, _s: fake_resp)
        self.assertEqual(out2, "ok")

    def test_phase30a_mcp_stateless_headers_and_pwa_manifest(self) -> None:
        status, body, ct = ui.dispatch(
            self.root, "POST", "/mcp", {}, {},
            token_ok=True,
            headers={"Mcp-Method": "tools/list"},
        )
        self.assertEqual(status, 200, body)
        self.assertIn("application/json", ct)
        parsed = json.loads(body.decode("utf-8"))
        tool_names = {t["name"] for t in parsed["result"]["tools"]}
        self.assertIn("context_search", tool_names)
        self.assertIn("slop_check", tool_names)

        m_status, m_body, m_ct = ui.dispatch(
            self.root, "GET", "/manifest.webmanifest", {}, None, token_ok=False,
        )
        self.assertEqual(m_status, 200)
        self.assertIn("application/manifest+json", m_ct)
        manifest = json.loads(m_body.decode("utf-8"))
        self.assertEqual(manifest["name"], "Stead")
        self.assertEqual(manifest["display"], "standalone")
        page = ui.render_page()
        self.assertIn("/manifest.webmanifest", page)
        self.assertIsNone(re.search(r"<link\s+[^>]*href=", page, re.I))
        self.assertNotIn("http://", page)

    def test_phase31b_chatops_route_enforces_https_and_crypto_signatures(self) -> None:
        self.assertIn("/api/chatops", ui_server.ADMIN_ONLY_PATHS)
        self._seed_repo_and_spec()

        # Plaintext HTTP unconditionally refused even with valid headers
        st, body, _ct = ui.dispatch(
            self.root, "POST", "/api/chatops", {},
            {"provider": "slack", "action": "status"},
            token_ok=True, tls_enabled=False,
        )
        self.assertEqual(st, 403, body)

        # HTTPS without valid signature refused
        st2, body2, _ct = ui.dispatch(
            self.root, "POST", "/api/chatops", {},
            {"provider": "slack", "action": "status"},
            token_ok=True, tls_enabled=True,
        )
        self.assertEqual(st2, 403, body2)

        # HTTPS with valid Slack HMAC signature succeeds
        payload = {"provider": "slack", "action": "status", "target_id": "contribution-demo-issue-1"}
        raw_body = json.dumps(payload).encode("utf-8")
        ts = str(int(time.time()))
        secret = "test_slack_secret_123456"
        sig = "v0=" + hmac.new(
            secret.encode("utf-8"), f"v0:{ts}:".encode() + raw_body, hashlib.sha256,
        ).hexdigest()
        with patch.dict(os.environ, {"STEAD_SLACK_SIGNING_SECRET": secret}):
            st3, body3, _ct = ui.dispatch(
                self.root, "POST", "/api/chatops", {}, payload,
                token_ok=True,
                tls_enabled=True,
                headers={"X-Slack-Signature": sig, "X-Slack-Request-Timestamp": ts},
                raw_body=raw_body,
            )
        self.assertEqual(st3, 200, body3)
        data = json.loads(body3.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["action"], "status")
        self.assertEqual(data["target"]["id"], "contribution-demo-issue-1")

    def test_phase31b_capture_hook_accepts_linear_signature_and_ingests_issue(self) -> None:
        self._seed_repo_and_spec(
            extra_repo={"tracker": "linear", "tracker_project": "ENG"},
        )
        token = config.set_hook_token(self.root)
        linear_payload = {
            "action": "create",
            "type": "Issue",
            "url": "https://linear.app/acme/issue/ENG-42",
            "data": {
                "id": "lin-42",
                "identifier": "ENG-42",
                "title": "Fix webhook ingestion",
                "description": "Handle Linear HMAC signatures cleanly.",
                "state": {"type": "started", "name": "In Progress"},
                "team": {"key": "ENG"},
                "url": "https://linear.app/acme/issue/ENG-42",
            },
        }
        raw = json.dumps(linear_payload).encode("utf-8")
        lin_sig = hmac.new(token.encode("utf-8"), raw, hashlib.sha256).hexdigest()

        sent: list[tuple[int, bytes, str]] = []
        handler = object.__new__(ui_server.CockpitHandler)
        handler.server = types.SimpleNamespace(root=self.root)
        handler.headers = {
            "Content-Length": str(len(raw)),
            "Linear-Signature": lin_sig,
            "Linear-Delivery": "deliv-eng-42",
        }
        handler.rfile = io.BytesIO(raw)
        handler._send = lambda st, body, ct, **_kw: sent.append((st, body, ct))
        handler._reject = lambda st, msg, **_kw: sent.append((st, json.dumps({"error": msg}).encode(), "application/json"))

        handler._capture_hook()
        self.assertEqual(len(sent), 1)
        st, body, _ct = sent[0]
        self.assertEqual(st, 200, body)
        resp = json.loads(body.decode("utf-8"))
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["event"], "webhook_linear")
        self.assertTrue(resp["tracker"]["ok"])
        self.assertEqual(resp["tracker"]["external_key"], "ENG-42")
        self.assertIsNotNone(objects.find(self.root, "contribution", resp["tracker"]["contribution"]))

    def test_cli_and_cockpit_parity_for_acp_stack_exports_sarif_bench_backup_integrations(self) -> None:
        cid = self._seed_repo_and_spec()

        # 1. ACP check (CLI + Cockpit)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "acp", "check", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["ok"])
        st, body, _ = ui.dispatch(self.root, "POST", "/api/acp/check", {}, {}, token_ok=True)
        self.assertEqual(st, 200, body)
        self.assertTrue(json.loads(body.decode("utf-8"))["ok"])

        # 2. spec split --dag --stack + stead stack status + GET /api/stack
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(self.root), "spec", "split",
                "--contribution", cid, "--deterministic", "--dag", "--stack", "--json",
            ])
        self.assertEqual(rc, 0)
        split_res = json.loads(buf.getvalue())
        self.assertGreaterEqual(len(split_res["slices"]), 2)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "stack", "status", "--json"])
        self.assertEqual(rc, 0)
        st_stack, body_stack, _ = ui.dispatch(self.root, "GET", "/api/stack", {}, None, token_ok=False)
        self.assertEqual(st_stack, 200, body_stack)
        self.assertTrue(json.loads(body_stack.decode("utf-8"))["ok"])

        # 3. mcp export --target + GET /api/mcp/export?target=...
        exp_dir = Path(self._tmp.name) / "exports"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(self.root), "mcp", "export",
                "--target", "all", "--out", str(exp_dir), "--json",
            ])
        self.assertEqual(rc, 0)
        self.assertTrue((exp_dir / "CLAUDE.md").is_file())
        self.assertTrue((exp_dir / "GEMINI.md").is_file())
        st_exp, body_exp, _ = ui.dispatch(
            self.root, "GET", "/api/mcp/export", {"target": "claude"}, None, token_ok=False,
        )
        self.assertEqual(st_exp, 200, body_exp)
        self.assertEqual(json.loads(body_exp.decode("utf-8"))["filename"], "CLAUDE.md")

        # 4. --format sarif on slop, test-quality, and doctor
        sample_py = Path(self._tmp.name) / "bad.py"
        sample_py.write_text("def f():\n    try:\n        pass\n    except:\n        pass\n", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["--root", str(self.root), "slop", "--path", str(sample_py), "--format", "sarif"])
        slop_sarif = json.loads(buf.getvalue())
        self.assertEqual(slop_sarif["version"], "2.1.0")
        self.assertGreaterEqual(len(slop_sarif["runs"][0]["results"]), 1)

        sample_test = Path(self._tmp.name) / "test_hollow.py"
        sample_test.write_text("def test_noop():\n    assert True\n", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["--root", str(self.root), "test-quality", "--path", str(sample_test), "--format", "sarif"])
        tq_sarif = json.loads(buf.getvalue())
        self.assertEqual(tq_sarif["version"], "2.1.0")
        self.assertGreaterEqual(len(tq_sarif["runs"][0]["results"]), 1)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "doctor", "--format", "sarif"])
        self.assertEqual(rc, 0)
        doc_sarif = json.loads(buf.getvalue())
        self.assertEqual(doc_sarif["version"], "2.1.0")

        # 5. context bench + GET/POST /api/context/bench
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "context", "bench", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["passed"])
        st_b, body_b, _ = ui.dispatch(self.root, "GET", "/api/context/bench", {}, None, token_ok=False)
        self.assertEqual(st_b, 200, body_b)
        self.assertTrue(json.loads(body_b.decode("utf-8"))["passed"])

        # 6. backup --encrypt / restore --passphrase-env
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STEAD_TEST_PASSPHRASE", None)
            with self.assertRaises(SystemExit) as ctx_err:
                cli.main([
                    "--root", str(self.root), "backup",
                    "--encrypt", "--passphrase-env", "STEAD_TEST_PASSPHRASE",
                ])
            self.assertIn("STEAD_TEST_PASSPHRASE", str(ctx_err.exception))

        if backup.encryption_available():
            enc_out = Path(self._tmp.name) / "enc.zip.enc"
            restore_dir = Path(self._tmp.name) / "restored"
            with patch.dict(os.environ, {"STEAD_TEST_PASSPHRASE": "correct-horse-battery"}):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.main([
                        "--root", str(self.root), "backup",
                        "--out", str(enc_out), "--encrypt",
                        "--passphrase-env", "STEAD_TEST_PASSPHRASE", "--json",
                    ])
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(buf.getvalue())["encrypted"])
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = cli.main([
                        "--root", str(restore_dir), "restore", str(enc_out),
                        "--passphrase-env", "STEAD_TEST_PASSPHRASE", "--json",
                    ])
                self.assertEqual(rc2, 0)
                self.assertTrue(json.loads(buf2.getvalue())["encrypted"])

        # 7. integrations raycast/bookmarklet + GET /api/integrations
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "integrations", "raycast", "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("@raycast.title", json.loads(buf.getvalue())["capture"])

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "integrations", "bookmarklet", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["bookmarklet"].startswith("javascript:"))

        st_i, body_i, _ = ui.dispatch(self.root, "GET", "/api/integrations", {}, None, token_ok=False)
        self.assertEqual(st_i, 200, body_i)
        idata = json.loads(body_i.decode("utf-8"))
        self.assertTrue(idata["ok"])
        self.assertTrue(idata["bookmarklet"].startswith("javascript:"))


if __name__ == "__main__":
    unittest.main()
