"""Tests for issue #250: one-click build failure recovery & shared-server CLI hints."""

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ctx import agent, cli_handlers, commands, db, frontmatter, spec, ui, ui_snapshot, writeback


def _make_approved_spec(root: Path) -> tuple[str, str]:
    """Create a repo + approved feature-spec contribution and return (repo_id, contrib_id)."""
    db.init_db(root)
    commands.cmd_repo_add(root, "demo-repo", "https://github.com/org/demo", "own", "active")
    repo_id = "repo-org-demo"
    commands.cmd_contribution_add(
        root, "Add recovery banner", repo_id, "issue", 250,
        "https://github.com/org/demo/issues/250", "author", "open",
    )
    from ctx import objects
    cpath, meta, _body = next(objects.iter_objects(root, "contribution"))
    cid = str(meta["id"])
    meta["tags"] = ["feature-spec"]
    body = (
        "# Add recovery banner\n\n"
        "Show plain-English failure recovery guidance and one-click recovery actions "
        "on pipeline cards and contribution detail drawers whenever the latest build "
        "record for an approved spec fails, and provide copyable CLI commands on shared servers.\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] Failure reasons map to plain-English guidance and recovery actions.\n\n"
        "## Plan\n\n"
        "Update `ctx/ui_snapshot.py` and `ctx/cockpit/views.js`.\n"
    )
    cpath.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
    spec.approve(root, cid)
    return repo_id, cid


class FailureRecoveryTests(unittest.TestCase):
    def test_failure_recovery_mapping(self):
        cases = [
            ("timeout", ["settings-model", "retry"], "timed out"),
            ("checks", ["resume", "retry"], "checks failed"),
            ("infrastructure", ["clear-lock", "retry"], "lock"),
            ("budget", ["settings-factory", "retry"], "budget"),
            ("gate", ["repo-settings"], "safety gate"),
            ("tamper", ["repo-settings"], "safety gate"),
            ("protocol", ["retry"], "inspect build record"),
            ("build", ["retry"], "inspect build record"),
        ]
        for reason, expected_actions, snippet in cases:
            rec = {
                "id": f"document-build-{reason}",
                "outcome": "failed",
                "reason": reason,
                "error": f"simulated {reason} error",
            }
            out = ui_snapshot._failure_recovery(rec, "contribution-demo")
            self.assertIsNotNone(out, reason)
            self.assertEqual(out["reason"], reason)
            self.assertEqual(out["recovery_actions"], expected_actions)
            self.assertIn(snippet, out["guidance"].lower())
            self.assertEqual(out["record_id"], f"document-build-{reason}")
            self.assertIn("simulated", out["error"])

    def test_failure_recovery_ignores_non_failed_records(self):
        self.assertIsNone(ui_snapshot._failure_recovery(None, "contribution-demo"))
        self.assertIsNone(ui_snapshot._failure_recovery({"outcome": "committed"}, "contribution-demo"))

    def test_pipeline_card_and_object_detail_expose_last_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo_id, cid = _make_approved_spec(root)
            rec = writeback.record_failure(
                root, cid, agent.BuildError("unit tests failed", reason="checks"),
                reason="checks",
            )
            snap = ui_snapshot.snapshot(root)
            card = next(c for c in snap["pipeline"] if c["act_id"] == cid)
            self.assertIn("last_failure", card)
            lf = card["last_failure"]
            self.assertEqual(lf["reason"], "checks")
            self.assertEqual(lf["recovery_actions"], ["resume", "retry"])
            self.assertEqual(lf["record_id"], rec["id"])
            self.assertIn("unit tests failed", lf["error"])

            detail = ui_snapshot.object_detail(root, "contribution", cid)
            self.assertIn("last_failure", detail)
            self.assertEqual(detail["last_failure"]["reason"], "checks")
            self.assertEqual(detail["flow"]["last_failure"]["reason"], "checks")

    def test_snapshot_exposes_session_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            # Local single-user mode always exposes admin
            snap_local = ui_snapshot.snapshot(root)
            self.assertEqual(snap_local["session_role"], "admin")
            snap_local_forced = ui_snapshot.snapshot(root, session_role="viewer")
            self.assertEqual(snap_local_forced["session_role"], "admin")

            # Shared server mode exposes the passed role
            token = ui._SERVER_DEPLOYMENT.set("multi")
            try:
                snap_viewer = ui_snapshot.snapshot(root, session_role="viewer")
                self.assertEqual(snap_viewer["session_role"], "viewer")
                self.assertTrue(snap_viewer["shared_server"])
                snap_editor = ui_snapshot.snapshot(root, session_role="editor")
                self.assertEqual(snap_editor["session_role"], "editor")
            finally:
                ui._SERVER_DEPLOYMENT.reset(token)

    def test_cli_handle_build_prints_recovery_hint_on_build_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = argparse.Namespace(
                contribution="contribution-demo",
                publish=False,
                merge=False,
                resume=False,
                retry=False,
                wait=False,
                wait_minutes=15,
                repair_rounds=2,
                steps=10,
                max_minutes=10,
                max_tokens=None,
                max_cost=None,
            )
            with mock.patch("ctx.autonomy.repo_auto_publish", return_value=False), \
                 mock.patch("ctx.agent.build", side_effect=agent.BuildError("timed out", reason="timeout")):
                with self.assertRaises(SystemExit) as ctx_exc:
                    cli_handlers._handle_build(args, root)
            msg = str(ctx_exc.exception)
            self.assertIn("timed out", msg)
            self.assertIn("Hint:", msg)
            self.assertIn("python -m stead build --contribution contribution-demo --retry", msg)

    def test_cockpit_html_parity_markers(self):
        html = ui.render_page()
        for marker in (
            "data-failure-recovery",
            "data-recovery-retry",
            "data-recovery-resume",
            "data-recovery-clear-lock",
            "data-copy-cli",
            "data-role-badge",
        ):
            self.assertIn(marker, html, f"missing cockpit marker: {marker}")


if __name__ == "__main__":
    unittest.main()
