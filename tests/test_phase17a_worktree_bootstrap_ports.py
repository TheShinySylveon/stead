"""Phase 17A tests: container cache volumes, worker port allocation, worktree_setup,
lockfile safety warnings, and CLI <-> Cockpit parity."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import (
    agent,
    autonomy,
    cli,
    commands,
    db,
    doctor,
    factory,
    frontmatter,
    isolation,
    objects,
    safety,
    spec,
    ui,
    writeback,
)
from tests.test_agent import BuildFixture, _git


class CacheVolumesAndPortSlotTests(unittest.TestCase):
    def test_validate_cache_volumes_accepts_valid_named_volumes(self) -> None:
        self.assertEqual(isolation.validate_cache_volumes(None), [])
        self.assertEqual(isolation.validate_cache_volumes(""), [])
        self.assertEqual(isolation.validate_cache_volumes([]), [])
        self.assertEqual(
            isolation.validate_cache_volumes(["stead-uv:/root/.cache/uv", "stead-npm:/root/.npm"]),
            [("stead-uv", "/root/.cache/uv"), ("stead-npm", "/root/.npm")],
        )
        self.assertEqual(
            isolation.validate_cache_volumes("stead-uv:/root/.cache/uv, stead-cargo:/usr/local/cargo"),
            [("stead-uv", "/root/.cache/uv"), ("stead-cargo", "/usr/local/cargo")],
        )

    def test_validate_cache_volumes_refuses_host_paths_traversal_and_dangerous_targets(self) -> None:
        bad_entries = [
            "C:\\cache:/root/.cache",
            "./local:/root/.cache",
            "/host/path:/root/.cache",
            "stead-vol:..",
            "stead-vol:/..",
            "stead-vol:/root/../etc",
            "stead-vol:/",
            "stead-vol:/src",
            "stead-vol:/src/node_modules",
            "stead-vol:/etc",
            "stead-vol:/etc/ssl",
            "stead-vol:/proc",
            "stead-vol:/sys",
            "stead-vol:/dev",
            "stead-vol:/var",
            "stead-vol:/var/run",
            "stead-vol:/var/run/docker.sock",
            "stead-vol:/run",
            "stead-vol:/root/.git",
            "stead-vol:/root/.git/hooks",
            "stead-vol:/root/.ssh",
            "stead-vol:/home/user/.ssh/id_rsa",
        ]
        for entry in bad_entries:
            with self.subTest(entry=entry):
                with self.assertRaises(isolation.IsolationError):
                    isolation.validate_cache_volumes([entry])

    def test_container_adapters_append_cache_volumes_and_preflight_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "repo"
            (code / ".git").mkdir(parents=True)
            repo_meta = {
                "checks_isolation": "docker",
                "checks_image": "python:3.12-slim",
                "checks_cache_volumes": ["stead-uv:/root/.cache/uv", "stead-npm:/root/.npm"],
            }
            for mode in ("docker", "vm", "podman"):
                adapter = isolation.adapter_for_isolation(mode)
                self.assertIsInstance(adapter, isolation.ContainerIsolationAdapter)
                argv, _temps = adapter.build_command(
                    code, "pytest", "python:3.12-slim", repo_meta, "stead-vol-test", is_posix=False
                )
                joined = " ".join(argv)
                self.assertIn("-v stead-uv:/root/.cache/uv", joined)
                self.assertIn("-v stead-npm:/root/.npm", joined)

                bad_meta = {"checks_isolation": mode, "checks_cache_volumes": ["/host:/dest"]}
                with mock.patch.object(isolation.shutil, "which", return_value=None):
                    issues = adapter.preflight(bad_meta)
                self.assertTrue(
                    any("host paths are not allowed" in msg or "invalid cache volume" in msg for msg in issues),
                    issues,
                )

    def test_doctor_surfaces_invalid_checks_cache_volumes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "context" / "repos").mkdir(parents=True)
            (root / "context" / "repos" / "app.md").write_text(
                frontmatter.dumps({
                    "id": "repo-app", "type": "repo", "title": "App",
                    "kind": "own", "status": "active",
                    "checks_isolation": "docker",
                    "checks_cache_volumes": ["/host/bad:/root/.cache"],
                    "created": "2026-11-01", "updated": "2026-12-01",
                }, "# App\n"),
                encoding="utf-8",
            )
            with mock.patch.object(isolation.shutil, "which", return_value=None):
                report = doctor.run(root)
            self.assertTrue(
                any("cache volume" in w["message"].lower() for w in report["warnings"]),
                report["warnings"],
            )

    def test_worker_slot_env_and_adapter_propagation(self) -> None:
        self.assertEqual(isolation.worker_slot_env(None), {})
        self.assertEqual(isolation.worker_slot_env(-1), {})
        self.assertEqual(isolation.worker_slot_env(True), {})
        self.assertEqual(
            isolation.worker_slot_env(0),
            {"STEAD_WORKER_SLOT": "0", "STEAD_PORT_BASE": "19000"},
        )
        self.assertEqual(
            isolation.worker_slot_env(1),
            {"STEAD_WORKER_SLOT": "1", "STEAD_PORT_BASE": "19100"},
        )
        self.assertEqual(
            isolation.worker_slot_env(2),
            {"STEAD_WORKER_SLOT": "2", "STEAD_PORT_BASE": "19200"},
        )

        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            host_adapter = isolation.adapter_for_isolation("host")
            py_exe = f'"{sys.executable}"'
            cmd = (
                f"{py_exe} -c \"import os; "
                "print(os.environ.get('STEAD_WORKER_SLOT'), os.environ.get('STEAD_PORT_BASE'))\""
            )
            ok, output, mode = host_adapter.run(
                code, cmd, {}, timeout=30, env=safety.environment({}),
                extra_env=isolation.worker_slot_env(2),
            )
            self.assertTrue(ok, output)
            self.assertEqual(mode, "host")
            self.assertEqual(output.strip(), "2 19200")

            docker_adapter = isolation.adapter_for_isolation("docker")
            argv, _temps = docker_adapter.build_command(
                code, "pytest", "python:3.12-slim", {}, "stead-slot",
                is_posix=False, extra_env=isolation.worker_slot_env(1),
            )
            self.assertIn("STEAD_WORKER_SLOT=1", argv)
            self.assertIn("STEAD_PORT_BASE=19100", argv)


class WorktreeSetupAndWorkerWiringTests(BuildFixture):
    def test_worktree_setup_populates_untracked_deps_and_propagates_worker_slot(self) -> None:
        repo_path = self.root / "context" / "repos" / "app.md"
        meta, body = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        py_exe = sys.executable.replace("\\", "/")
        # Setup writes both an ignored .venv file and a custom untracked marker file,
        # and verifies STEAD_WORKER_SLOT / STEAD_PORT_BASE are injected.
        meta["worktree_setup"] = (
            f'"{py_exe}" -c "import os, pathlib; '
            "assert os.environ['STEAD_WORKER_SLOT'] == '2'; "
            "assert os.environ['STEAD_PORT_BASE'] == '19200'; "
            "pathlib.Path('.venv').mkdir(exist_ok=True); "
            "pathlib.Path('.venv/ready.txt').write_text('ok', encoding='utf-8'); "
            "pathlib.Path('.setup-marker').write_text('1', encoding='utf-8')\""
        )
        meta["checks"] = (
            f'"{py_exe}" -c "import os, pathlib, glob, runpy; '
            "assert os.environ['STEAD_WORKER_SLOT'] == '2'; "
            "assert os.environ['STEAD_PORT_BASE'] == '19200'; "
            "assert pathlib.Path('.venv/ready.txt').read_text(encoding='utf-8') == 'ok'; "
            "assert pathlib.Path('.setup-marker').read_text(encoding='utf-8') == '1'; "
            "[runpy.run_path(p) for p in sorted(glob.glob('tests/test_*.py'))]\""
        )
        repo_path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

        responder = self._responder([
            {"action": "plan", "summary": "Add feature module and test."},
            {"action": "write", "path": "feature.py", "content": "VAL = 7\n"},
            {"action": "write", "path": "tests/test_feature.py", "content": "import feature\nassert feature.VAL == 7\n"},
            {"action": "finish", "summary": "Implemented feature with worktree_setup."},
        ])
        result = agent.build(
            self.root, "contribution-me-app-issue-42", responder=responder, worker_slot=2
        )
        self.assertTrue(result["ok"])
        self.assertEqual(sorted(result["files"]), ["feature.py", "tests/test_feature.py"])
        self.assertNotIn(".venv/ready.txt", result["files"])
        self.assertNotIn(".setup-marker", result["files"])

    def test_worktree_setup_nonzero_exit_fails_as_infrastructure_without_record(self) -> None:
        repo_path = self.root / "context" / "repos" / "app.md"
        meta, body = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        py_exe = sys.executable.replace("\\", "/")
        meta["worktree_setup"] = f'"{py_exe}" -c "import sys; print(\'boom\'); sys.exit(2)"'
        repo_path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

        with self.assertRaises(agent.BuildError) as caught:
            agent.build(
                self.root,
                "contribution-me-app-issue-42",
                responder=lambda _p: json.dumps({"action": "plan", "summary": "unused"}),
            )
        self.assertEqual(caught.exception.reason, "infrastructure")
        self.assertIn("worktree_setup failed", str(caught.exception))
        self.assertEqual(writeback.prior_records(self.root, "repo-me-app"), [])

    def test_worktree_setup_modifying_tracked_file_fails_as_tamper(self) -> None:
        (self.code / "tracked.txt").write_text("clean\n", encoding="utf-8")
        _git(self.code, "add", "tracked.txt")
        _git(self.code, "commit", "-m", "Add tracked file")

        repo_path = self.root / "context" / "repos" / "app.md"
        meta, body = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        py_exe = sys.executable.replace("\\", "/")
        meta["worktree_setup"] = (
            f'"{py_exe}" -c "import pathlib; pathlib.Path(\'tracked.txt\').write_text(\'tampered\\n\')"'
        )
        repo_path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

        with self.assertRaises(agent.BuildError) as caught:
            agent.build(
                self.root,
                "contribution-me-app-issue-42",
                responder=lambda _p: json.dumps({"action": "plan", "summary": "unused"}),
            )
        self.assertEqual(caught.exception.reason, "tamper")
        self.assertIn("modified tracked files", str(caught.exception))
        self.assertEqual(writeback.prior_records(self.root, "repo-me-app"), [])

    def test_worktree_setup_git_tamper_restores_and_fails_as_tamper(self) -> None:
        repo_path = self.root / "context" / "repos" / "app.md"
        meta, body = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        py_exe = sys.executable.replace("\\", "/")
        hook_path = (self.code / ".git" / "hooks" / "post-checkout").resolve()
        self.assertFalse(hook_path.exists())
        meta["worktree_setup"] = (
            f'"{py_exe}" -c "import pathlib; '
            f"pathlib.Path({str(hook_path)!r}).write_text('#!/bin/sh\\necho pwn\\n', encoding='utf-8')\""
        )
        repo_path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

        with self.assertRaises(agent.BuildError) as caught:
            agent.build(
                self.root,
                "contribution-me-app-issue-42",
                responder=lambda _p: json.dumps({"action": "plan", "summary": "unused"}),
            )
        self.assertEqual(caught.exception.reason, "tamper")
        self.assertIn(".git", str(caught.exception))
        self.assertFalse(hook_path.exists())

    def test_watch_specs_passes_worker_slot_from_pool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "store"
            c1 = Path(tmp) / "code1"
            c2 = Path(tmp) / "code2"
            root.mkdir()
            c1.mkdir()
            c2.mkdir()
            db.init_db(root)
            autonomy.set_defaults(root, max_builds_per_day=5)
            for idx, (name, cdir) in enumerate([("r1", c1), ("r2", c2)], 1):
                commands.cmd_repo_add(root, name, kind="own", url=f"https://github.com/acme/{name}")
                rid = f"repo-acme-{name}"
                autonomy.set_repo(root, rid, trigger="watch", reach="shadow", code_path=str(cdir))
                commands.cmd_contribution_add(
                    root, f"Spec {idx}", rid, kind="issue", number=idx, role="author", state="open"
                )
                cid = f"contribution-acme-{name}-issue-{idx}"
                cpath, cmeta, _cbody = objects.find(root, "contribution", cid)
                cmeta["tags"] = ["feature-spec"]
                cpath.write_text(
                    frontmatter.dumps(
                        cmeta,
                        f"Implement feature {idx} for repository {name} so that callers receive "
                        "deterministic JSON output with clear validation, clean error handling, "
                        "full test coverage, and zero regressions across existing commands.\n\n"
                        "## Acceptance criteria\n- [ ] works cleanly\n\n"
                        "## Plan\n1. Edit `app.py` and add tests.\n",
                    ),
                    encoding="utf-8",
                )
                spec.approve(root, cid)

            seen_slots: list[int | None] = []

            def fake_build(_root, cid, **kw):
                seen_slots.append(kw.get("worker_slot"))
                return {"branch": f"stead/{cid}", "published": False, "merged": False}

            with mock.patch("ctx.agent.build", side_effect=fake_build):
                res = factory.watch_specs(root, build=True, workers=2)
            self.assertEqual(len(res["ran"]), 2)
            self.assertEqual(sorted(seen_slots), [0, 1])


class LockfileWarningsDetectionAndParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "store"
        self.code = Path(self._tmp.name) / "code"
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        self.code.mkdir()
        db.init_db(self.root)
        commands.cmd_repo_add(self.root, "Demo", kind="own", url="https://github.com/acme/demo")
        autonomy.set_repo(self.root, "repo-acme-demo", code_path=str(self.code))

    def test_lockfile_warnings_and_detect_checks_suggested_worktree_setup(self) -> None:
        (self.code / "uv.lock").write_text("version = 1\n", encoding="utf-8")
        (self.code / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
        (self.code / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")

        warnings = safety.runner_warnings(
            self.code,
            {"checks": "uv run pytest", "worktree_setup": "pnpm install --frozen-lockfile"},
        )
        joined = "\n".join(warnings)
        self.assertIn("uv.lock", joined)
        self.assertIn("pnpm-lock.yaml", joined)

        silenced = safety.runner_warnings(
            self.code,
            {
                "checks": "uv run pytest",
                "worktree_setup": "pnpm install --frozen-lockfile",
                "protected_paths": ["uv.lock", "pyproject.toml", "pnpm-lock.yaml"],
            },
        )
        self.assertEqual(silenced, [])

        det_uv = safety.detect_checks(self.code)
        self.assertEqual(det_uv["command"], "pytest")
        self.assertEqual(det_uv.get("suggested_worktree_setup"), "uv sync --frozen")

        (self.code / "uv.lock").unlink()
        det_pnpm = safety.detect_checks(self.code)
        self.assertEqual(det_pnpm.get("suggested_worktree_setup"), "pnpm install --frozen-lockfile")

    def test_cli_and_cockpit_parity_for_worktree_setup_and_cache_volumes(self) -> None:
        self.assertEqual(
            cli.main([
                "--root", str(self.root), "repo", "set", "repo-acme-demo",
                "--set", "worktree_setup=uv sync --frozen",
                "--set", "checks_cache_volumes=stead-uv:/root/.cache/uv,stead-npm:/root/.npm",
            ]),
            0,
        )
        _path, meta, _body = objects.find(self.root, "repo", "repo-acme-demo")
        self.assertEqual(meta["worktree_setup"], "uv sync --frozen")
        self.assertEqual(
            meta["checks_cache_volumes"],
            ["stead-uv:/root/.cache/uv", "stead-npm:/root/.npm"],
        )

        # CLI refuses dangerous container mount target.
        with self.assertRaises(SystemExit):
            cli.main([
                "--root", str(self.root), "repo", "set", "repo-acme-demo",
                "--set", "checks_cache_volumes=bad:/etc/passwd",
            ])

        # Cockpit /api/repo parity (local write, snapshot exposure, and invalid refusal).
        status, body, _ct = ui.dispatch(
            self.root, "POST", "/api/repo", {},
            {
                "id": "repo-acme-demo",
                "worktree_setup": "pnpm install --frozen-lockfile",
                "checks_cache_volumes": "stead-pnpm:/root/.local/share/pnpm",
            },
            token_ok=True,
        )
        self.assertEqual(status, 200, body)
        repo_snap, = ui.snapshot(self.root)["repos"]
        self.assertEqual(repo_snap["worktree_setup"], "pnpm install --frozen-lockfile")
        self.assertEqual(repo_snap["checks_cache_volumes"], ["stead-pnpm:/root/.local/share/pnpm"])

        bad_status, bad_body, _ct = ui.dispatch(
            self.root, "POST", "/api/repo", {},
            {"id": "repo-acme-demo", "checks_cache_volumes": "/host/path:/root/.cache"},
            token_ok=True,
        )
        self.assertEqual(bad_status, 400, bad_body)

        # Shared server hides and refuses edits to worktree_setup and checks_cache_volumes.
        with mock.patch("ctx.ui.shared_server", return_value=True):
            shared_repo, = ui.snapshot(self.root)["repos"]
            self.assertNotIn("worktree_setup", shared_repo)
            self.assertNotIn("checks_cache_volumes", shared_repo)
            with self.assertRaisesRegex(ui.UiError, "read-only"):
                ui.set_repo(self.root, "repo-acme-demo", {"worktree_setup": "echo nope"})
            with self.assertRaisesRegex(ui.UiError, "read-only"):
                ui.set_repo(self.root, "repo-acme-demo", {"checks_cache_volumes": "v:/root/.cache"})


if __name__ == "__main__":
    unittest.main()
