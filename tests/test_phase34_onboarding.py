"""Phase 34A tests: Day-0 onboarding backend, CLI auto-bootstrap, executable resolution & packaging."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import unittest.mock as mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ctx import (
    __version__,
    acp_server,
    chatops,
    cli,
    commands,
    config,
    db,
    demo,
    mcp_server,
    objects,
    onboard,
    otel,
    ui,
    ui_routes,
    ui_snapshot,
)


def _init_git_repo(repo_dir: Path, *, remote_url: str = "", branch: str = "main") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(
        ["git", "init", "-b", branch],
        cwd=str(repo_dir),
        check=True,
        capture_output=True,
        env=env,
    )
    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo_dir), check=True, capture_output=True, env=env)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(repo_dir),
        check=True,
        capture_output=True,
        env=env,
    )
    if remote_url:
        subprocess.run(
            ["git", "remote", "add", "origin", remote_url],
            cwd=str(repo_dir),
            check=True,
            capture_output=True,
            env=env,
        )


class AutoBootstrapDay0Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def test_ensure_workspace_ready_and_ui_ensure_index_seed_factories_and_db_idempotently(self) -> None:
        ws = self.base / "empty-ui"
        ws.mkdir()
        self.assertFalse((ws / "factories").exists())
        self.assertFalse(db.db_path(ws).exists())

        ui.ensure_index(ws)
        self.assertTrue(db.db_path(ws).exists())
        self.assertTrue(any((ws / "factories").glob("*/FACTORY.md")))

        # Record a run row and ensure calling ensure_index again does NOT rebuild state.db
        conn = db.connect(ws)
        try:
            conn.execute(
                "INSERT INTO runs (factory, task_ref, prompt_version, mode, output, verdict, created) "
                "VALUES ('weekly-contribution-digest', 'digest', 'v1', 'shadow', 'keep', 'pending', '2026-12-01T00:00:00Z')"
            )
            conn.commit()
        finally:
            conn.close()

        ui.ensure_index(ws)
        conn = db.connect(ws)
        try:
            count = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

    def test_welcome_succeeds_in_brand_new_empty_directory(self) -> None:
        ws = self.base / "empty-welcome"
        ws.mkdir()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(ws), "welcome", "--title", "Fresh App"])
        self.assertEqual(rc, 0)
        self.assertTrue(db.db_path(ws).exists())
        self.assertTrue(any((ws / "factories").glob("*/FACTORY.md")))
        self.assertIsNotNone(objects.find(ws, "project", "project-fresh-app"))
        self.assertIn("welcome project-fresh-app", buf.getvalue())

    def test_onboard_succeeds_in_brand_new_empty_directory(self) -> None:
        ws = self.base / "empty-onboard"
        ws.mkdir()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(ws), "onboard", "--title", "Onboard App", "--method", "builtin"])
        self.assertEqual(rc, 0)
        self.assertTrue(db.db_path(ws).exists())
        self.assertTrue(any((ws / "factories").glob("*/FACTORY.md")))
        self.assertIsNotNone(objects.find(ws, "project", "project-onboard-app"))

    def test_demo_succeeds_in_brand_new_empty_directory(self) -> None:
        ws = self.base / "empty-demo"
        ws.mkdir()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(ws), "demo", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["ok"])
        self.assertTrue(data["demo_mode"])
        self.assertTrue(db.db_path(ws).exists())
        self.assertTrue(any((ws / "factories").glob("*/FACTORY.md")))


class ExecutableResolutionAndAcpConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ws"
        self.root.mkdir()
        db.init_db(self.root)

    def test_resolve_stead_command_prefers_explicit_then_stead_bin_then_sys_executable(self) -> None:
        self.assertEqual(mcp_server.resolve_stead_command("python"), ("python", ["-m", "stead"]))
        self.assertEqual(mcp_server.resolve_stead_command("  py  "), ("py", ["-m", "stead"]))

        with mock.patch.object(shutil, "which", return_value="/opt/homebrew/bin/stead"):
            cmd, prefix = mcp_server.resolve_stead_command()
            self.assertEqual(cmd, "/opt/homebrew/bin/stead")
            self.assertEqual(prefix, [])

            cfg = mcp_server.generate_client_config(self.root, "claude-code")
            self.assertEqual(cfg["command"], "/opt/homebrew/bin/stead")
            self.assertEqual(cfg["args"], ["--root", str(self.root.resolve()), "mcp"])

        with mock.patch.object(shutil, "which", return_value=None):
            cmd, prefix = mcp_server.resolve_stead_command()
            self.assertEqual(cmd, sys.executable or "python3")
            self.assertEqual(prefix, ["-m", "stead"])

            cfg = mcp_server.generate_client_config(self.root, "cursor", allow_writes=True)
            self.assertEqual(cfg["command"], sys.executable or "python3")
            self.assertEqual(
                cfg["args"],
                ["-m", "stead", "--root", str(self.root.resolve()), "mcp", "--allow-writes"],
            )

    def test_acp_generate_client_config_cli_and_route(self) -> None:
        with mock.patch.object(shutil, "which", return_value="/usr/local/bin/stead"):
            zed = acp_server.generate_client_config(
                self.root, "zed", public_only=True, use_model=True,
            )
            self.assertEqual(zed["client"], "zed")
            self.assertEqual(zed["format"], "json")
            self.assertEqual(zed["command"], "/usr/local/bin/stead")
            self.assertEqual(
                zed["args"],
                ["--root", str(self.root.resolve()), "acp", "--public-only", "--use-model"],
            )
            parsed_zed = json.loads(zed["snippet"])
            self.assertIn("agent_servers", parsed_zed)
            self.assertEqual(parsed_zed["agent_servers"]["stead"]["command"], "/usr/local/bin/stead")
            self.assertEqual(parsed_zed["agent_servers"]["stead"]["args"], zed["args"])

            for client in ("jetbrains", "neovim", "generic"):
                with self.subTest(client=client):
                    cfg = acp_server.generate_client_config(self.root, client)
                    self.assertEqual(cfg["format"], "json")
                    parsed = json.loads(cfg["snippet"])
                    self.assertIn("acpServers", parsed)
                    self.assertEqual(parsed["acpServers"]["stead"]["args"], cfg["args"])

            with self.assertRaises(ValueError):
                acp_server.generate_client_config(self.root, "unknown-editor")

            # CLI `stead acp config`
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([
                    "--root", str(self.root), "acp", "config",
                    "--client", "zed", "--public-only", "--use-model", "--json",
                ])
            self.assertEqual(rc, 0)
            cli_data = json.loads(buf.getvalue())
            self.assertEqual(cli_data["client"], "zed")
            self.assertIn("--public-only", cli_data["args"])
            self.assertIn("--use-model", cli_data["args"])

            buf_text = io.StringIO()
            with redirect_stdout(buf_text):
                rc = cli.main(["--root", str(self.root), "acp", "config", "--client", "neovim"])
            self.assertEqual(rc, 0)
            self.assertIn("acpServers", json.loads(buf_text.getvalue()))

            # HTTP GET /api/acp/config
            st, raw, _ct = ui_routes.dispatch_request(
                self.root,
                "GET",
                "/api/acp/config",
                {"client": "jetbrains", "public_only": "1", "use_model": "true"},
                None,
                token_ok=True,
            )
            self.assertEqual(st, 200)
            api_data = json.loads(raw.decode("utf-8"))
            self.assertTrue(api_data["ok"])
            self.assertEqual(api_data["client"], "jetbrains")
            self.assertIn("--public-only", api_data["args"])
            self.assertIn("--use-model", api_data["args"])

            st_bad, _raw_bad, _ct_bad = ui_routes.dispatch_request(
                self.root, "GET", "/api/acp/config", {"client": "invalid"}, None, token_ok=True,
            )
            self.assertEqual(st_bad, 400)

    def test_cli_prog_adapts_to_stead_script_vs_module_invocation(self) -> None:
        with mock.patch.object(sys, "argv", ["/opt/homebrew/bin/stead"]):
            self.assertEqual(cli._cli_prog(), "stead")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([])
            self.assertEqual(rc, 0)
            self.assertIn("  stead ui", buf.getvalue())
            self.assertNotIn("python -m stead", buf.getvalue())

            buf_init = io.StringIO()
            with redirect_stdout(buf_init):
                cli.cmd_init(self.root)
            self.assertIn("  stead ui", buf_init.getvalue())

            buf_welcome = io.StringIO()
            with redirect_stdout(buf_welcome):
                cli.main(["--root", str(self.root), "welcome", "--title", "Prog Test"])
            self.assertIn("stead ui", buf_welcome.getvalue())
            self.assertNotIn("python -m stead ui", buf_welcome.getvalue())

        with mock.patch.object(sys, "argv", ["/usr/bin/python3", "-m", "stead"]):
            self.assertEqual(cli._cli_prog(), "python -m stead")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([])
            self.assertEqual(rc, 0)
            self.assertIn("  python -m stead ui", buf.getvalue())


class SourceCheckoutGuardAndDefaultWorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.cfg_dir = self.base / "user_cfg"
        self.ws = self.base / "ws"
        self.ws.mkdir()

    def test_config_save_and_choose_preserve_otel_and_chatops(self) -> None:
        otel.save_otel_config(
            self.ws, enabled=True, endpoint="https://otel.example.com/v1/traces", service_name="stead-x",
        )
        chatops.save_chatops_config(self.ws, enabled=False)

        config.choose(self.ws, "single")
        raw = config.read_raw(self.ws)
        self.assertIn("otel", raw)
        self.assertEqual(raw["otel"]["service_name"], "stead-x")
        self.assertIn("chatops", raw)
        self.assertEqual(raw["chatops"]["enabled"], False)

    def test_is_stead_source_checkout_and_workspace_info(self) -> None:
        fake_src = self.base / "fake-stead"
        (fake_src / "ctx").mkdir(parents=True)
        (fake_src / "stead").mkdir(parents=True)
        (fake_src / "ctx" / "cli.py").write_text("# cli\n", encoding="utf-8")
        (fake_src / "pyproject.toml").write_text("[project]\nname='stead'\n", encoding="utf-8")
        (fake_src / "stead" / "__main__.py").write_text("# main\n", encoding="utf-8")

        self.assertTrue(onboard.is_stead_source_checkout(fake_src))
        self.assertFalse(onboard.is_stead_source_checkout(self.ws))

        with mock.patch.dict(os.environ, {"STEAD_CONFIG_DIR": str(self.cfg_dir)}):
            self.assertTrue(ui_snapshot._workspace_info(fake_src, shared=False)["is_source_checkout"])
            self.assertFalse(ui_snapshot._workspace_info(fake_src, shared=True)["is_source_checkout"])
            self.assertFalse(ui_snapshot._workspace_info(self.ws, shared=False)["is_source_checkout"])

        # Source-checkout stderr warning when running inside checkout via cwd/walk with needs_welcome
        env = {"STEAD_CONFIG_DIR": str(self.cfg_dir), "STEAD_ROOT": ""}
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(Path, "cwd", return_value=fake_src):
            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = cli.main(["init"])
            self.assertEqual(rc, 0)
            self.assertIn("note: running inside the Stead source repository", err.getvalue())

        # Explicit --root does NOT emit the source-checkout warning
        with mock.patch.dict(os.environ, env, clear=False):
            out2 = io.StringIO()
            err2 = io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                rc = cli.main(["--root", str(fake_src), "init"])
            self.assertEqual(rc, 0)
            self.assertNotIn("running inside the Stead source repository", err2.getvalue())

    def test_post_welcome_and_cli_welcome_save_default(self) -> None:
        with mock.patch.dict(os.environ, {"STEAD_CONFIG_DIR": str(self.cfg_dir)}):
            # Default (save_default omitted) does not save default workspace
            st, raw, _ct = ui_routes.dispatch_request(
                self.ws, "POST", "/api/welcome", {},
                {"title": "Alpha", "deployment": "single"},
                token_ok=True,
            )
            self.assertEqual(st, 200)
            res = json.loads(raw.decode("utf-8"))
            self.assertFalse(res["saved_default"])
            self.assertIsNone(config.default_workspace_path())

            # With save_default=True saves default workspace and returns default_root
            ws2 = self.base / "ws2"
            ws2.mkdir()
            st2, raw2, _ct2 = ui_routes.dispatch_request(
                ws2, "POST", "/api/welcome", {},
                {"title": "Beta", "deployment": "single", "save_default": True},
                token_ok=True,
            )
            self.assertEqual(st2, 200)
            res2 = json.loads(raw2.decode("utf-8"))
            self.assertTrue(res2["saved_default"])
            self.assertEqual(res2["default_root"], str(ws2.resolve()))
            self.assertEqual(config.default_workspace_path(), ws2.resolve())

            # CLI `stead welcome --save-default`
            ws3 = self.base / "ws3"
            ws3.mkdir()
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(ws3), "welcome", "--title", "Gamma", "--save-default"])
            self.assertEqual(rc, 0)
            self.assertIn(f"default workspace saved: {ws3.resolve()}", buf.getvalue())
            self.assertEqual(config.default_workspace_path(), ws3.resolve())


class ProbeChecklistAndGitRemoteAutoDetectTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "ws"
        self.root.mkdir()
        db.init_db(self.root)

    def test_probe_environment_detects_podman_harnesses_and_lmstudio_provider(self) -> None:
        installed = {"git", "podman", "claude", "aider"}

        def fake_which(name: str) -> str | None:
            return f"/usr/bin/{name}" if name in installed else None

        def fake_loopback(url: str, timeout: float = 0.4):
            if "1234" in url:
                return {"data": [{"id": "qwen2.5-coder"}]}
            return None

        with mock.patch.object(shutil, "which", side_effect=fake_which), \
             mock.patch.object(onboard, "_probe_loopback_json", side_effect=fake_loopback):
            res = onboard.probe_environment(probe_local_models=True)
            self.assertTrue(res["tools"]["git"])
            self.assertTrue(res["tools"]["podman"])
            self.assertFalse(res["tools"]["docker"])

            by_bin = {h["binary"]: h for h in res["harnesses"]}
            self.assertEqual(set(by_bin.keys()), {"claude", "codex", "gemini", "opencode", "aider"})
            self.assertTrue(by_bin["claude"]["installed"])
            self.assertEqual(by_bin["claude"]["executor"], "claude-code")
            self.assertTrue(by_bin["aider"]["installed"])
            self.assertFalse(by_bin["codex"]["installed"])
            self.assertFalse(by_bin["gemini"]["installed"])
            self.assertFalse(by_bin["opencode"]["installed"])

            self.assertEqual(len(res["local_models"]), 1)
            self.assertEqual(res["local_models"][0]["provider"], "lmstudio")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "probe", "--no-models"])
            self.assertEqual(rc, 0)
            self.assertIn("harnesses: Claude Code, Aider", buf.getvalue())

    def test_onboarding_checklist_marks_model_done_when_cli_executor_bound(self) -> None:
        commands.cmd_repo_add(self.root, "Agent App", "https://github.com/acme/agent-app", "own", "active")
        snap0 = ui.snapshot(self.root)
        item0 = next(c for c in snap0["onboarding_checklist"] if c["id"] == "model")
        self.assertEqual(item0["title"], "Connect a model or agent")
        self.assertEqual(item0["detail"], "Configure an API/local model or bind a CLI agent harness.")
        self.assertFalse(item0["done"])

        # Setting executor to "builtin" still does not satisfy it
        ui.set_repo(self.root, "repo-acme-agent-app", {"executor": "builtin"})
        snap1 = ui.snapshot(self.root)
        item1 = next(c for c in snap1["onboarding_checklist"] if c["id"] == "model")
        self.assertFalse(item1["done"])

        # Binding a non-builtin CLI executor marks "model" checklist item done!
        ui.set_repo(self.root, "repo-acme-agent-app", {"executor": "cli"})
        snap2 = ui.snapshot(self.root)
        item2 = next(c for c in snap2["onboarding_checklist"] if c["id"] == "model")
        self.assertTrue(item2["done"])

    def test_detect_git_remote_metadata_and_set_repo_autofill(self) -> None:
        # Normalization edge cases
        self.assertEqual(
            ui._normalize_git_remote_url("git@github.com:acme/widget.git"),
            "https://github.com/acme/widget",
        )
        self.assertEqual(
            ui._normalize_git_remote_url("ssh://git@gitlab.com/team/sub/widget.git"),
            "https://gitlab.com/team/sub/widget",
        )
        self.assertEqual(
            ui._normalize_git_remote_url("https://user:secret@github.com/acme/widget.git"),
            "https://github.com/acme/widget",
        )
        self.assertEqual(ui._normalize_git_remote_url("http://github.com/acme/widget"), "")
        self.assertEqual(ui._normalize_git_remote_url("https://github.com/acme/bad url"), "")

        # Real temporary git repo with SSH remote and branch "develop"
        git_dir = self.base / "widget-checkout"
        _init_git_repo(git_dir, remote_url="git@github.com:acme/widget.git", branch="develop")
        detected = ui.detect_git_remote_metadata(git_dir)
        self.assertEqual(detected["url"], "https://github.com/acme/widget")
        self.assertEqual(detected["default_branch"], "develop")

        # Repo without url/default_branch gets auto-filled on set_repo(code_path=...)
        commands.cmd_repo_add(self.root, "Widget", None, "own", "active")
        res = ui.set_repo(self.root, "repo-widget", {"code_path": str(git_dir)})
        self.assertTrue(res["ok"])
        self.assertEqual(res.get("detected_url"), "https://github.com/acme/widget")
        self.assertEqual(res.get("detected_branch"), "develop")
        _p, meta, _b = objects.find(self.root, "repo", "repo-widget")
        self.assertEqual(meta["url"], "https://github.com/acme/widget")
        self.assertEqual(meta["default_branch"], "develop")

        # Existing url/default_branch is NOT overwritten when code_path changes
        git_dir2 = self.base / "other-checkout"
        _init_git_repo(git_dir2, remote_url="https://github.com/other/repo.git", branch="trunk")
        res2 = ui.set_repo(self.root, "repo-widget", {"code_path": str(git_dir2)})
        self.assertNotIn("detected_url", res2)
        self.assertNotIn("detected_branch", res2)
        _p2, meta2, _b2 = objects.find(self.root, "repo", "repo-widget")
        self.assertEqual(meta2["url"], "https://github.com/acme/widget")
        self.assertEqual(meta2["default_branch"], "develop")


class HomebrewFormulaAndDemoSubactionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ws"
        self.root.mkdir()

    def test_homebrew_formula_has_sha256_and_smoke_tests(self) -> None:
        formula = (Path(__file__).resolve().parents[1] / "deploy" / "homebrew" / "stead.rb").read_text(
            encoding="utf-8"
        )
        self.assertIsNotNone(re.search(r'^\s*sha256\s+"[0-9a-f]{64}"', formula, re.M))
        m_url = re.search(r'^\s*url\s+"[^"]+/v(\d+\.\d+\.\d+)\.tar\.gz"', formula, re.M)
        self.assertIsNotNone(m_url)
        ver = m_url.group(1)
        self.assertIn(f'assert_match "{ver}", shell_output("#{{bin}}/stead version")', formula)
        self.assertIn('system bin/"stead", "--root", testpath/"ws", "init"', formula)
        self.assertIn('system bin/"stead", "--root", testpath/"ws", "doctor"', formula)

    def test_package_version_matches_ctx_version(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        pkg_version = tomllib.loads((repo_root / "pyproject.toml").read_text("utf-8"))["project"]["version"]
        self.assertEqual(pkg_version, __version__)
        self.assertEqual(__version__, "0.6.5")

    def test_release_workflow_hardening_and_node24_actions(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        wf = (repo_root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

        self.assertIn("workflow_dispatch:", wf)
        self.assertIn("actions/upload-artifact@v7", wf)
        self.assertIn("actions/download-artifact@v8", wf)
        self.assertIn("docker/setup-qemu-action@v4", wf)
        self.assertIn("docker/setup-buildx-action@v4", wf)
        self.assertNotIn("@v3", wf)
        self.assertNotIn("artifact@v4", wf)

        self.assertIn("https://pypi.org/_/oidc/mint-token", wf)
        self.assertIn("gh release upload", wf)
        self.assertIn("--clobber", wf)

        # CodeQL actions/script-injection guard: never interpolate `${{ inputs.* }}` inside any `run:` block.
        in_run = False
        run_indent = 0
        for lineno, line in enumerate(wf.splitlines(), start=1):
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            if in_run:
                if stripped and indent <= run_indent:
                    in_run = False
                else:
                    self.assertNotRegex(
                        line,
                        r"\$\{\{\s*inputs\.",
                        f"release.yml:{lineno} interpolates inputs inside a run: block",
                    )
                    continue
            m_run = re.match(r"^\s*(?:-\s+)?run:\s*(.*)$", line)
            if m_run:
                val = m_run.group(1).strip()
                if val in ("|", "|-", "|+", ">", ">-", ">+"):
                    in_run = True
                    run_indent = line.index("run:")
                else:
                    self.assertNotRegex(
                        val,
                        r"\$\{\{\s*inputs\.",
                        f"release.yml:{lineno} interpolates inputs inside a run: block",
                    )

    def test_demo_seed_status_clear_positional_and_flag(self) -> None:
        # Initially off
        st0 = demo.demo_status(self.root)
        self.assertTrue(st0["ok"])
        self.assertFalse(st0["demo_mode"])
        self.assertEqual(st0["tracked_count"], 0)
        self.assertEqual(st0["files"], [])

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "demo", "status"])
        self.assertEqual(rc, 0)
        self.assertIn("off", buf.getvalue())

        # `stead demo seed --json`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "demo", "seed", "--json"])
        self.assertEqual(rc, 0)
        seeded = json.loads(buf.getvalue())
        self.assertTrue(seeded["demo_mode"])
        self.assertGreaterEqual(seeded["created_count"], 10)

        # `stead demo status --json`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "demo", "status", "--json"])
        self.assertEqual(rc, 0)
        st1 = json.loads(buf.getvalue())
        self.assertTrue(st1["ok"])
        self.assertTrue(st1["demo_mode"])
        self.assertGreaterEqual(st1["tracked_count"], 10)
        self.assertEqual(st1["tracked_count"], len(st1["files"]))

        # `stead demo clear` (positional)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "demo", "clear"])
        self.assertEqual(rc, 0)
        self.assertIn("demo workspace cleared", buf.getvalue())
        self.assertFalse(demo.demo_status(self.root)["demo_mode"])

        # `--clear` flag overrides positional and still works
        demo.seed_demo(self.root)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "demo", "--clear", "--json"])
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(buf.getvalue())["demo_mode"])


class OnboardingTighteningParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.cfg_dir = self.base / "user_cfg"
        self.ws = self.base / "ws"
        self.ws.mkdir()

    def test_resolve_root_skips_empty_source_checkout_when_default_workspace_saved(self) -> None:
        fake_src = self.base / "fake-stead"
        (fake_src / "ctx").mkdir(parents=True)
        (fake_src / "stead").mkdir(parents=True)
        (fake_src / "ctx" / "cli.py").write_text("# cli\n", encoding="utf-8")
        (fake_src / "pyproject.toml").write_text("[project]\nname='stead'\n", encoding="utf-8")
        (fake_src / "stead" / "__main__.py").write_text("# main\n", encoding="utf-8")
        # Simulate an accidental/empty state.db left in the source checkout
        (fake_src / "state.db").write_bytes(b"")

        env = {"STEAD_CONFIG_DIR": str(self.cfg_dir), "STEAD_ROOT": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            # Without a saved default, walk still lands on the source checkout
            p0, src0 = config.resolve_root(None, cwd=fake_src)
            self.assertEqual((p0, src0), (fake_src.resolve(), "walk"))

            # With a saved default workspace, empty source checkout yields to default
            config.save_default_workspace(self.ws)
            p1, src1 = config.resolve_root(None, cwd=fake_src)
            self.assertEqual((p1, src1), (self.ws.resolve(), "default"))

            # Explicit --root still targets the source checkout
            p2, src2 = config.resolve_root(str(fake_src), cwd=fake_src)
            self.assertEqual((p2, src2), (fake_src.resolve(), "flag"))

            # If the source checkout actually has a project, walk keeps honoring it
            (fake_src / "context" / "projects").mkdir(parents=True)
            (fake_src / "context" / "projects" / "real.md").write_text("---\nid: project-real\n---\n", encoding="utf-8")
            p3, src3 = config.resolve_root(None, cwd=fake_src)
            self.assertEqual((p3, src3), (fake_src.resolve(), "walk"))

    def test_workspace_use_create_flag_and_error_hint(self) -> None:
        new_ws = self.base / "brand-new-ws"
        self.assertFalse(new_ws.exists())
        env = {"STEAD_CONFIG_DIR": str(self.cfg_dir), "STEAD_ROOT": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(SystemExit) as cm:
                cli.main(["workspace", "use", str(new_ws)])
            self.assertIn("--create", str(cm.exception))
            self.assertFalse(new_ws.exists())

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["workspace", "use", str(new_ws), "--create"])
            self.assertEqual(rc, 0)
            self.assertTrue(new_ws.is_dir())
            self.assertEqual(config.default_workspace_path(), new_ws.resolve())
            self.assertIn(f"default workspace saved: {new_ws.resolve()}", buf.getvalue())

    def test_onboard_and_cli_repo_set_autodetect_git_remote_and_record_recent_workspace(self) -> None:
        git_dir = self.base / "sample-repo"
        _init_git_repo(git_dir, remote_url="git@github.com:acme/sample.git", branch="trunk")
        env = {"STEAD_CONFIG_DIR": str(self.cfg_dir), "STEAD_ROOT": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([
                    "--root", str(self.ws), "onboard",
                    "--title", "Sample", "--method", "builtin", "--path", str(git_dir),
                ])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("detected remote url: https://github.com/acme/sample", out)
            self.assertIn("detected default branch: trunk", out)

            _p, meta, _b = objects.find(self.ws, "repo", "repo-acme-sample")
            self.assertEqual(meta["url"], "https://github.com/acme/sample")
            self.assertEqual(meta["default_branch"], "trunk")
            self.assertIn(str(self.ws.resolve()), config.recent_workspaces())

            # CLI `stead repo set ID --path ...` auto-detects identically to Cockpit `ui.set_repo`
            git_dir2 = self.base / "cli-repo"
            _init_git_repo(git_dir2, remote_url="https://gitlab.com/team/cli-repo.git", branch="release")
            commands.cmd_repo_add(self.ws, "CLI Repo", None, "own", "active")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli.main([
                    "--root", str(self.ws), "repo", "set", "repo-cli-repo", "--path", str(git_dir2),
                ])
            self.assertEqual(rc2, 0)
            self.assertIn("detected remote url: https://gitlab.com/team/cli-repo", buf2.getvalue())
            self.assertIn("detected default branch: release", buf2.getvalue())
            _p2, meta2, _b2 = objects.find(self.ws, "repo", "repo-cli-repo")
            self.assertEqual(meta2["url"], "https://gitlab.com/team/cli-repo")
            self.assertEqual(meta2["default_branch"], "release")

    def test_mcp_and_acp_configs_include_actionable_config_hints(self) -> None:
        db.init_db(self.ws)
        for client in mcp_server.SUPPORTED_CLIENTS:
            cfg = mcp_server.generate_client_config(self.ws, client)
            self.assertTrue(cfg.get("config_hint"), f"missing config_hint for MCP client {client}")
        for client in acp_server.SUPPORTED_ACP_CLIENTS:
            cfg = acp_server.generate_client_config(self.ws, client)
            self.assertTrue(cfg.get("config_hint"), f"missing config_hint for ACP client {client}")

    def test_resolve_stead_command_absolutizes_relative_windows_cwd_hit(self) -> None:
        rel_cmd = self.base / "stead.cmd"
        rel_cmd.write_text("@echo off\n", encoding="utf-8")
        prev = os.getcwd()
        os.chdir(self.base)
        try:
            with mock.patch.object(shutil, "which", return_value=f".{os.sep}stead.cmd"):
                cmd, prefix = mcp_server.resolve_stead_command()
            self.assertEqual(cmd, str(rel_cmd.resolve()))
            self.assertEqual(prefix, [])
        finally:
            os.chdir(prev)

    def test_welcome_open_existing_workspace_and_restore_upload(self) -> None:
        import threading
        import urllib.request
        from ctx import backup, tasks, ui_server

        # Prepare an existing Stead workspace (simulate freshly cloned context/ with no state.db)
        existing_ws = self.base / "existing-ws"
        existing_ws.mkdir()
        db.init_db(existing_ws)
        self.assertEqual(
            cli.main(["--root", str(existing_ws), "project", "add", "--title", "Existing Project"]),
            0,
        )
        # Create a backup zip from existing_ws before removing state.db to test both paths
        archive_path = self.base / "existing-backup.zip"
        backup.create_backup(existing_ws, out_path=archive_path)
        (existing_ws / "state.db").unlink()

        empty_ws = self.base / "empty-ws"
        empty_ws.mkdir()
        db.init_db(empty_ws)
        not_a_ws = self.base / "random-dir"
        not_a_ws.mkdir()

        with mock.patch.object(config, "user_config_dir", return_value=self.cfg_dir):
            # Rejects non-workspace folder
            st_bad, body_bad, _ = ui.dispatch(
                empty_ws, "POST", "/api/workspace/open", {},
                {"path": str(not_a_ws)}, token_ok=True,
            )
            self.assertEqual(st_bad, 400)
            self.assertIn("does not look like an existing Stead workspace", body_bad.decode("utf-8"))

            # Rejects switching on shared server
            with mock.patch.object(ui, "shared_server", return_value=True):
                st_sh, _, _ = ui.dispatch(
                    empty_ws, "POST", "/api/workspace/open", {},
                    {"path": str(existing_ws)}, token_ok=True,
                )
                self.assertEqual(st_sh, 403)

            # Rejects switching while a background task is active
            fake_runner = tasks.TaskRunner(empty_ws)
            gate = threading.Event()
            fake_runner.start("build", "contribution-1", lambda _p: (gate.wait(2.0), {"ok": True})[1])
            try:
                st_busy, _, _ = ui.dispatch(
                    empty_ws, "POST", "/api/workspace/open", {},
                    {"path": str(existing_ws)}, token_ok=True, tasks=fake_runner,
                )
                self.assertEqual(st_busy, 409)
            finally:
                gate.set()
                fake_runner.wait_all(timeout=5.0)

            # Live CockpitServer switches root cleanly on POST /api/workspace/open and auto-inits state.db
            server = ui_server.CockpitServer(empty_ws, ("127.0.0.1", 0), "tok-open")
            srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
            srv_thread.start()
            try:
                port = server.server_address[1]
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/workspace/open",
                    data=json.dumps({"path": str(existing_ws), "save_default": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Ctx-Token": "tok-open"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    opened = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(opened["ok"])
                self.assertEqual(Path(opened["root"]), existing_ws.resolve())
                self.assertTrue((existing_ws / "state.db").is_file())
                self.assertEqual(server.root, existing_ws.resolve())

                # Subsequent snapshot serves the switched workspace's project
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/snapshot", timeout=5) as resp:
                    snap = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(snap["first_run"])
                self.assertTrue(any(p["title"] == "Existing Project" for p in snap["projects"]))

                # Restore from uploaded backup zip into a fresh empty workspace
                restore_ws = self.base / "restore-ws"
                restore_ws.mkdir()
                db.init_db(restore_ws)
                server.switch_root(restore_ws)

                boundary = "----SteadTestBoundary777"
                zip_bytes = archive_path.read_bytes()
                parts = (
                    f"--{boundary}\r\n"
                    'Content-Disposition: form-data; name="archive"; filename="existing-backup.zip"\r\n'
                    "Content-Type: application/zip\r\n\r\n"
                ).encode("utf-8") + zip_bytes + (
                    f"\r\n--{boundary}\r\n"
                    'Content-Disposition: form-data; name="force"\r\n\r\ntrue\r\n'
                    f"--{boundary}--\r\n"
                ).encode("utf-8")
                up_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/restore/upload",
                    data=parts,
                    headers={
                        "Content-Type": f"multipart/form-data; boundary={boundary}",
                        "X-Ctx-Token": "tok-open",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(up_req, timeout=10) as resp:
                    self.assertEqual(resp.status, 200)
                    restored = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(restored["ok"])
                self.assertGreaterEqual(restored["restored_files"], 1)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/snapshot", timeout=5) as resp:
                    snap2 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(any(p["title"] == "Existing Project" for p in snap2["projects"]))
            finally:
                server.tasks.wait_all(timeout=5.0)
                server.shutdown()
                server.server_close()
                srv_thread.join(timeout=5.0)


if __name__ == "__main__":
    unittest.main()
