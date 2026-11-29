"""Per-spec acceptance: command approval binding, execution, and shared-server protection."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from ctx import cli, commands, db, objects, spec, ui


def _setup_store() -> tuple[Path, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="stead-acc-"))
    root = tmp / "store"
    code = tmp / "code"
    code.mkdir(parents=True)
    for sub in ("context/projects", "context/tasks", "context/documents",
                "context/meetings", "context/repos", "context/contributions",
                "context/actors", "inbox", "factories"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    db.init_db(root)
    commands.cmd_repo_add(root, "demo", "https://github.com/example/demo", "own", "active")
    ui.set_repo(root, "repo-example-demo", {"code_path": str(code)})
    commands.cmd_contribution_add(
        root, "Add acceptance check", "repo-example-demo", "issue", 42, role="author")
    found = objects.find(root, "contribution", "contribution-example-demo-issue-42")
    assert found is not None
    path, meta, _ = found
    body = (
        "# Add acceptance check\n\n"
        "Add a real per-spec acceptance command that verifies observable end-to-end "
        "behavior cleanly under the repository's scrubbed or containerized isolation "
        "settings and prevents trivially passing unit tests from slipping through CI.\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] Command exits 0 when the feature works\n\n"
        "## Plan\n\n"
        "- Wire acceptance command execution in spec.py and agent.py.\n"
    )
    from ctx import frontmatter
    path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
    db.init_db(root)
    return root, code


class SpecAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root, self.code = _setup_store()
        self.addCleanup(lambda: shutil.rmtree(self.root.parent, ignore_errors=True))
        self.cid = "contribution-example-demo-issue-42"

    def test_acceptance_binds_into_approval_hash_and_runs(self) -> None:
        cmd_ok = f'"{sys.executable}" -c "print(\'ok\')"'
        commands.cmd_contribution_set(self.root, self.cid, acceptance=cmd_ok)
        # Unapproved spec is refused
        with self.assertRaisesRegex(spec.SpecError, "not approved"):
            spec.run_acceptance(self.root, self.cid)

        spec.approve(self.root, self.cid)
        res = spec.run_acceptance(self.root, self.cid)
        self.assertTrue(res["ok"], res)
        self.assertIn("ok", res["output"])

        # Changing acceptance: invalidates approval
        cmd_fail = f'"{sys.executable}" -c "import sys; sys.exit(1)"'
        commands.cmd_contribution_set(self.root, self.cid, acceptance=cmd_fail)
        found = objects.find(self.root, "contribution", self.cid)
        assert found is not None
        self.assertFalse(spec.is_approved(found[1], found[2]))
        with self.assertRaisesRegex(spec.SpecError, "not approved"):
            spec.run_acceptance(self.root, self.cid)

        # Re-approve and verify failure is reported honestly via CLI
        spec.approve(self.root, self.cid)
        rc = cli.main(["--root", str(self.root), "spec", "acceptance",
                       "--contribution", self.cid])
        self.assertEqual(rc, 1)

    def test_require_approval_and_domain_separated_hash(self) -> None:
        # Prose ending in "\n\nacceptance:<cmd>" must never collide with an
        # approved executable acceptance command.
        self.assertNotEqual(
            spec.body_hash("Hello world\n\nacceptance:echo pwn"),
            spec.body_hash("Hello world", "echo pwn"),
        )
        # Approving a spec with acceptance: passes require_approval cleanly.
        cmd_ok = f'"{sys.executable}" -c "print(\'ok\')"'
        commands.cmd_contribution_set(self.root, self.cid, acceptance=cmd_ok)
        spec.approve(self.root, self.cid)
        found = objects.find(self.root, "contribution", self.cid)
        assert found is not None
        spec.require_approval(found[1], found[2])

    def test_shared_server_refuses_acceptance_edit_and_execution(self) -> None:
        with unittest.mock.patch("ctx.ui.shared_server", return_value=True):
            with self.assertRaisesRegex(ui.UiError, "read-only"):
                ui.set_contribution(self.root, {"id": self.cid, "acceptance": "echo hi"})
            with self.assertRaisesRegex(ui.UiError, "disabled"):
                ui.run_spec_acceptance(self.root, self.cid)


if __name__ == "__main__":
    unittest.main()
