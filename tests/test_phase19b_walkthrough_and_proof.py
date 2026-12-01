"""Tests for Phase 19B: intent-grouped review walkthroughs & DLP-scrubbed acceptance proof-of-work."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import (
    agent,
    autonomy,
    cli,
    commands,
    db,
    frontmatter,
    proof,
    review,
    spec as spec_approval,
    ui,
    ui_routes,
    ui_snapshot,
    writeback,
)
from ctx.publish import publish
from tests import strip_git_hygiene

BRANCH = "stead/77-add-walkthrough-proof"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


class Phase19BWalkthroughAndProofTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="stead-p19b-")
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.root = tmp / "store"
        self.code = tmp / "repo"
        for folder in (
            "context/projects",
            "context/tasks",
            "context/documents",
            "context/meetings",
            "context/repos",
            "context/contributions",
            "context/actors",
            "inbox",
            "factories",
        ):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        self.code.mkdir()
        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test User")
        (self.code / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        (self.code / "tests").mkdir()
        (self.code / "tests/test_base.py").write_text(
            "import unittest\nfrom app import greet\n\nclass BaseTest(unittest.TestCase):\n"
            "    def test_base(self):\n        self.assertEqual(greet(), 'hi')\n",
            encoding="utf-8",
        )
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "init")

        self.repo_id = "repo-me-app"
        repo_meta = {
            "id": self.repo_id,
            "type": "repo",
            "title": "App",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "status": "active",
            "kind": "own",
            "default_branch": "main",
            "code_path": str(self.code),
            "reach": "pr",
            "checks": f'"{sys.executable}" -c "print(\'checks-ok\')"',
        }
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo_meta, "# App\n"), encoding="utf-8"
        )
        self.cid = "contribution-me-app-issue-77"
        body = (
            "Add a custom greeting option to the app entrypoint and document the new "
            "behavior clearly so callers, reviewers, and automated tests can verify "
            "the updated response end-to-end without breaking defaults.\n\n"
            "## Acceptance criteria\n"
            "- [ ] Supports custom greeting\n\n"
            "## Plan\n"
            "- Update `app.py` to support custom greeting.\n"
        )
        contrib_meta = {
            "id": self.cid,
            "type": "contribution",
            "title": "Add walkthrough proof",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "repo": self.repo_id,
            "kind": "issue",
            "number": 77,
            "role": "author",
            "state": "open",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/issue-77.md").write_text(
            frontmatter.dumps(contrib_meta, body), encoding="utf-8"
        )
        db.init_db(self.root)
        spec_approval.approve(self.root, self.cid)

    def test_classify_diff_layer_and_synthesize_walkthrough_order(self) -> None:
        self.assertEqual(review.classify_diff_layer("ctx/schema.sql"), "schema")
        self.assertEqual(review.classify_diff_layer("ctx/db.py"), "schema")
        self.assertEqual(review.classify_diff_layer("ctx/frontmatter.py"), "schema")
        self.assertEqual(review.classify_diff_layer("ctx/build.py"), "core")
        self.assertEqual(review.classify_diff_layer("ctx/latest.py"), "core")
        self.assertEqual(review.classify_diff_layer("ctx/cli.py"), "surface")
        self.assertEqual(review.classify_diff_layer("ctx/cockpit/views_pipeline.js"), "surface")
        self.assertEqual(review.classify_diff_layer("tests/test_schema.py"), "tests")
        self.assertEqual(review.classify_diff_layer("docs/guide.md"), "docs")

        steps = review.synthesize_walkthrough([
            "README.md",
            "tests/test_app.py",
            "ctx/cli.py",
            "ctx/engine.py",
            "ctx/schema.sql",
            "ctx/engine.py",
        ])
        self.assertEqual(
            [s["layer"] for s in steps],
            ["schema", "core", "surface", "tests", "docs"],
        )
        self.assertEqual(steps[1]["files"], ["ctx/engine.py"])

    def test_review_strips_hallucinated_paths_and_persists_walkthrough(self) -> None:
        diff = (
            "diff --git a/ctx/schema.sql b/ctx/schema.sql\n"
            "--- a/ctx/schema.sql\n"
            "+++ b/ctx/schema.sql\n"
            "@@ -1 +1 @@\n"
            "-CREATE TABLE a(x INT);\n"
            "+CREATE TABLE a(x INT, y TEXT);\n"
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -1 +1 @@\n"
            "-def greet(): return 'hi'\n"
            "+def greet(name='hi'): return name\n"
        )
        reply = json.dumps({
            "verdict": "approve",
            "reason": "Clean implementation with walkthrough.",
            "tests_verified": True,
            "criteria": [
                {"criterion": "Supports custom greeting", "status": "met", "evidence": "app.py:1"},
            ],
            "unmet": [],
            "walkthrough": [
                {
                    "layer": "surface",
                    "title": "App update",
                    "summary": "Updates greeting helper",
                    "files": ["app.py", "nonexistent/hallucinated.py"],
                    "criterion_indices": [0],
                    "risk": "INVALID_RISK",
                },
                {
                    "layer": "bogus_layer",
                    "title": "Schema update",
                    "summary": "Adds y column",
                    "files": ["ctx/schema.sql"],
                    "criterion_indices": [0],
                    "risk": "high",
                },
                {
                    "layer": "core",
                    "title": "Pure hallucination",
                    "summary": "Should be dropped",
                    "files": ["completely/fake.py"],
                    "criterion_indices": [],
                    "risk": "low",
                },
            ],
        })
        res = review.review_contribution(
            self.root,
            self.cid,
            runner=lambda _argv, _cwd: diff,
            responder=lambda _p: reply,
        )
        self.assertEqual(res["verdict"], "approve")
        wt = res["walkthrough"]
        self.assertEqual(len(wt), 2)
        # Sorted in WALKTHROUGH_LAYERS order: schema before surface
        self.assertEqual(wt[0]["layer"], "schema")
        self.assertEqual(wt[0]["files"], ["ctx/schema.sql"])
        self.assertEqual(wt[0]["risk"], "high")
        self.assertEqual(wt[1]["layer"], "surface")
        self.assertEqual(wt[1]["files"], ["app.py"])
        self.assertEqual(wt[1]["risk"], "low")

        doc_text = (self.root / res["record"]["path"]).read_text(encoding="utf-8")
        self.assertIn("## Walkthrough", doc_text)
        self.assertIn("[schema | high] Schema update", doc_text)
        self.assertIn("[surface | low] App update", doc_text)
        self.assertNotIn("hallucinated.py", doc_text)
        self.assertNotIn("fake.py", doc_text)

    def test_review_falls_back_to_synthesized_walkthrough_and_respects_flag(self) -> None:
        diff = (
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -1 +1 @@\n"
            "-print('a')\n"
            "+print('b')\n"
        )
        reply = json.dumps({
            "verdict": "approve",
            "reason": "Ok",
            "tests_verified": True,
            "criteria": [
                {"criterion": "Supports custom greeting", "status": "met", "evidence": "app.py:1"},
            ],
            "unmet": [],
            "walkthrough": [
                {"layer": "core", "title": "Fake", "summary": "Fake", "files": ["missing.py"]},
            ],
        })
        res = review.review(
            self.root,
            self.cid,
            runner=lambda _argv, _cwd: diff,
            responder=lambda _p: reply,
        )
        self.assertEqual(len(res["walkthrough"]), 1)
        self.assertEqual(res["walkthrough"][0]["layer"], "core")
        self.assertEqual(res["walkthrough"][0]["files"], ["app.py"])

        res_no_wt = review.review(
            self.root,
            self.cid,
            runner=lambda _argv, _cwd: diff,
            responder=lambda _p: reply,
            walkthrough=False,
        )
        self.assertEqual(res_no_wt["walkthrough"], [])
        doc_no_wt = (self.root / res_no_wt["record"]["path"]).read_text(encoding="utf-8")
        self.assertNotIn("## Walkthrough", doc_no_wt)

    def test_proof_dlp_scrubbing_cap_and_acceptance_wiring(self) -> None:
        secret_oai = "sk-proj-1234567890abcdef1234567890abcdef"
        secret_gh = "ghp_1234567890abcdef1234567890abcdef1234"
        long_output = f"start {secret_oai} mid {secret_gh} " + ("x" * 5000) + " end-marker"
        rec = proof.record_proof(
            self.root,
            self.cid,
            command="pytest -q",
            exit_code=0,
            ok=True,
            duration_ms=42,
            output=long_output,
            commit="deadbeef",
        )
        self.assertEqual(len(rec["command_sha"]), 16)
        self.assertLessEqual(len(rec["output_excerpt"]), 4_000)
        self.assertTrue(rec["output_excerpt"].endswith("end-marker"))
        self.assertNotIn(secret_oai, rec["output_excerpt"])
        self.assertNotIn(secret_gh, rec["output_excerpt"])
        loaded = proof.load_proof(self.root, self.cid)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["commit"], "deadbeef")
        self.assertTrue((self.root / "private/proofs" / f"{self.cid}.json").is_file())

        # Wire into spec.run_acceptance + review.review + ui_snapshot.object_detail
        acc_cmd = f'"{sys.executable}" -c "print(\'ok-{secret_gh}\')"'
        commands.cmd_contribution_set(self.root, self.cid, acceptance=acc_cmd)
        spec_approval.approve(self.root, self.cid)
        acc_res = spec_approval.run_acceptance(self.root, self.cid)
        self.assertTrue(acc_res["ok"])
        self.assertIn("proof", acc_res)
        self.assertNotIn(secret_gh, acc_res["proof"]["output_excerpt"])
        self.assertIn("[REDACTED]", acc_res["proof"]["output_excerpt"])

        detail = ui_snapshot.object_detail(self.root, "contribution", self.cid)
        self.assertIsNotNone(detail.get("proof"))
        self.assertTrue(detail["proof"]["ok"])

        diff = (
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -1 +1 @@\n"
            "-print('a')\n"
            "+print('b')\n"
        )
        reply = json.dumps({
            "verdict": "approve",
            "reason": "Verified.",
            "tests_verified": True,
            "criteria": [
                {"criterion": "Supports custom greeting", "status": "met", "evidence": "app.py:1"},
            ],
            "unmet": [],
        })
        rev_res = review.review(
            self.root,
            self.cid,
            runner=lambda _argv, _cwd: diff,
            responder=lambda _p: reply,
        )
        self.assertIsNotNone(rev_res.get("proof"))
        self.assertTrue(rev_res["proof"]["ok"])

    def test_agent_build_records_acceptance_proof(self) -> None:
        ui.set_repo(
            self.root,
            self.repo_id,
            {"checks": f'"{sys.executable}" -m unittest discover -s tests'},
        )
        acc_cmd = f'"{sys.executable}" -c "print(\'build-acc-ok\')"'
        commands.cmd_contribution_set(self.root, self.cid, acceptance=acc_cmd)
        spec_approval.approve(self.root, self.cid)

        replies = iter([
            json.dumps({
                "action": "plan",
                "summary": "1. Update app.py greet() to accept an optional name. 2. Add tests/test_greet.py.",
            }),
            json.dumps({
                "action": "read",
                "path": "app.py",
            }),
            json.dumps({
                "action": "write",
                "path": "app.py",
                "content": "def greet(name=''):\n    return f'hi {name}' if name else 'hi'\n",
            }),
            json.dumps({
                "action": "write",
                "path": "tests/test_greet.py",
                "content": "import unittest\nfrom app import greet\n\nclass T(unittest.TestCase):\n    def test_g(self):\n        self.assertEqual(greet('x'), 'hi x')\n",
            }),
            json.dumps({
                "action": "finish",
                "summary": "Added custom greeting support.",
            }),
        ])
        build_res = agent.build(
            self.root,
            self.cid,
            responder=lambda _p: next(replies),
        )
        self.assertTrue(build_res["ok"])
        loaded = proof.load_proof(self.root, self.cid)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertTrue(loaded["ok"])
        self.assertIn("build-acc-ok", loaded["output_excerpt"])
        self.assertEqual(loaded["commit"], build_res["commit"])

    def test_publish_include_proof_own_vs_oss_and_dlp(self) -> None:
        autonomy.set_repo(self.root, self.repo_id, reach="pr", code_path=str(self.code))
        secret_oai = "sk-proj-9999999999abcdef9999999999abcdef"
        proof.record_proof(
            self.root,
            self.cid,
            command="python -m unittest",
            exit_code=0,
            ok=True,
            duration_ms=85,
            output=f"Ran 3 tests OK {secret_oai}",
            commit="abc1234",
        )
        # Seed a review-record with walkthrough
        writeback.record_review(self.root, self.cid, {
            "verdict": "approve",
            "reason": "Looks good.",
            "walkthrough": [
                {
                    "layer": "core",
                    "title": "Greeting helper",
                    "summary": f"Updated app.py (note {secret_oai})",
                    "files": ["app.py"],
                    "risk": "low",
                }
            ],
        })

        captured_own = {}

        def runner_own(argv, _cwd):
            argv = strip_git_hygiene(argv)
            if argv[:2] == ["git", "branch"] and "--list" in argv:
                return BRANCH + "\n"
            if argv[:3] == ["git", "rev-list", "--count"]:
                return "1\n"
            if argv[:3] == ["git", "diff", "--name-status"]:
                return "M\tapp.py\n"
            if argv[:3] == ["git", "push", "-u"]:
                return ""
            if argv[:3] == ["gh", "pr", "create"]:
                captured_own["body"] = argv[argv.index("--body") + 1]
                return "https://github.com/me/app/pull/1\n"
            raise AssertionError(argv)

        opened = publish(self.root, self.cid, runner=runner_own, include_proof=True)
        self.assertTrue(opened["proof_included"])
        body_own = captured_own["body"]
        self.assertIn("<details>\n<summary>Verification & Walkthrough</summary>", body_own)
        self.assertIn("Acceptance Proof-of-Work", body_own)
        self.assertIn("Review Walkthrough", body_own)
        self.assertIn("[core | low] Greeting helper", body_own)
        self.assertNotIn(secret_oai, body_own)

        # Switch repo to kind: oss -> include_proof=True must skip cleanly
        ui.set_repo(self.root, self.repo_id, {"kind": "oss"})
        captured_oss = {}

        def runner_oss(argv, _cwd):
            argv = strip_git_hygiene(argv)
            if argv[:2] == ["git", "branch"] and "--list" in argv:
                return BRANCH + "\n"
            if argv[:3] == ["git", "rev-list", "--count"]:
                return "1\n"
            if argv[:3] == ["git", "diff", "--name-status"]:
                return "M\tapp.py\n"
            if argv[:3] == ["git", "push", "-u"]:
                return ""
            if argv[:3] == ["gh", "pr", "create"]:
                captured_oss["body"] = argv[argv.index("--body") + 1]
                return "https://github.com/me/app/pull/2\n"
            raise AssertionError(argv)

        opened_oss = publish(self.root, self.cid, runner=runner_oss, include_proof=True)
        self.assertFalse(opened_oss["proof_included"])
        self.assertNotIn("Verification & Walkthrough", captured_oss["body"])

    def test_cli_and_cockpit_parity_for_walkthrough_and_include_proof(self) -> None:
        # CLI parser flags exist
        ns_rev = cli.build_parser().parse_args(
            ["review", "--contribution", self.cid, "--walkthrough", "--json"]
        )
        self.assertTrue(ns_rev.walkthrough)
        self.assertTrue(ns_rev.json)
        ns_rev_no = cli.build_parser().parse_args(
            ["review", "--contribution", self.cid, "--no-walkthrough"]
        )
        self.assertFalse(ns_rev_no.walkthrough)
        ns_pub = cli.build_parser().parse_args(
            ["factory", "publish", "--contribution", self.cid, "--include-proof"]
        )
        self.assertTrue(ns_pub.include_proof)
        ns_bld = cli.build_parser().parse_args(
            ["build", "--contribution", self.cid, "--publish", "--include-proof"]
        )
        self.assertTrue(ns_bld.include_proof)
        ns_acc = cli.build_parser().parse_args(
            ["spec", "acceptance", "--contribution", self.cid, "--json"]
        )
        self.assertTrue(ns_acc.json)

        # CLI `stead spec acceptance --json`
        acc_cmd = f'"{sys.executable}" -c "print(\'cli-acc-ok\')"'
        commands.cmd_contribution_set(self.root, self.cid, acceptance=acc_cmd)
        spec_approval.approve(self.root, self.cid)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "spec", "acceptance", "--contribution", self.cid, "--json"])
        self.assertEqual(rc, 0)
        acc_json = json.loads(buf.getvalue())
        self.assertTrue(acc_json["proof"]["ok"])

        # CLI `stead review --walkthrough --json`
        diff = (
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -1 +1 @@\n"
            "-print('a')\n"
            "+print('b')\n"
        )
        reply = json.dumps({
            "verdict": "approve",
            "reason": "All met",
            "tests_verified": True,
            "criteria": [
                {"criterion": "Supports custom greeting", "status": "met", "evidence": "app.py:1"},
            ],
            "unmet": [],
        })
        rev_buf = io.StringIO()
        with (
            patch("ctx.review._run", return_value=diff),
            patch("ctx.models.resolve", return_value={"provider": "openai", "name": "gpt-4.1", "call_timeout": 30}),
            patch("ctx.models.complete", return_value=reply),
            redirect_stdout(rev_buf),
        ):
            rc_rev = cli.main(["--root", str(self.root), "review", "--contribution", self.cid, "--walkthrough", "--json"])
        self.assertEqual(rc_rev, 0)
        rev_json = json.loads(rev_buf.getvalue())
        self.assertEqual(rev_json["walkthrough"][0]["files"], ["app.py"])
        self.assertTrue(rev_json["proof"]["ok"])

        # Cockpit route parity: POST /api/factory/publish forwards include_proof
        ctx_req = ui_routes.RequestContext(
            root=self.root,
            query={},
            payload={"contribution": self.cid, "confirm": True, "include_proof": True},
            port=8765,
            session_actor="actor-local",
            session_role="admin",
            tasks=None,  # type: ignore[arg-type]
            tls_enabled=False,
        )
        with patch("ctx.ui.publish_contribution", return_value={"ok": True, "url": "https://example/pr/1"}) as mock_pub:
            res = ui_routes._post_factory_publish(ctx_req)
        self.assertTrue(res["ok"])
        mock_pub.assert_called_once_with(self.root, self.cid, include_proof=True)

        # CLI `stead factory publish --include-proof` calls publish(..., include_proof=True)
        with patch("ctx.publish.publish", return_value={"repo": self.repo_id, "branch": BRANCH, "base": "main", "reach": "pr", "url": "https://example/pr/1"}) as mock_cli_pub, redirect_stdout(io.StringIO()):
            rc_pub = cli.main(["--root", str(self.root), "factory", "publish", "--contribution", self.cid, "--include-proof"])
        self.assertEqual(rc_pub, 0)
        self.assertTrue(mock_cli_pub.call_args.kwargs.get("include_proof"))


if __name__ == "__main__":
    unittest.main()
