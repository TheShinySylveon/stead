"""Phase 13B tests: IsolationAdapter, Podman/Windows worktree mounts, egress proxy, DLP, SSRF."""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import doctor, executor, isolation, models, safety, stead_publish


class IsolationAdapterTests(unittest.TestCase):
    def test_container_command_has_readonly_rootfs_and_tmpfs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "repo"
            (code / ".git").mkdir(parents=True)
            argv = safety._docker_command(code, "pytest", "python:3.12-slim", {}, "stead-test")
            self.assertIn("--read-only", argv)
            self.assertIn("--tmpfs", argv)
            self.assertIn("/tmp:rw,noexec,nosuid,size=256m", argv)
            self.assertIn("--network", argv)
            self.assertIn("none", argv)

    def test_podman_adapter_builds_rootless_command_and_is_trusted(self) -> None:
        self.assertTrue(safety.checks_trusted({"checks_isolation": "podman"}))
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "repo"
            (code / ".git").mkdir(parents=True)
            adapter = isolation.adapter_for_isolation("podman")
            self.assertIsInstance(adapter, isolation.ContainerIsolationAdapter)
            argv, temps = adapter.build_command(
                code, "pytest", "python:3.12-slim", {}, "stead-pod", is_posix=True
            )
            self.assertEqual(argv[0], "podman")
            self.assertNotIn("--user", argv)
            self.assertIn("--read-only", argv)
            self.assertEqual(temps, [])

    def test_windows_worktree_git_pointer_translates_for_container(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            gitdir = base / "main.git" / "worktrees" / "wt1"
            commondir = base / "main.git"
            gitdir.mkdir(parents=True)
            (gitdir / "commondir").write_text("../..", encoding="utf-8")
            wt = base / "wt1"
            wt.mkdir()
            (wt / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")

            adapter = isolation.ContainerIsolationAdapter("docker", "docker")
            argv, temps = adapter.build_command(
                wt, "pytest", "python:3.12-slim", {}, "stead-win-wt", is_posix=False
            )
            try:
                self.assertEqual(len(temps), 1)
                ptr = temps[0] / "gitptr"
                self.assertTrue(ptr.is_file())
                self.assertEqual(ptr.read_text(encoding="utf-8").strip(), "gitdir: /stead-gitdir")
                self.assertIn(f"{ptr}:/src/.git:ro", argv)
                self.assertIn(f"{gitdir}:/stead-gitdir:ro", argv)
                self.assertIn(f"{commondir}:/stead-commondir:ro", argv)
            finally:
                import shutil
                for d in temps:
                    shutil.rmtree(d, ignore_errors=True)

    def test_host_isolation_kills_process_tree_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            fake_proc = mock.MagicMock()
            fake_proc.pid = 424242
            fake_proc.communicate.side_effect = [
                subprocess.TimeoutExpired(cmd="sleep", timeout=30),
                ("", ""),
            ]
            with mock.patch("ctx.isolation.subprocess.Popen", return_value=fake_proc), \
                    mock.patch("ctx.isolation._kill_process_tree") as mock_kill:
                with self.assertRaises(safety.SafetyError) as ctx_err:
                    safety.run_checks(code, "sleep 999", {"checks_isolation": "host"}, timeout=30)
                self.assertIn("timed out", str(ctx_err.exception))
                mock_kill.assert_called_once_with(fake_proc)

    def test_local_egress_proxy_blocks_non_allowlisted_host(self) -> None:
        proxy = isolation.LocalEgressProxy(["api.openai.com"])
        url = proxy.start()
        try:
            self.assertTrue(url.startswith("http://127.0.0.1:"))
            self.assertTrue(proxy.is_allowed("api.openai.com"))
            self.assertFalse(proxy.is_allowed("evil.example"))
            port = int(url.rsplit(":", 1)[1])
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(b"CONNECT evil.example:443 HTTP/1.1\r\nHost: evil.example:443\r\n\r\n")
                resp = sock.recv(4096).decode("utf-8", "replace")
                self.assertIn("403", resp)
        finally:
            proxy.stop()

    def test_cli_executor_starts_egress_proxy_when_allowlist_configured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            captured_meta: list[dict] = []

            def fake_run_checks(c, cmd, meta, timeout=900):
                captured_meta.append(meta)
                return True, "ok", "host"

            repo_meta = {
                "executor": "cli",
                "executor_command": "echo {prompt_file}",
                "trust_checks": "host",
                "executor_egress_allowlist": "api.openai.com,api.anthropic.com",
            }
            with mock.patch("ctx.safety.run_checks", side_effect=fake_run_checks):
                ok, out, mode = executor.run_cli_executor(code, "hello", repo_meta)
            self.assertTrue(ok)
            self.assertEqual(len(captured_meta), 1)
            cenv = captured_meta[0]["checks_env"]
            self.assertTrue(str(cenv.get("HTTPS_PROXY", "")).startswith("http://127.0.0.1:"))


class SecretDlpAndDoctorTests(unittest.TestCase):
    def test_expanded_secret_globs_and_content_scanner(self) -> None:
        self.assertIsNotNone(safety.secret_by(".ssh/id_ed25519"))
        self.assertIsNotNone(safety.secret_by("infra/prod.tfvars"))
        self.assertIsNotNone(safety.secret_by(".aws/credentials"))
        self.assertIsNotNone(safety.secret_by(".kube/config"))
        self.assertIsNotNone(safety.secret_by("sub/.npmrc"))
        self.assertIsNone(safety.secret_by(".env.example"))

        fake_tok = "ghp_" + "A" * 24
        fake_key = "-----BEGIN RSA " + "PRIVATE KEY-----"
        hits = safety.scan_secrets(f"normal line\ntoken={fake_tok}\n{fake_key}\n")
        rules = {h["rule"] for h in hits}
        self.assertIn("github-token", rules)
        self.assertIn("private-key-pem", rules)
        for h in hits:
            self.assertNotIn(fake_tok, str(h))

    def test_stead_publish_refuses_secret_and_supports_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "context" / "repos").mkdir(parents=True)
            (root / "context" / "contributions").mkdir(parents=True)
            (root / "context" / "documents").mkdir(parents=True)
            code = root / "code"
            code.mkdir()
            (root / "context" / "repos" / "demo.md").write_text(
                "---\nid: repo-demo\ntype: repo\ntitle: Demo\nkind: own\n"
                f"code_path: {code.as_posix()}\ncreated: 2026-01-01\nupdated: 2026-01-01\n---\n",
                encoding="utf-8",
            )
            spec = root / "context" / "contributions" / "c1.md"
            spec.write_text(
                "---\nid: c1\ntype: contribution\ntitle: Clean spec\nrepo: repo-demo\n"
                "kind: issue\nnumber: 1\nvisibility: public\ncreated: 2026-01-01\nupdated: 2026-01-01\n---\n\n"
                "Clean public specification.\n",
                encoding="utf-8",
            )
            dry = stead_publish.publish_stead_dir(root, "repo-demo", dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertFalse((code / ".stead").exists())

            # Inject a leaked token into an opted-in public doc -> must refuse before writing.
            leaked = "AKIA" + "0123456789ABCDEF"
            (root / "context" / "documents" / "d1.md").write_text(
                "---\nid: doc-1\ntype: document\ntitle: Public Guide\nrepo: repo-demo\n"
                "visibility: public\ncreated: 2026-01-01\nupdated: 2026-01-01\n---\n\n"
                f"Accidental key {leaked}\n",
                encoding="utf-8",
            )
            with self.assertRaises(stead_publish.SteadPublishError) as err:
                stead_publish.publish_stead_dir(root, "repo-demo")
            self.assertIn("aws-access-key", str(err.exception))
            self.assertIn("docs/doc-1.md", str(err.exception))
            self.assertNotIn(leaked, str(err.exception))

    def test_doctor_surfaces_runner_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "context" / "repos").mkdir(parents=True)
            code = root / "code"
            code.mkdir()
            (code / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
            (root / "context" / "repos" / "demo.md").write_text(
                "---\nid: repo-demo\ntype: repo\ntitle: Demo\nkind: own\nstatus: active\n"
                f"code_path: {code.as_posix()}\nchecks: pytest\ncreated: 2026-01-01\nupdated: 2026-01-01\n---\n",
                encoding="utf-8",
            )
            report = doctor.run(root)
            self.assertTrue(
                any("pyproject.toml" in w["message"] for w in report["warnings"]),
                report["warnings"],
            )


class SharedServerSsrfTests(unittest.TestCase):
    def test_shared_server_blocks_private_loopback_and_dns_rebind_ips(self) -> None:
        with mock.patch("ctx.models._is_shared_server_process", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STEAD_ALLOW_PRIVATE_MODEL_URL", None)
            for bad in (
                "http://127.0.0.1:11434/v1",
                "http://10.0.0.5:8080/v1",
                "http://169.254.169.254/latest/meta-data",
                "http://[::ffff:169.254.169.254]/v1",
            ):
                with self.assertRaises(models.ModelError, msg=bad):
                    models._check_url(bad)

            # Domain resolving to RFC1918 IP via DNS is also rejected.
            fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.25", 443))]
            with mock.patch("socket.getaddrinfo", return_value=fake_dns):
                with self.assertRaises(models.ModelError) as err:
                    models._check_url("https://internal.corp.example/v1")
                self.assertIn("192.168.1.25", str(err.exception))

            # Explicit opt-in allows RFC1918 / loopback, still blocks cloud metadata!
            with mock.patch.dict(os.environ, {"STEAD_ALLOW_PRIVATE_MODEL_URL": "1"}):
                with mock.patch("socket.getaddrinfo", return_value=fake_dns):
                    self.assertEqual(
                        models._check_url("https://internal.corp.example/v1"),
                        "https://internal.corp.example/v1",
                    )
                with self.assertRaises(models.ModelError):
                    models._check_url("http://169.254.169.254/latest/meta-data")


if __name__ == "__main__":
    unittest.main()
