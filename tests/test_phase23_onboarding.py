"""Phase 23 tests: GUI-first onboarding, demo workspace, env probe, and root discovery."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from ctx import cli, config, db, demo, onboard, ui, ui_routes


class DemoWorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db.init_db(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_seed_and_clear_demo_preserves_user_files(self) -> None:
        res = demo.seed_demo(self.root)
        self.assertTrue(res["ok"])
        self.assertTrue(res["demo_mode"])
        self.assertGreaterEqual(res["created_count"], 10)
        self.assertFalse(onboard.needs_welcome(self.root))
        self.assertTrue(config.demo_state(self.root)["enabled"])

        # Add a user-authored document alongside the demo workspace
        user_doc = self.root / "context" / "documents" / "my-real-note.md"
        user_doc.write_text(
            "---\nid: document-my-real-note\ntype: document\ntitle: Real Note\n"
            "created: 2026-12-01\nupdated: 2026-12-01\n---\n\nKeep me.\n",
            encoding="utf-8",
        )

        # Idempotent re-seed does not duplicate files
        res2 = demo.seed_demo(self.root)
        self.assertEqual(res2["created_count"], 0)

        # Clearing demo removes only tracked demo files and keeps user_doc
        cleared = demo.clear_demo(self.root)
        self.assertTrue(cleared["ok"])
        self.assertFalse(cleared["demo_mode"])
        self.assertGreaterEqual(cleared["removed_count"], 10)
        self.assertTrue(user_doc.is_file())
        self.assertFalse((self.root / "context" / "projects" / "stead-demo.md").exists())
        self.assertFalse((self.root / "inbox" / "demo-triage-idea.md").exists())
        self.assertFalse(config.demo_state(self.root)["enabled"])


class EnvironmentProbeTests(unittest.TestCase):
    def test_probe_detects_tools_and_mocked_loopback_models(self) -> None:
        def fake_loopback(url: str, timeout: float = 0.4):
            if "11434" in url:
                return {"models": [{"name": "llama3.2:latest"}, {"name": "qwen3:8b"}]}
            if "1234" in url:
                return {"data": [{"id": "qwen3-coder"}]}
            return None

        with mock.patch.object(onboard, "_probe_loopback_json", side_effect=fake_loopback):
            res = onboard.probe_environment(probe_local_models=True)
        self.assertIn("git", res["tools"])
        self.assertEqual(len(res["local_models"]), 2)
        self.assertEqual(res["local_models"][0]["provider"], "ollama")
        self.assertEqual(res["local_models"][0]["models"], ["llama3.2:latest", "qwen3:8b"])
        self.assertEqual(res["local_models"][1]["provider"], "lmstudio")
        self.assertEqual(res["local_models"][1]["models"], ["qwen3-coder"])

    def test_probe_rejects_non_loopback_url(self) -> None:
        self.assertIsNone(onboard._probe_loopback_json("https://example.com/api/tags"))


class RootResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cfg_dir = self.base / "user_cfg"
        self.ws_default = self.base / "ws_default"
        self.ws_walk = self.base / "ws_walk"
        self.ws_nested = self.ws_walk / "sub" / "dir"
        self.ws_env = self.base / "ws_env"
        self.ws_flag = self.base / "ws_flag"
        self.plain_dir = self.base / "plain"
        for d in (self.ws_default, self.ws_nested, self.ws_env, self.ws_flag, self.plain_dir):
            d.mkdir(parents=True, exist_ok=True)
        (self.ws_walk / "stead.json").write_text("{}", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resolve_root_precedence(self) -> None:
        env = {"STEAD_CONFIG_DIR": str(self.cfg_dir), "STEAD_ROOT": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            # 5. cwd fallback
            p, src = config.resolve_root(None, cwd=self.plain_dir)
            self.assertEqual((p, src), (self.plain_dir.resolve(), "cwd"))

            # 4. saved default workspace
            config.save_default_workspace(self.ws_default)
            p, src = config.resolve_root(None, cwd=self.plain_dir)
            self.assertEqual((p, src), (self.ws_default.resolve(), "default"))

            # 3. upward walk finds stead.json
            p, src = config.resolve_root(None, cwd=self.ws_nested)
            self.assertEqual((p, src), (self.ws_walk.resolve(), "walk"))

            # 2. STEAD_ROOT env beats walk & default
            with mock.patch.dict(os.environ, {"STEAD_ROOT": str(self.ws_env)}):
                p, src = config.resolve_root(None, cwd=self.ws_nested)
                self.assertEqual((p, src), (self.ws_env.resolve(), "env"))

                # 1. explicit --root beats STEAD_ROOT
                p, src = config.resolve_root(str(self.ws_flag), cwd=self.ws_nested)
                self.assertEqual((p, src), (self.ws_flag.resolve(), "flag"))

            self.assertTrue(config.clear_default_workspace())
            self.assertIsNone(config.default_workspace_path())


class CockpitOnboardingApiAndCliParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "ws"
        self.cfg_dir = Path(self.tmp.name) / "cfg"
        self.root.mkdir(parents=True)
        db.init_db(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _call(self, method: str, path: str, payload: dict | None = None, query: dict | None = None):
        status, body, _ct = ui_routes.dispatch_request(
            self.root, method, path, query or {}, payload, token_ok=True,
        )
        return status, json.loads(body.decode("utf-8"))

    def test_cockpit_demo_onboarding_and_workspace_endpoints(self) -> None:
        with mock.patch.dict(os.environ, {"STEAD_CONFIG_DIR": str(self.cfg_dir)}):
            # Snapshot initially shows first_run
            st, snap = self._call("GET", "/api/snapshot")
            self.assertEqual(st, 200)
            self.assertTrue(snap["first_run"])
            self.assertFalse(snap["demo_mode"])
            self.assertFalse(snap["onboarding_dismissed"])

            # Probe endpoint works locally
            st, probe = self._call("GET", "/api/onboard/probe", query={"models": "0"})
            self.assertEqual(st, 200)
            self.assertIn("tools", probe)
            self.assertEqual(probe["local_models"], [])

            # Seed demo via API
            st, seeded = self._call("POST", "/api/demo/seed", {})
            self.assertEqual(st, 200)
            self.assertTrue(seeded["demo_mode"])

            # Snapshot now reflects demo_mode + populated checklist
            st, snap = self._call("GET", "/api/snapshot")
            self.assertEqual(st, 200)
            self.assertFalse(snap["first_run"])
            self.assertTrue(snap["demo_mode"])
            by_id = {c["id"]: c for c in snap["onboarding_checklist"]}
            self.assertTrue(by_id["workspace"]["done"])
            self.assertTrue(by_id["spec"]["done"])
            self.assertTrue(by_id["wiki"]["done"])

            # Dismiss & re-show onboarding checklist
            st, res = self._call("POST", "/api/settings/onboarding", {"dismissed": True})
            self.assertEqual(st, 200)
            self.assertTrue(res["onboarding_dismissed"])
            st, snap = self._call("GET", "/api/snapshot")
            self.assertTrue(snap["onboarding_dismissed"])

            # Set & clear default workspace via API
            st, res = self._call("POST", "/api/workspace/default", {"action": "set"})
            self.assertEqual(st, 200)
            self.assertTrue(res["is_default"])
            st, res = self._call("POST", "/api/workspace/default", {"action": "clear"})
            self.assertEqual(st, 200)
            self.assertFalse(res["is_default"])

            # Clear demo via API
            st, cleared = self._call("POST", "/api/demo/clear", {})
            self.assertEqual(st, 200)
            self.assertFalse(cleared["demo_mode"])

    def test_shared_server_blocks_local_onboarding_endpoints(self) -> None:
        with mock.patch.object(ui, "shared_server", return_value=True):
            for method, path in (
                ("GET", "/api/onboard/probe"),
                ("POST", "/api/demo/seed"),
                ("POST", "/api/demo/clear"),
                ("POST", "/api/workspace/default"),
            ):
                st, _body = self._call(method, path, {})
                self.assertEqual(st, 403, f"expected 403 on shared server for {path}")

    def test_cli_parity_commands(self) -> None:
        with mock.patch.dict(os.environ, {"STEAD_CONFIG_DIR": str(self.cfg_dir)}):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "demo", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["demo_mode"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "probe", "--no-models", "--json"])
            self.assertEqual(rc, 0)
            self.assertIn("tools", json.loads(buf.getvalue()))

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "workspace", "use"])
            self.assertEqual(rc, 0)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "workspace", "show", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["is_default"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "settings", "onboarding", "--dismiss"])
            self.assertEqual(rc, 0)
            self.assertTrue(config.onboarding_dismissed(self.root))

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "settings", "onboarding", "--show"])
            self.assertEqual(rc, 0)
            self.assertFalse(config.onboarding_dismissed(self.root))

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "demo", "--clear", "--json"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(buf.getvalue())["demo_mode"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "workspace", "clear"])
            self.assertEqual(rc, 0)

            # Notify CLI + API + completion
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "notify", "set", "--desktop", "on", "--webhook-kind", "slack", "--webhook-url", "https://hooks.slack.com/services/T00/B00/XXXX"])
            self.assertEqual(rc, 0)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "notify", "show", "--json"])
            self.assertEqual(rc, 0)
            ninfo = json.loads(buf.getvalue())
            self.assertTrue(ninfo["desktop"])
            self.assertTrue(ninfo["webhook_set"])
            self.assertEqual(ninfo["webhook_kind"], "slack")
            self.assertNotIn("T00/B00", ninfo["webhook_redacted"])

            for sh in ("bash", "zsh", "fish", "powershell"):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.main(["completion", sh])
                self.assertEqual(rc, 0)
                self.assertIn("stead", buf.getvalue())

    def test_notify_payloads_and_delivery_mock(self) -> None:
        from ctx import notify
        slack = notify.format_webhook_payload("slack", "build_completed", "Done", "All green", {"repo": "acme"})
        self.assertIn("blocks", slack)
        discord = notify.format_webhook_payload("discord", "build_failed", "Failed", "Red", {"repo": "acme"})
        self.assertIn("embeds", discord)
        generic = notify.format_webhook_payload("generic", "spec_drafted", "Draft", "Ready")
        self.assertEqual(generic["source"], "stead")

        notify.save_notify_config(
            self.root, desktop=True, webhook_url="https://hooks.slack.com/services/A/B/C", webhook_kind="slack",
        )
        with mock.patch.object(notify, "_send_desktop", return_value=(True, "")), \
             mock.patch.object(notify, "_post_webhook", return_value=(True, "HTTP 200")):
            res = notify.test_notification(self.root)
        self.assertTrue(res["ok"])
        self.assertIn("desktop", res["delivered"])
        self.assertIn("webhook:slack", res["delivered"])

        # SSRF guard rejects private/loopback/metadata webhook targets
        for bad_url in (
            "https://127.0.0.1/hook",
            "https://169.254.169.254/latest/meta-data",
            "https://10.0.0.1/internal",
        ):
            with self.assertRaises(notify.NotifyError):
                notify.save_notify_config(self.root, webhook_url=bad_url)

    def test_task_runner_and_spend_cap_fire_notifications(self) -> None:
        from ctx import notify, spend, tasks
        events_seen: list[tuple[str, str]] = []

        def fake_send(root, event, title, message, **kwargs):
            events_seen.append((event, title))
            return {"ok": True, "delivered": [], "errors": []}

        runner = tasks.TaskRunner(self.root)
        with mock.patch.object(notify, "send_notification", side_effect=fake_send):
            tid = runner.start("draft", "spec-1", lambda _p: {"ok": True})
            for _ in range(50):
                snap = runner.get(tid)
                if snap and snap["status"] != "running":
                    break
                import time
                time.sleep(0.02)
            tid2 = runner.start("build", "spec-2", lambda _p: (_ for _ in ()).throw(RuntimeError("boom")))
            for _ in range(50):
                snap = runner.get(tid2)
                if snap and snap["status"] != "running":
                    break
                import time
                time.sleep(0.02)

            # Spend cap notification
            config.save_factory(self.root, {"max_spend_per_day_usd": 1.0})
            with self.assertRaises(spend.SpendCapError):
                spend.check_spend_caps(self.root, extra_usd=2.0)

        ev_names = [e[0] for e in events_seen]
        self.assertIn("spec_drafted", ev_names)
        self.assertIn("build_failed", ev_names)
        self.assertIn("spend_cap_warning", ev_names)


if __name__ == "__main__":
    unittest.main()
