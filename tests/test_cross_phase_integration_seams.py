"""Cross-phase integration seam regression tests (Phases 17-22)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, config, doctor, federation, frontmatter, mcp_server, spec, ui, ui_server


class CrossPhaseIntegrationSeamTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "ws"
        self.root.mkdir(parents=True)
        with redirect_stdout(io.StringIO()):
            cli.main(["--root", str(self.root), "init"])
            cli.main(["--root", str(self.root), "repo", "add", "--title", "Acme Core", "--kind", "own"])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_doctor_accepts_approved_micro_profile_spec_and_warns_on_edit_or_unknown_profile(self) -> None:
        body = (
            "# Fix typo in status header\n\n"
            "Update the status header label in `ctx/status.py` so empty rollups display zero tasks.\n\n"
            "## Acceptance criteria\n"
            "- [ ] `ctx/status.py` renders `0 tasks` when no task files match the project.\n\n"
            "## Plan\n"
            "- Edit `ctx/status.py` (`format_header`), do not touch `ctx/cli.py`.\n"
        )
        with redirect_stdout(io.StringIO()):
            cli.main([
                "--root", str(self.root),
                "contribution", "add",
                "--title", "Fix typo in status header",
                "--repo", "repo-acme-core",
                "--kind", "issue",
                "--number", "101",
                "--profile", "micro",
            ])
        cpath = next((self.root / "context" / "contributions").glob("*.md"))
        meta, _old = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        meta["tags"] = ["feature-spec"]
        meta["profile"] = "micro"
        cpath.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

        cid = str(meta["id"])
        approved = spec.approve(self.root, cid)
        self.assertTrue(approved["sha"])

        rep = doctor.run(self.root)
        self.assertEqual(rep["errors"], [])
        mismatch = [w for w in rep["warnings"] if "spec_sha mismatch" in w["message"]]
        self.assertEqual(mismatch, [])

        # Editing the body after micro approval must trigger spec_sha mismatch.
        meta2, body2 = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        cpath.write_text(frontmatter.dumps(meta2, body2 + "\nExtra unapproved sentence.\n"), encoding="utf-8")
        rep_edited = doctor.run(self.root)
        self.assertTrue(any("spec_sha mismatch" in w["message"] for w in rep_edited["warnings"]))

        # Unknown profile value emits an unusual profile warning.
        meta2["profile"] = "turbo"
        cpath.write_text(frontmatter.dumps(meta2, body2), encoding="utf-8")
        rep_bad_prof = doctor.run(self.root)
        self.assertTrue(any("unusual profile" in w["message"] for w in rep_bad_prof["warnings"]))

    def test_test_quality_rbac_path_containment_and_shared_server_slop_guard(self) -> None:
        # 1. Editor role is blocked from /api/test-quality (admin-only).
        err = ui_server.check_permission("editor", "POST", "/api/test-quality")
        self.assertIsNotNone(err)
        self.assertIn("admin", err or "")

        # 2. Path traversal outside workspace/repo checkouts is rejected on HTTP /api/test-quality.
        outside = Path(self._tmp.name) / "test_outside.py"
        outside.write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
        st_out, raw_out, _ct = ui.dispatch(
            self.root, "POST", "/api/test-quality", {}, {"path": str(outside)}, token_ok=True
        )
        self.assertEqual(st_out, 400)
        self.assertIn("inside the Stead workspace", json.loads(raw_out)["error"])

        # Inside-workspace test file succeeds on local cockpit.
        inside = self.root / "tests_sample" / "test_inside.py"
        inside.parent.mkdir(parents=True)
        inside.write_text("def test_real():\n    x = 2 + 3\n    assert x == 5\n", encoding="utf-8")
        st_in, raw_in, _ct = ui.dispatch(
            self.root, "POST", "/api/test-quality", {}, {"path": "tests_sample/test_inside.py"}, token_ok=True
        )
        self.assertEqual(st_in, 200)
        self.assertTrue(json.loads(raw_in)["ok"])

        # 3. Shared server refuses host-file /api/slop/check while allowing snippet text check.
        config.choose(self.root, "multi")
        st_slop_path, raw_slop_path, _ct = ui.dispatch(
            self.root, "POST", "/api/slop/check", {}, {"path": "tests_sample/test_inside.py"}, token_ok=True
        )
        self.assertEqual(st_slop_path, 400)
        self.assertIn("shared server", json.loads(raw_slop_path)["error"].lower())

        st_slop_snip, raw_slop_snip, _ct = ui.dispatch(
            self.root, "POST", "/api/slop/check", {}, {"text": "x = 1\n", "rel_path": "clean.py"}, token_ok=True
        )
        self.assertEqual(st_slop_snip, 200)
        self.assertTrue(json.loads(raw_slop_snip)["ok"])

    def test_mcp_doctor_drift_and_global_mount_federation(self) -> None:
        # Create a private doc with a broken supersession link to trigger drift.
        doc_dir = self.root / "context" / "documents"
        doc_dir.mkdir(parents=True, exist_ok=True)
        (doc_dir / "doc-broken-sup.md").write_text(
            frontmatter.dumps(
                {
                    "id": "doc-broken-sup",
                    "type": "document",
                    "title": "Broken Supersession Note",
                    "status": "superseded",
                    "superseded_by": "doc-does-not-exist",
                    "visibility": "private",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Private architectural note.\n",
            ),
            encoding="utf-8",
        )

        # Normal MCP mode exposes drift when requested.
        rep_drift = mcp_server.call_tool(self.root, "doctor", {"drift": True}, public_only=False)
        self.assertIn("drift", rep_drift)
        self.assertTrue(any(d["kind"] == "supersession" for d in rep_drift["drift"]))

        # --public-only suppresses drift so private document paths/messages never leak.
        rep_pub = mcp_server.call_tool(self.root, "doctor", {"drift": True}, public_only=True)
        self.assertNotIn("drift", rep_pub)

        # Mount a peer .stead/ directory and verify global=True MCP search & timeline.
        peer_stead = Path(self._tmp.name) / "peer-repo" / ".stead"
        (peer_stead / "specs").mkdir(parents=True)
        (peer_stead / "specs" / "spec-peer-auth.md").write_text(
            frontmatter.dumps(
                {
                    "id": "contrib-peer-auth",
                    "type": "contribution",
                    "title": "Zero-knowledge token rotation",
                    "visibility": "public",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Implements zero-knowledge token rotation across federated services.\n",
            ),
            encoding="utf-8",
        )
        (peer_stead / "events.jsonl").write_text(
            json.dumps({
                "ts": "2026-12-01T12:00:00Z",
                "kind": "spec_approved",
                "target": "contrib-peer-auth",
                "repo": "repo-peer-service",
                "summary": "Approved zero-knowledge token rotation",
            }) + "\n",
            encoding="utf-8",
        )
        federation.mount_stead(self.root, "repo-peer-service", peer_stead)

        local_only = mcp_server.call_tool(
            self.root, "context_search", {"query": "zero-knowledge", "global": False}
        )
        self.assertEqual(local_only["count"], 0)

        global_hits = mcp_server.call_tool(
            self.root, "context_search", {"query": "zero-knowledge", "global": True}
        )
        self.assertGreaterEqual(global_hits["count"], 1)
        self.assertTrue(any(h.get("mounted") for h in global_hits["results"]))

        global_tl = mcp_server.call_tool(
            self.root, "context_timeline", {"global": True, "limit": 20}
        )
        self.assertTrue(any(e.get("mounted") for e in global_tl["entries"]))


if __name__ == "__main__":
    unittest.main()
