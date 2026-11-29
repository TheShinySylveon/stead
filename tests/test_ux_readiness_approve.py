"""Tests for issue #248: pipeline readiness hints, approval header, and Approve & Build."""

from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import cli, db, frontmatter, models, objects, spec, ui


VALID_SPEC_BODY = (
    "# Add health endpoint\n\n"
    "Add a lightweight `/health` endpoint to the local HTTP server so monitoring "
    "probes and local startup checks can verify the process is alive and serving "
    "requests without touching the SQLite database or requiring authentication.\n\n"
    "## Acceptance criteria\n\n"
    "- [ ] GET `/health` returns HTTP 200 with JSON `{\"ok\": true}`.\n"
    "- [ ] Unit test verifies the response status and body.\n\n"
    "## Plan\n\n"
    "Edit `ctx/ui.py` to handle `/health` in `dispatch()` and add a test in "
    "`tests/test_health.py`. Do not modify existing routes.\n"
)


class UxReadinessApproveTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        db.init_db(self.root)

    def _write_repo(self, repo_id: str = "repo-app", code_path: str = "",
                    extra: dict | None = None) -> None:
        meta = {
            "id": repo_id, "type": "repo", "title": "App",
            "created": "2026-11-29", "updated": "2026-11-29",
            "status": "active", "kind": "own",
        }
        if code_path:
            meta["code_path"] = code_path
        if extra:
            meta.update(extra)
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps(meta, "# App\n"), encoding="utf-8",
        )

    def _write_contrib(self, cid: str, *, kind: str = "issue", number: int = 1,
                       repo: str = "repo-app", tags: list[str] | None = None,
                       body: str = VALID_SPEC_BODY, extra: dict | None = None) -> Path:
        meta = {
            "id": cid, "type": "contribution", "title": "Add health endpoint",
            "created": "2026-11-29", "updated": "2026-11-29",
            "repo": repo, "kind": kind, "number": number,
            "state": "open", "role": "author",
        }
        if tags:
            meta["tags"] = tags
        if extra:
            meta.update(extra)
        path = self.root / "context/contributions" / f"{cid}.md"
        path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
        return path

    def _configure_model(self) -> None:
        models.set_model(
            self.root, provider="ollama", name="llama3.2",
            base_url="http://127.0.0.1:11434/v1",
        )

    def test_pipeline_readiness_missing_model_on_draft_and_approved(self) -> None:
        code_dir = tempfile.TemporaryDirectory()
        self.addCleanup(code_dir.cleanup)
        self._write_repo(code_path=code_dir.name)
        self._write_contrib("contribution-app-issue-1", body="# Raw issue\n\nFix bug.\n")
        self._write_contrib("contribution-app-issue-2", number=2, tags=["feature-spec"])
        spec.approve(self.root, "contribution-app-issue-2")

        snap = ui.snapshot(self.root)
        by_id = {c["id"]: c for c in snap["pipeline"]}

        r1 = by_id["contribution-app-issue-1"]["readiness"]
        self.assertFalse(r1["ready"])
        self.assertIn("model", r1["missing"])
        self.assertEqual(r1["fix_action"], "settings-model")

        r2 = by_id["contribution-app-issue-2"]["readiness"]
        self.assertFalse(r2["ready"])
        self.assertIn("model", r2["missing"])
        self.assertEqual(r2["fix_action"], "settings-model")

        # On a shared server, unconfigured local model is not flagged as missing.
        with patch("ctx.ui.shared_server", return_value=True):
            shared_snap = ui.snapshot(self.root)
        shared_by_id = {c["id"]: c for c in shared_snap["pipeline"]}
        self.assertTrue(shared_by_id["contribution-app-issue-1"]["readiness"]["ready"])
        self.assertTrue(shared_by_id["contribution-app-issue-2"]["readiness"]["ready"])

    def test_pipeline_readiness_missing_code_path_and_ready_state(self) -> None:
        self._write_repo(code_path="")
        self._configure_model()
        self._write_contrib("contribution-app-issue-1", tags=["feature-spec"])
        spec.approve(self.root, "contribution-app-issue-1")

        snap = ui.snapshot(self.root)
        card = snap["pipeline"][0]
        self.assertEqual(card["stage"], "approved")
        self.assertFalse(card["readiness"]["ready"])
        self.assertIn("code_path", card["readiness"]["missing"])
        self.assertEqual(card["readiness"]["fix_action"], "repo-settings")

        # Once a valid code_path is configured, readiness becomes ready.
        code_dir = tempfile.TemporaryDirectory()
        self.addCleanup(code_dir.cleanup)
        self._write_repo(code_path=code_dir.name)
        snap2 = ui.snapshot(self.root)
        card2 = snap2["pipeline"][0]
        self.assertTrue(card2["readiness"]["ready"])
        self.assertEqual(card2["readiness"]["missing"], [])
        self.assertEqual(card2["readiness"]["hint"], "")
        self.assertEqual(card2["readiness"]["fix_action"], "")

    def test_pipeline_readiness_stale_approval_after_body_edit(self) -> None:
        code_dir = tempfile.TemporaryDirectory()
        self.addCleanup(code_dir.cleanup)
        self._write_repo(code_path=code_dir.name)
        self._configure_model()
        path = self._write_contrib("contribution-app-issue-1", tags=["feature-spec"])
        spec.approve(self.root, "contribution-app-issue-1")

        # Edit body after approval without re-approving.
        _p, meta, body = objects.find(self.root, "contribution", "contribution-app-issue-1")
        path.write_text(
            frontmatter.dumps(meta, body + "\nExtra edited line.\n"),
            encoding="utf-8",
        )

        snap = ui.snapshot(self.root)
        card = snap["pipeline"][0]
        self.assertEqual(card["stage"], "drafted")
        self.assertFalse(card["readiness"]["ready"])
        self.assertIn("stale_approval", card["readiness"]["missing"])
        self.assertIn("Spec edited since approval", card["readiness"]["hint"])
        self.assertEqual(card["readiness"]["fix_action"], "approve")

    def test_object_detail_spec_summary_fields(self) -> None:
        self._write_repo()
        path = self._write_contrib("contribution-app-issue-1", tags=["feature-spec"])

        # Unapproved authored spec
        detail = ui.object_detail(self.root, "contribution", "contribution-app-issue-1")
        ss = detail["spec_summary"]
        self.assertEqual(ss["criteria_count"], 2)
        self.assertEqual(ss["gate_warnings"], [])
        self.assertFalse(ss["approved"])
        self.assertFalse(ss["stale_approval"])

        # Approved spec
        spec.approve(self.root, "contribution-app-issue-1")
        detail2 = ui.object_detail(self.root, "contribution", "contribution-app-issue-1")
        ss2 = detail2["spec_summary"]
        self.assertTrue(ss2["approved"])
        self.assertFalse(ss2["stale_approval"])

        # Stale approval after edit
        _p, meta, body = objects.find(self.root, "contribution", "contribution-app-issue-1")
        path.write_text(frontmatter.dumps(meta, body + "\nEdited.\n"), encoding="utf-8")
        detail3 = ui.object_detail(self.root, "contribution", "contribution-app-issue-1")
        ss3 = detail3["spec_summary"]
        self.assertFalse(ss3["approved"])
        self.assertTrue(ss3["stale_approval"])

        # Raw non-spec issue omits spec_summary
        self._write_contrib("contribution-app-issue-9", number=9, body="Just a bug report.\n")
        raw_detail = ui.object_detail(self.root, "contribution", "contribution-app-issue-9")
        self.assertNotIn("spec_summary", raw_detail)

        # Spec with gate warnings surfaces them in gate_warnings
        self._write_contrib(
            "contribution-app-issue-10", number=10, tags=["feature-spec"],
            body="# Short spec\n\nToo short.\n",
        )
        warn_detail = ui.object_detail(self.root, "contribution", "contribution-app-issue-10")
        self.assertIn("vague-spec", warn_detail["spec_summary"]["gate_warnings"])
        self.assertIn("missing-acceptance-criteria", warn_detail["spec_summary"]["gate_warnings"])

    def test_cli_spec_approve_with_build_binds_sha_before_building(self) -> None:
        self._write_repo()
        self._write_contrib("contribution-app-issue-1", tags=["feature-spec"])

        observed: dict[str, object] = {}

        def fake_build(root, contribution, **kwargs):
            found = objects.find(root, "contribution", contribution)
            assert found is not None
            _p, meta, body = found
            observed["approved_before_build"] = spec.is_approved(meta, body)
            observed["spec_sha"] = meta.get("spec_sha")
            observed["contribution"] = contribution
            return {
                "plan": "Add /health",
                "files": ["ctx/ui.py"],
                "branch": "stead/1-add-health-endpoint",
                "commit": "abcdef1234567890",
                "checks": "",
                "published": False,
            }

        with patch("ctx.agent.build", side_effect=fake_build) as mock_build:
            with redirect_stdout(io.StringIO()) as out:
                rc = cli.main([
                    "--root", str(self.root), "spec", "approve",
                    "--contribution", "contribution-app-issue-1", "--build",
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(mock_build.call_count, 1)
        self.assertTrue(observed["approved_before_build"])
        self.assertTrue(observed["spec_sha"])
        self.assertEqual(observed["contribution"], "contribution-app-issue-1")
        self.assertIn("approved contribution-app-issue-1", out.getvalue())
        self.assertIn("branch: stead/1-add-health-endpoint", out.getvalue())

    def test_cli_spec_approve_build_refuses_invalid_spec_without_building(self) -> None:
        self._write_repo()
        self._write_contrib(
            "contribution-app-issue-2", number=2, tags=["feature-spec"],
            body="# Too thin\n\nShort.\n",
        )
        with patch("ctx.agent.build") as mock_build:
            with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                cli.main([
                    "--root", str(self.root), "spec", "approve",
                    "--contribution", "contribution-app-issue-2", "--build",
                ])
        mock_build.assert_not_called()

    def test_pipeline_readiness_cli_executor_does_not_require_model(self) -> None:
        code_dir = tempfile.TemporaryDirectory()
        self.addCleanup(code_dir.cleanup)
        self._write_repo(code_path=code_dir.name, extra={"executor": "cli"})
        self._write_contrib("contribution-app-issue-1", tags=["feature-spec"])
        spec.approve(self.root, "contribution-app-issue-1")

        # No model configured, but executor: cli manages its own model calls.
        snap = ui.snapshot(self.root)
        card = snap["pipeline"][0]
        self.assertEqual(card["stage"], "approved")
        self.assertTrue(card["readiness"]["ready"])
        self.assertEqual(card["readiness"]["missing"], [])

    def test_object_detail_skips_checkout_scan_when_plan_has_no_cli_flags(self) -> None:
        code_dir = tempfile.TemporaryDirectory()
        self.addCleanup(code_dir.cleanup)
        self._write_repo(code_path=code_dir.name)
        self._write_contrib("contribution-app-issue-1", tags=["feature-spec"])

        with patch("ctx.spec.plan_flag_warnings", return_value=[]) as mock_scan:
            ui.object_detail(self.root, "contribution", "contribution-app-issue-1")
        mock_scan.assert_not_called()

        # When the plan mentions a --flag token, plan_flag_warnings IS invoked.
        flag_body = VALID_SPEC_BODY + "Use the existing `--verbose` flag in `ctx/cli.py`.\n"
        self._write_contrib("contribution-app-issue-2", number=2, tags=["feature-spec"], body=flag_body)
        with patch("ctx.spec.plan_flag_warnings", return_value=[]) as mock_scan2:
            ui.object_detail(self.root, "contribution", "contribution-app-issue-2")
        mock_scan2.assert_called_once()

    def test_cockpit_html_exposes_readiness_and_approve_build_controls(self) -> None:
        html = ui.render_page()
        for needle in (
            "data-approval-header",
            "data-stale-approval",
            "data-approve-spec",
            "data-approve-and-build",
            "data-readiness-hint",
            "data-settings-jump",
            "Approve &amp; Build",
            "only if this repo is set to auto-publish",
        ):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()
