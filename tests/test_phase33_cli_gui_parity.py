"""Phase 33A: Backend, CLI & Cockpit API parity tests.

Covers:
1. OpenTelemetry CLI (`stead otel [show|set]`), `include_prompts`, `GET /api/otel`,
   `POST /api/otel/config`, snapshot exposure, and admin-only RBAC.
2. ChatOps enable/disable config, CLI (`stead chatops [show|set]`), readiness status
   (`GET /api/chatops/status`), `POST /api/chatops/config`, disablement guard on
   `POST /api/chatops`, snapshot exposure, and admin-only RBAC.
3. Optional capability packs (`probe_optional_packs`) in `probe_environment`,
   `GET /api/onboard/probe`, and `snapshot()["optional_packs"]`.
4. Full `REPO_SAFETY_FIELDS` parity (`allow_tracker_comment`, `allow_tracker_transition`,
   `lsp_enabled`, `auto_publish`, `require_tests`, `slop_gate`,
   `tracker_in_progress_state`, `tracker_done_state`, `devcontainer_path`, `lsp_command`)
   and `choices["forge"]`.
5. `POST /api/backup` (`include_private_config`), `snapshot()["backups"]`, and
   `POST /api/restore` allowlist lookup + force gate + shared-server refusal.
6. `POST /api/mcp/export` write-to-repo and drift check via repo `code_path`.
7. SARIF 2.1.0 output on `GET /api/doctor`, `POST /api/slop/check` (including repo
   `diff_range` & `staged`), and `POST /api/test-quality`.
8. `POST /api/spec/split` passing both `dag=True` and `stack=True`.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from ctx import (
    backup,
    chatops,
    cli,
    commands,
    db,
    objects,
    onboard,
    otel,
    ui,
    ui_server,
)


def _seed_store(root: Path) -> None:
    for folder in (
        "projects", "tasks", "documents", "meetings",
        "repos", "contributions", "actors",
    ):
        (root / "context" / folder).mkdir(parents=True, exist_ok=True)
    (root / "inbox").mkdir(parents=True, exist_ok=True)
    db.init_db(root)


def _run_cli(root: Path, argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(["--root", str(root), *argv])
    return rc, buf.getvalue()


def _dispatch_json(
    root: Path,
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    payload: dict | None = None,
    session_role: str = "admin",
    tls_enabled: bool = False,
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, dict]:
    status, body, _ct = ui.dispatch(
        root,
        method,
        path,
        query or {},
        payload,
        token_ok=True,
        session_role=session_role,
        tls_enabled=tls_enabled,
        headers=headers,
        raw_body=raw_body,
    )
    return status, json.loads(body.decode("utf-8"))


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, capture_output=True, env=env)
    (repo_dir / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(repo_dir), check=True, capture_output=True, env=env)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(repo_dir),
        check=True,
        capture_output=True,
        env=env,
    )


class Phase33CliGuiParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve() / "workspace"
        self.root.mkdir(parents=True, exist_ok=True)
        _seed_store(self.root)
        chatops.clear_replay_cache()

    def test_otel_config_cli_routes_snapshot_and_rbac(self) -> None:
        # Default config includes include_prompts=False
        rc, out = _run_cli(self.root, ["otel", "--json"])
        self.assertEqual(rc, 0)
        cfg = json.loads(out)
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["endpoint"], "")
        self.assertEqual(cfg["service_name"], "stead")
        self.assertFalse(cfg["include_prompts"])

        # Saving enabled=False with empty endpoint succeeds cleanly
        saved_off = otel.save_otel_config(self.root, enabled=False, endpoint="", include_prompts=False)
        self.assertFalse(saved_off["enabled"])
        self.assertEqual(saved_off["endpoint"], "")
        self.assertFalse(saved_off["include_prompts"])

        # CLI `otel set` configures endpoint, service_name, headers_env, include_prompts
        with unittest.mock.patch.dict(os.environ, {"STEAD_OTEL_HDRS": "Authorization=Bearer secret"}, clear=False):
            rc, out = _run_cli(
                self.root,
                [
                    "otel", "set",
                    "--enable",
                    "--endpoint", "https://otel.example.com/v1/traces",
                    "--service-name", "stead-prod",
                    "--headers-env", "STEAD_OTEL_HDRS",
                    "--include-prompts",
                    "--json",
                ],
            )
            self.assertEqual(rc, 0)
            updated = json.loads(out)
            self.assertTrue(updated["enabled"])
            self.assertEqual(updated["endpoint"], "https://otel.example.com/v1/traces")
            self.assertEqual(updated["service_name"], "stead-prod")
            self.assertEqual(updated["headers_env"], "STEAD_OTEL_HDRS")
            self.assertTrue(updated["headers_set"])
            self.assertTrue(updated["include_prompts"])

            # GET /api/otel and snapshot()["otel"] reflect saved config
            status, get_data = _dispatch_json(self.root, "GET", "/api/otel")
            self.assertEqual(status, 200)
            self.assertTrue(get_data["ok"])
            self.assertEqual(get_data["otel"]["service_name"], "stead-prod")
            self.assertTrue(get_data["otel"]["include_prompts"])

            snap = ui.snapshot(self.root)
            self.assertEqual(snap["otel"]["endpoint"], "https://otel.example.com/v1/traces")
            self.assertTrue(snap["otel"]["include_prompts"])

        # POST /api/otel/config disables cleanly even when clearing endpoint
        status, post_data = _dispatch_json(
            self.root,
            "POST",
            "/api/otel/config",
            payload={"enabled": False, "endpoint": "", "include_prompts": False},
        )
        self.assertEqual(status, 200)
        self.assertTrue(post_data["ok"])
        self.assertFalse(post_data["otel"]["enabled"])
        self.assertEqual(post_data["otel"]["endpoint"], "")
        self.assertFalse(post_data["otel"]["include_prompts"])

        # SSRF endpoint rejected with 400
        status, err_data = _dispatch_json(
            self.root,
            "POST",
            "/api/otel/config",
            payload={"enabled": True, "endpoint": "http://169.254.169.254/v1/traces"},
        )
        self.assertEqual(status, 400)
        self.assertIn("error", err_data)

        # CLI `otel show` plain text output
        rc, text_out = _run_cli(self.root, ["otel", "show"])
        self.assertEqual(rc, 0)
        self.assertIn("include_prompts: off", text_out)

        # RBAC: admin-only in ui_server and direct dispatch
        self.assertIn("/api/otel", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/otel/config", ui_server.ADMIN_ONLY_PATHS)
        self.assertIsNotNone(ui_server.check_permission("editor", "GET", "/api/otel"))
        self.assertIsNotNone(ui_server.check_permission("viewer", "GET", "/api/otel"))
        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/otel/config"))
        self.assertIsNone(ui_server.check_permission("admin", "GET", "/api/otel"))
        self.assertIsNone(ui_server.check_permission("admin", "POST", "/api/otel/config"))
        status, _ = _dispatch_json(self.root, "GET", "/api/otel", session_role="editor")
        self.assertEqual(status, 403)

    def test_chatops_config_cli_status_disablement_guard_and_rbac(self) -> None:
        # Default config is enabled=True for backwards compatibility
        self.assertEqual(chatops.load_chatops_config(self.root), {"enabled": True})

        env = {
            "STEAD_SLACK_SIGNING_SECRET": "slack_secret_abc",
            "STEAD_TELEGRAM_SECRET_TOKEN": "t" * 20,
            "STEAD_DISCORD_PUBLIC_KEY": "a" * 64,
        }
        with unittest.mock.patch.dict(os.environ, env, clear=False):
            # CLI `chatops show --json`
            rc, out = _run_cli(self.root, ["chatops", "show", "--json"])
            self.assertEqual(rc, 0)
            st = json.loads(out)
            self.assertTrue(st["enabled"])
            self.assertTrue(st["slack_configured"])
            self.assertTrue(st["telegram_configured"])
            self.assertTrue(st["discord_configured"])
            self.assertIsInstance(st["discord_crypto_available"], bool)
            self.assertIsInstance(st["socket_mode_available"], bool)

            # GET /api/chatops/status & snapshot()["chatops"]
            status, get_st = _dispatch_json(
                self.root, "GET", "/api/chatops/status", tls_enabled=True,
            )
            self.assertEqual(status, 200)
            self.assertTrue(get_st["ok"])
            self.assertTrue(get_st["chatops"]["tls_enabled"])
            self.assertTrue(get_st["chatops"]["slack_configured"])

            snap = ui.snapshot(self.root, tls_enabled=True)
            self.assertTrue(snap["chatops"]["enabled"])
            self.assertTrue(snap["chatops"]["tls_enabled"])

            # Disable via CLI `chatops set --disable`
            rc, out = _run_cli(self.root, ["chatops", "set", "--disable", "--json"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(out)["enabled"])
            self.assertEqual(chatops.load_chatops_config(self.root), {"enabled": False})

            # POST /api/chatops MUST refuse with 403 when disabled, even over TLS with valid HMAC
            payload = {"provider": "slack", "action": "status", "target_id": ""}
            raw_body = json.dumps(payload).encode("utf-8")
            ts = str(int(time.time()))
            sig = "v0=" + hmac.new(
                b"slack_secret_abc", f"v0:{ts}:".encode() + raw_body, hashlib.sha256
            ).hexdigest()
            headers = {
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": sig,
            }
            status, blocked = _dispatch_json(
                self.root,
                "POST",
                "/api/chatops",
                payload=payload,
                tls_enabled=True,
                headers=headers,
                raw_body=raw_body,
            )
            self.assertEqual(status, 403)
            self.assertIn("disabled", blocked["error"].lower())

            # Re-enable via POST /api/chatops/config -> signed TLS request succeeds!
            status, re_en = _dispatch_json(
                self.root,
                "POST",
                "/api/chatops/config",
                payload={"enabled": True},
                tls_enabled=True,
            )
            self.assertEqual(status, 200)
            self.assertTrue(re_en["ok"])
            self.assertTrue(re_en["chatops"]["enabled"])

            status, allowed = _dispatch_json(
                self.root,
                "POST",
                "/api/chatops",
                payload=payload,
                tls_enabled=True,
                headers=headers,
                raw_body=raw_body,
            )
            self.assertEqual(status, 200)
            self.assertTrue(allowed["ok"])
            self.assertEqual(allowed["action"], "status")

        # RBAC checks
        self.assertIn("/api/chatops/status", ui_server.ADMIN_ONLY_PATHS)
        self.assertIn("/api/chatops/config", ui_server.ADMIN_ONLY_PATHS)
        self.assertIsNotNone(ui_server.check_permission("editor", "GET", "/api/chatops/status"))
        self.assertIsNotNone(ui_server.check_permission("editor", "POST", "/api/chatops/config"))
        status, _ = _dispatch_json(self.root, "GET", "/api/chatops/status", session_role="viewer")
        self.assertEqual(status, 403)

    def test_optional_packs_in_probe_and_snapshot(self) -> None:
        packs = onboard.probe_optional_packs()
        self.assertEqual(set(packs.keys()), {"rag", "code", "security", "live"})
        self.assertEqual(packs["rag"]["extra"], "stead[rag]")
        self.assertEqual(packs["code"]["extra"], "stead[code]")
        self.assertEqual(packs["security"]["extra"], "stead[security]")
        self.assertEqual(packs["live"]["extra"], "stead[live]")
        for key in ("rag", "code", "security", "live"):
            self.assertIsInstance(packs[key]["installed"], bool)
            self.assertIsInstance(packs[key]["packages"], dict)
            self.assertTrue(packs[key]["fallback"])

        # Deterministic check with mocked find_spec
        def fake_find_spec(name: str):
            return object() if name in ("tree_sitter", "cryptography") else None

        with unittest.mock.patch("importlib.util.find_spec", side_effect=fake_find_spec):
            mocked = onboard.probe_optional_packs()
            self.assertFalse(mocked["rag"]["installed"])
            self.assertTrue(mocked["code"]["installed"])
            self.assertFalse(mocked["code"]["packages"]["tree_sitter_language_pack"])
            self.assertTrue(mocked["security"]["installed"])
            self.assertFalse(mocked["live"]["installed"])

        env_probe = onboard.probe_environment(probe_local_models=False)
        self.assertIn("optional_packs", env_probe)
        self.assertEqual(set(env_probe["optional_packs"].keys()), {"rag", "code", "security", "live"})

        status, api_probe = _dispatch_json(
            self.root, "GET", "/api/onboard/probe", query={"models": "false"},
        )
        self.assertEqual(status, 200)
        self.assertIn("optional_packs", api_probe)

        snap = ui.snapshot(self.root)
        self.assertIn("optional_packs", snap)
        self.assertEqual(set(snap["optional_packs"].keys()), {"rag", "code", "security", "live"})

    def test_repo_safety_fields_and_forge_choices_parity(self) -> None:
        commands.cmd_repo_add(self.root, "Parity App", "https://github.com/acme/parity-app", "own", "active")
        repo_id = "repo-acme-parity-app"

        # Before setting, require_tests and slop_gate default True in snapshot
        snap0 = ui.snapshot(self.root)
        self.assertEqual(snap0["choices"]["forge"], ["github", "gitlab", "forgejo", "local"])
        repo0 = next(r for r in snap0["repos"] if r["id"] == repo_id)
        self.assertTrue(repo0["require_tests"])
        self.assertTrue(repo0["slop_gate"])
        self.assertFalse(repo0["allow_tracker_comment"])
        self.assertFalse(repo0["allow_tracker_transition"])
        self.assertFalse(repo0["lsp_enabled"])
        self.assertFalse(repo0["auto_publish"])

        # Update all newly exposed safety/config fields via POST /api/repo
        status, res = _dispatch_json(
            self.root,
            "POST",
            "/api/repo",
            payload={
                "id": repo_id,
                "forge": "forgejo",
                "allow_tracker_comment": True,
                "allow_tracker_transition": True,
                "lsp_enabled": True,
                "auto_publish": True,
                "require_tests": False,
                "slop_gate": False,
                "tracker_in_progress_state": "In Progress",
                "tracker_done_state": "Done",
                "devcontainer_path": ".devcontainer/devcontainer.json",
                "lsp_command": "pyright-langserver --stdio",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])

        # Verify persisted frontmatter keeps explicit "false" for default-True booleans
        found = objects.find(self.root, "repo", repo_id)
        self.assertIsNotNone(found)
        meta = found[1]
        self.assertEqual(meta["require_tests"], "false")
        self.assertEqual(meta["slop_gate"], "false")
        self.assertEqual(meta["allow_tracker_comment"], "true")
        self.assertEqual(meta["allow_tracker_transition"], "true")
        self.assertEqual(meta["lsp_enabled"], "true")
        self.assertEqual(meta["auto_publish"], "true")
        self.assertEqual(meta["tracker_in_progress_state"], "In Progress")
        self.assertEqual(meta["tracker_done_state"], "Done")
        self.assertEqual(meta["devcontainer_path"], ".devcontainer/devcontainer.json")
        self.assertEqual(meta["lsp_command"], "pyright-langserver --stdio")

        # Verify snapshot reflects updated values accurately
        snap1 = ui.snapshot(self.root)
        repo1 = next(r for r in snap1["repos"] if r["id"] == repo_id)
        self.assertEqual(repo1["forge"], "forgejo")
        self.assertTrue(repo1["allow_tracker_comment"])
        self.assertTrue(repo1["allow_tracker_transition"])
        self.assertTrue(repo1["lsp_enabled"])
        self.assertTrue(repo1["auto_publish"])
        self.assertFalse(repo1["require_tests"])
        self.assertFalse(repo1["slop_gate"])
        self.assertEqual(repo1["tracker_in_progress_state"], "In Progress")
        self.assertEqual(repo1["tracker_done_state"], "Done")
        self.assertEqual(repo1["devcontainer_path"], ".devcontainer/devcontainer.json")
        self.assertEqual(repo1["lsp_command"], "pyright-langserver --stdio")

    def test_backup_listing_and_restore_route(self) -> None:
        ui.create_object(self.root, {"type": "project", "title": "BackupTarget", "status": "active"})

        # Create backup via POST /api/backup
        status, created = _dispatch_json(
            self.root,
            "POST",
            "/api/backup",
            payload={"include_private": True, "encrypt": False, "include_private_config": False},
        )
        self.assertEqual(status, 200)
        self.assertTrue(created["ok"])
        archive_name = Path(created["path"]).name

        # Snapshot lists backups newest-first for local admin, empty for non-admin
        snap = ui.snapshot(self.root)
        self.assertEqual(len(snap["backups"]), 1)
        self.assertEqual(snap["backups"][0]["name"], archive_name)
        self.assertGreater(snap["backups"][0]["bytes"], 0)
        self.assertFalse(snap["backups"][0]["encrypted"])

        # Delete the project, then restore via POST /api/restore
        ui.delete_object(self.root, "project", "project-backuptarget", force=True)
        self.assertIsNone(objects.find(self.root, "project", "project-backuptarget"))

        # Add another object so force=False is rejected first
        ui.create_object(self.root, {"type": "project", "title": "ExistingOther", "status": "active"})
        status, refuse = _dispatch_json(
            self.root, "POST", "/api/restore", payload={"archive": archive_name, "force": False},
        )
        self.assertEqual(status, 400)
        self.assertIn("force", refuse["error"].lower())

        # Path traversal attempt is refused with 404 (not in private/backups/ allowlist)
        status, trav = _dispatch_json(
            self.root, "POST", "/api/restore", payload={"archive": "../../etc/passwd", "force": True},
        )
        self.assertEqual(status, 404)
        self.assertIn("error", trav)

        # Force restore succeeds and brings back BackupTarget
        status, restored = _dispatch_json(
            self.root, "POST", "/api/restore", payload={"archive": archive_name, "force": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(restored["ok"])
        self.assertTrue(restored["db_integrity"])
        self.assertIsNotNone(objects.find(self.root, "project", "project-backuptarget"))

        # include_private_config without encrypt fails clearly on /api/backup
        status, bad_enc = _dispatch_json(
            self.root,
            "POST",
            "/api/backup",
            payload={"encrypt": False, "include_private_config": True},
        )
        self.assertEqual(status, 400)
        self.assertIn("passphrase", bad_enc["error"].lower())

        # Shared server hides backups and refuses POST /api/restore
        with unittest.mock.patch("ctx.ui.shared_server", return_value=True):
            self.assertEqual(ui.snapshot(self.root)["backups"], [])
            status, shared_err = _dispatch_json(
                self.root, "POST", "/api/restore", payload={"archive": archive_name, "force": True},
            )
            self.assertEqual(status, 400)
            self.assertIn("error", shared_err)
        self.assertIn("/api/restore", ui_server.ADMIN_ONLY_PATHS)

        # If cryptography is available, verify encrypted backup + restore round-trip too
        if backup.encryption_available():
            with unittest.mock.patch.dict(
                os.environ, {"STEAD_TEST_BAK_PW": "strong-test-passphrase"}, clear=False,
            ):
                status, enc_res = _dispatch_json(
                    self.root,
                    "POST",
                    "/api/backup",
                    payload={
                        "encrypt": True,
                        "passphrase_env": "STEAD_TEST_BAK_PW",
                        "include_private_config": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertTrue(enc_res["encrypted"])
                self.assertTrue(enc_res["include_private_config"])
                enc_name = Path(enc_res["path"]).name
                status, enc_restored = _dispatch_json(
                    self.root,
                    "POST",
                    "/api/restore",
                    payload={
                        "archive": enc_name,
                        "force": True,
                        "passphrase_env": "STEAD_TEST_BAK_PW",
                        "include_private_config": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertTrue(enc_restored["ok"])
                self.assertTrue(enc_restored["encrypted"])

    def test_mcp_export_write_and_drift_check_route(self) -> None:
        code_dir = Path(self._tmp.name).resolve() / "exported-repo"
        code_dir.mkdir(parents=True, exist_ok=True)
        commands.cmd_repo_add(self.root, "Export Repo", "https://github.com/acme/export-repo", "own", "active")
        repo_id = "repo-acme-export-repo"

        # Without code_path -> 400
        status, no_path = _dispatch_json(
            self.root,
            "POST",
            "/api/mcp/export",
            payload={"repo": repo_id, "target": "agents", "action": "write"},
        )
        self.assertEqual(status, 400)
        self.assertIn("code_path", no_path["error"])

        # Set code_path and write export
        ui.set_repo(self.root, repo_id, {"code_path": str(code_dir)})
        status, written = _dispatch_json(
            self.root,
            "POST",
            "/api/mcp/export",
            payload={"repo": repo_id, "target": "agents", "action": "write", "overwrite": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(written["ok"])
        self.assertEqual(written["action"], "write")
        self.assertEqual(written["repo"], repo_id)
        self.assertIn("AGENTS.md", written["written"])
        self.assertTrue((code_dir / "AGENTS.md").is_file())

        # Drift check immediately after write is clean
        status, clean = _dispatch_json(
            self.root,
            "POST",
            "/api/mcp/export",
            payload={"repo": repo_id, "target": "agents", "action": "check_drift"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(clean["ok"])
        self.assertTrue(clean["clean"])
        self.assertEqual(clean["drift"], [])

        # Modify exported file on disk -> drift detected!
        (code_dir / "AGENTS.md").write_text("# Manually drifted\n", encoding="utf-8")
        status, drifted = _dispatch_json(
            self.root,
            "POST",
            "/api/mcp/export",
            payload={"repo": repo_id, "target": "agents", "action": "check_drift"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(drifted["ok"])
        self.assertFalse(drifted["clean"])
        self.assertEqual(len(drifted["drift"]), 1)
        self.assertEqual(drifted["drift"][0]["path"], "AGENTS.md")

        # Shared server refusal & admin-only RBAC
        self.assertIn("/api/mcp/export", ui_server.ADMIN_ONLY_PATHS)
        with unittest.mock.patch("ctx.ui.shared_server", return_value=True):
            status, _ = _dispatch_json(
                self.root,
                "POST",
                "/api/mcp/export",
                payload={"repo": repo_id, "target": "agents", "action": "write"},
            )
            self.assertEqual(status, 400)

    def test_sarif_routes_and_slop_repo_diff_staged(self) -> None:
        # 1. GET /api/doctor?format=sarif
        status, doc_res = _dispatch_json(self.root, "GET", "/api/doctor", query={"format": "sarif"})
        self.assertEqual(status, 200)
        self.assertIn("sarif", doc_res)
        self.assertEqual(doc_res["sarif"]["version"], "2.1.0")
        self.assertEqual(doc_res["sarif"]["runs"][0]["tool"]["driver"]["name"], "stead-doctor")

        # 2. POST /api/slop/check with snippet + SARIF
        status, slop_res = _dispatch_json(
            self.root,
            "POST",
            "/api/slop/check",
            payload={
                "text": "def bad():\n    try:\n        return 1\n    except:\n        return 0\n",
                "rel_path": "demo.py",
                "format": "sarif",
            },
        )
        self.assertEqual(status, 200)
        self.assertFalse(slop_res["ok"])
        self.assertIn("sarif", slop_res)
        self.assertEqual(slop_res["sarif"]["version"], "2.1.0")
        self.assertEqual(slop_res["sarif"]["runs"][0]["tool"]["driver"]["name"], "stead-slop")
        self.assertTrue(
            any(r["ruleId"] == "bare-except" for r in slop_res["sarif"]["runs"][0]["results"])
        )

        # 3. POST /api/slop/check with repo + staged & diff_range
        git_dir = Path(self._tmp.name).resolve() / "slop-git-repo"
        _init_git_repo(git_dir)
        commands.cmd_repo_add(self.root, "Slop Repo", "https://github.com/acme/slop-repo", "own", "active")
        ui.set_repo(self.root, "repo-acme-slop-repo", {"code_path": str(git_dir)})

        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        (git_dir / "app.py").write_text(
            "def ok():\n    try:\n        return 1\n    except:\n        return 0\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "app.py"], cwd=str(git_dir), check=True, capture_output=True, env=env)

        status, staged_res = _dispatch_json(
            self.root,
            "POST",
            "/api/slop/check",
            payload={"repo": "repo-acme-slop-repo", "staged": True, "format": "sarif"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(staged_res["mode"], "git_diff")
        self.assertFalse(staged_res["ok"])
        self.assertIn("sarif", staged_res)
        self.assertTrue(any(f["rule"] == "bare-except" for f in staged_res["findings"]))

        subprocess.run(
            ["git", "commit", "-m", "add bare except"],
            cwd=str(git_dir),
            check=True,
            capture_output=True,
            env=env,
        )
        status, diff_res = _dispatch_json(
            self.root,
            "POST",
            "/api/slop/check",
            payload={"repo": "repo-acme-slop-repo", "diff_range": "HEAD~1..HEAD", "format": "sarif"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(diff_res["mode"], "git_diff")
        self.assertFalse(diff_res["ok"])
        self.assertIn("sarif", diff_res)

        # 4. POST /api/test-quality with SARIF
        hollow_test = git_dir / "test_hollow.py"
        hollow_test.write_text("def test_nothing():\n    assert True\n", encoding="utf-8")
        status, tq_res = _dispatch_json(
            self.root,
            "POST",
            "/api/test-quality",
            payload={"path": str(hollow_test), "format": "sarif"},
        )
        self.assertEqual(status, 200)
        self.assertFalse(tq_res["ok"])
        self.assertIn("sarif", tq_res)
        self.assertEqual(tq_res["sarif"]["version"], "2.1.0")
        self.assertEqual(tq_res["sarif"]["runs"][0]["tool"]["driver"]["name"], "stead-test-quality")
        self.assertGreaterEqual(len(tq_res["sarif"]["runs"][0]["results"]), 1)

    def test_spec_split_route_forwards_dag_and_stack(self) -> None:
        commands.cmd_repo_add(self.root, "Split App", "https://github.com/acme/split-app", "own", "active")
        spec_body = (
            "# Build multi-stage telemetry pipeline\n\n"
            "Introduce schema storage, ingestion handlers, CLI controls, and verification tests "
            "for the telemetry pipeline so operators can inspect spans cleanly offline and online.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] Add storage schema for spans in ctx/schema.sql\n"
            "- [ ] Add ingestion endpoint in ctx/ui_routes.py\n"
            "- [ ] Add CLI configuration command in ctx/cli.py\n"
            "- [ ] Add end-to-end unit tests in tests/test_telemetry.py\n"
            "- [ ] Document CLI usage in docs/cli.md\n"
            "- [ ] Export SARIF summary on doctor checks\n"
        )
        cpath = self.root / "context" / "contributions" / "acme-split-app-issue-10.md"
        objects.write_object(
            self.root,
            "contribution",
            cpath,
            {
                "id": "contribution-acme-split-app-issue-10",
                "type": "contribution",
                "title": "Build multi-stage telemetry pipeline",
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "repo": "repo-acme-split-app",
                "kind": "issue",
                "number": 10,
                "role": "author",
                "state": "open",
                "tags": ["feature-spec"],
            },
            spec_body,
        )
        db.init_db(self.root)

        status, res = _dispatch_json(
            self.root,
            "POST",
            "/api/spec/split",
            payload={
                "contribution": "contribution-acme-split-app-issue-10",
                "max_slices": 3,
                "deterministic": True,
                "dag": True,
                "stack": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res.get("dag"))
        self.assertTrue(res.get("stack"))
        slices = res["slices"]
        self.assertGreaterEqual(len(slices), 2)
        # Verify at least one slice has depends_on and stack base_slice recorded
        self.assertTrue(any(s.get("depends_on") for s in slices))
        self.assertTrue(any(s.get("base_slice") for s in slices))


if __name__ == "__main__":
    unittest.main()
