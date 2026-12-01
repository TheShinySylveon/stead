"""Tests for Phase 22A: repo-scoped custom factories, inbound PR sync & OSS maintainer triage."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import cli, db, frontmatter, model_evals, objects, pr_triage, scaffold, ui


class Phase22aInboundPrTriageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in (
            "projects",
            "tasks",
            "documents",
            "meetings",
            "repos",
            "contributions",
            "actors",
        ):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        db.init_db(self.root)
        self.repo_path = self.root / "context" / "repos" / "acme-widget.md"
        self.repo_path.write_text(
            frontmatter.dumps(
                {
                    "id": "repo-acme-widget",
                    "type": "repo",
                    "title": "acme/widget",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                    "status": "active",
                    "kind": "oss",
                    "url": "https://github.com/acme/widget",
                },
                "# acme/widget\n\nKeep PRs focused and well tested.\n",
            ),
            encoding="utf-8",
        )
        db.init_db(self.root)

    def test_scaffold_inbound_pr_triage_preset_and_eval_run(self) -> None:
        with redirect_stdout(io.StringIO()):
            rc = cli.main(["--root", str(self.root), "factory", "new", "--template", "inbound-pr-triage"])
        self.assertEqual(rc, 0)

        fdir = self.root / "factories" / "inbound-pr-triage"
        self.assertTrue((fdir / "FACTORY.md").is_file())
        self.assertTrue((fdir / "prompts" / "v1.md").is_file())
        self.assertTrue((fdir / "evals" / "eval-inbound-pr-triage.json").is_file())

        meta, fbody = frontmatter.parse((fdir / "FACTORY.md").read_text(encoding="utf-8"))
        self.assertEqual(meta["input"], "repo")
        self.assertEqual(meta["template"], "inbound-pr-triage")
        self.assertEqual(meta["title"], "Inbound OSS PR triage")
        self.assertIn("NEVER", (fdir / "prompts" / "v1.md").read_text(encoding="utf-8").upper())
        self.assertIn("post", fbody.lower())

        eval_check = model_evals.run_eval_checks(self.root, "inbound-pr-triage")
        self.assertTrue(eval_check["ok"], eval_check["problems"])

        custom_repo_dir = scaffold.scaffold(
            self.root, "custom-repo-audit", "Audit one repo", input_kind="repo",
        )
        custom_meta = scaffold.factory_meta(self.root, custom_repo_dir.name)
        self.assertEqual(custom_meta["input"], "repo")

        with redirect_stdout(io.StringIO()) as out:
            rc_eval = cli.main(["--root", str(self.root), "eval", "run", "--factory", "inbound-pr-triage"])
        self.assertEqual(rc_eval, 0)
        self.assertIn("ok", out.getvalue().lower())

    def test_sync_inbound_prs_triage_buckets_and_bundle_assembly(self) -> None:
        with redirect_stdout(io.StringIO()):
            cli.main(["--root", str(self.root), "factory", "new", "--template", "inbound-pr-triage"])

        mock_prs = [
            {
                "number": 101,
                "title": "Fix typo and edge-case validation",
                "url": "https://github.com/acme/widget/pull/101",
                "author": {"login": "alice"},
                "additions": 25,
                "deletions": 15,
                "files": [{"path": "src/validate.py"}, {"path": "tests/test_validate.py"}],
                "body": "Small fix for empty string validation.",
                "statusCheckRollup": [{"conclusion": "SUCCESS", "status": "COMPLETED"}],
                "reviewDecision": "REVIEW_REQUIRED",
            },
            {
                "number": 102,
                "title": "Fix parser crash option A",
                "url": "https://github.com/acme/widget/pull/102",
                "author": {"login": "bob"},
                "additions": 30,
                "deletions": 10,
                "files": [{"path": "src/parser_a.py"}, {"path": "tests/test_parser_a.py"}],
                "body": "Fixes #42 by handling EOF cleanly.",
                "statusCheckRollup": [{"conclusion": "SUCCESS", "status": "COMPLETED"}],
                "reviewDecision": "",
            },
            {
                "number": 103,
                "title": "Fix parser crash option B",
                "url": "https://github.com/acme/widget/pull/103",
                "author": {"login": "carol"},
                "additions": 20,
                "deletions": 5,
                "files": [{"path": "src/parser_b.py"}, {"path": "tests/test_parser_b.py"}],
                "body": "Closes #42 with an iterative guard.",
                "statusCheckRollup": [{"conclusion": "SUCCESS", "status": "COMPLETED"}],
                "reviewDecision": "",
            },
            {
                "number": 104,
                "title": "Tweak GitHub workflow permissions",
                "url": "https://github.com/acme/widget/pull/104",
                "author": {"login": "dave"},
                "additions": 10,
                "deletions": 2,
                "files": [{"path": ".github/workflows/ci.yml"}],
                "body": "Updates CI trigger.",
                "statusCheckRollup": [{"conclusion": "SUCCESS", "status": "COMPLETED"}],
                "reviewDecision": "",
            },
            {
                "number": 105,
                "title": "Refactor widget engine architecture",
                "url": "https://github.com/acme/widget/pull/105",
                "author": {"login": "erin"},
                "additions": 260,
                "deletions": 140,
                "files": [{"path": "src/engine.py"}, {"path": "tests/test_engine.py"}],
                "body": "Large structural cleanup across the engine.",
                "statusCheckRollup": [{"conclusion": "SUCCESS", "status": "COMPLETED"}],
                "reviewDecision": "",
            },
        ]

        res = pr_triage.sync_inbound_prs(
            self.root,
            "repo-acme-widget",
            limit=30,
            fetcher=lambda owner_name, limit: mock_prs,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["repo"], "repo-acme-widget")
        self.assertEqual(res["synced"], 5)

        # Verify persisted frontmatter + index + preservation of local edits
        pr101_found = objects.find(self.root, "contribution", "contribution-acme-widget-pr-101")
        self.assertIsNotNone(pr101_found)
        _pr101_path, pr101_meta, _pr101_body = pr101_found
        self.assertEqual(pr101_meta["kind"], "pr")
        self.assertEqual(pr101_meta["role"], "reviewer")
        self.assertEqual(pr101_meta["state"], "open")
        self.assertEqual(pr101_meta["visibility"], "public")
        self.assertIn("inbound-pr", pr101_meta["tags"])
        self.assertEqual(pr101_meta["pr_author"], "alice")
        self.assertEqual(pr101_meta["changed_files"], ["src/validate.py", "tests/test_validate.py"])

        # Simulate local user edit to PR #102 body & custom tag; re-sync must preserve both
        pr102_path, pr102_meta, _ = objects.find(self.root, "contribution", "contribution-acme-widget-pr-102")
        pr102_meta["tags"] = ["inbound-pr", "needs-bench"]
        pr102_path.write_text(frontmatter.dumps(pr102_meta, "# Local maintainer note\n\nKeep me.\n"), encoding="utf-8")
        pr_triage.sync_inbound_prs(self.root, "repo-acme-widget", fetcher=lambda owner, limit: mock_prs)
        _, pr102_meta_after, pr102_body_after = objects.find(self.root, "contribution", "contribution-acme-widget-pr-102")
        self.assertIn("needs-bench", pr102_meta_after["tags"])
        self.assertIn("Local maintainer note", pr102_body_after)
        self.assertEqual(pr102_meta_after["closing_issues"], ["#42"])

        # Verify deterministic bucketing
        report = pr_triage.triage_repo_prs(self.root, "repo-acme-widget")
        self.assertTrue(report["ok"])
        self.assertEqual(report["total"], 5)
        self.assertEqual(report["counts"], {
            "quick_win": 1,
            "contested": 2,
            "slop_or_gate_risk": 1,
            "needs_arch_review": 1,
        })
        self.assertEqual([p["number"] for p in report["buckets"]["quick_win"]], [101])
        self.assertEqual([p["number"] for p in report["buckets"]["contested"]], [102, 103])
        self.assertEqual([p["number"] for p in report["buckets"]["slop_or_gate_risk"]], [104])
        self.assertEqual([p["number"] for p in report["buckets"]["needs_arch_review"]], [105])

        # Verify CLI pr-triage --json
        with redirect_stdout(io.StringIO()) as triage_out:
            rc_triage = cli.main(["--root", str(self.root), "pr-triage", "--repo", "repo-acme-widget", "--json"])
        self.assertEqual(rc_triage, 0)
        parsed = json.loads(triage_out.getvalue())
        self.assertEqual(parsed["counts"]["quick_win"], 1)

        # Verify shadow bundle assembly with zero network/LLM calls
        with redirect_stdout(io.StringIO()) as run_out:
            rc_run = cli.main([
                "--root", str(self.root), "factory", "run",
                "--factory", "inbound-pr-triage",
                "--repo", "repo-acme-widget",
                "--shadow",
            ])
        self.assertEqual(rc_run, 0)
        self.assertIn("quick_win=1", run_out.getvalue())

        runs = list((self.root / "factories" / "inbound-pr-triage" / "runs").iterdir())
        self.assertEqual(len(runs), 1)
        bundle_md = (runs[0] / "bundle.md").read_text(encoding="utf-8")
        prompt_md = (runs[0] / "prompt.md").read_text(encoding="utf-8")
        self.assertIn("PR #101", bundle_md)
        self.assertIn("PR #102", bundle_md)
        self.assertIn(".github/workflows/ci.yml", bundle_md)
        self.assertIn("NEVER post upstream comments", prompt_md)

    def test_jaccard_overlap_missing_tests_and_slop_detection(self) -> None:
        mock_prs = [
            {
                "number": 201,
                "title": "Overlap PR 1",
                "url": "https://github.com/acme/widget/pull/201",
                "author": {"login": "u1"},
                "additions": 20,
                "deletions": 5,
                "files": [{"path": "src/shared.py"}, {"path": "tests/test_shared.py"}],
                "body": "Refactors shared helper.",
                "ci": "pass",
            },
            {
                "number": 202,
                "title": "Overlap PR 2",
                "url": "https://github.com/acme/widget/pull/202",
                "author": {"login": "u2"},
                "additions": 25,
                "deletions": 5,
                "files": [{"path": "src/shared.py"}, {"path": "tests/test_shared.py"}, {"path": "docs/shared.md"}],
                "body": "Also edits shared helper.",
                "ci": "pass",
            },
            {
                "number": 203,
                "title": "Small code PR without tests",
                "url": "https://github.com/acme/widget/pull/203",
                "author": {"login": "u3"},
                "additions": 15,
                "deletions": 2,
                "files": [{"path": "src/no_tests.py"}],
                "body": "Quick code change.",
                "ci": "pass",
            },
            {
                "number": 204,
                "title": "PR with bare except and hollow test",
                "url": "https://github.com/acme/widget/pull/204",
                "author": {"login": "u4"},
                "additions": 20,
                "deletions": 0,
                "files": [{"path": "src/risky.py"}, {"path": "tests/test_risky.py"}],
                "body": (
                    "```python\ntry:\n    do_thing()\nexcept:\n    pass\n```\n\n"
                    "```python\ndef test_smoke():\n    assert True\n```\n"
                ),
                "ci": "pass",
            },
        ]
        pr_triage.sync_inbound_prs(self.root, "repo-acme-widget", fetcher=lambda *_: mock_prs)
        report = pr_triage.triage_repo_prs(self.root, "repo-acme-widget")
        by_num = {item["number"]: item for item in report["items"]}

        # 2/3 Jaccard = 0.667 >= 0.5 -> contested
        self.assertEqual(by_num[201]["bucket"], "contested")
        self.assertEqual(by_num[202]["bucket"], "contested")
        self.assertIn("contribution-acme-widget-pr-202", by_num[201]["contested_with"])

        # Missing tests on code change -> needs_arch_review with missing-tests risk flag
        self.assertEqual(by_num[203]["bucket"], "needs_arch_review")
        self.assertIn("missing-tests", by_num[203]["risk_flags"])

        # Bare except + tautological assert -> slop_or_gate_risk
        self.assertEqual(by_num[204]["bucket"], "slop_or_gate_risk")
        self.assertTrue(any(f.startswith("slop:") for f in by_num[204]["risk_flags"]))
        self.assertTrue(any(f.startswith("test-quality:") for f in by_num[204]["risk_flags"]))

    def test_cli_and_cockpit_parity_for_templates_triage_and_sync(self) -> None:
        # 1. POST /api/factory/new with template=inbound-pr-triage
        status, body, _ = ui.dispatch(
            self.root,
            "POST",
            "/api/factory/new",
            {},
            {"template": "inbound-pr-triage"},
            token_ok=True,
        )
        self.assertEqual(status, 200, body)
        created = json.loads(body)
        self.assertEqual(created["name"], "inbound-pr-triage")
        self.assertEqual(created["input"], "repo")
        self.assertEqual(created["template"], "inbound-pr-triage")

        # 2. Seed inbound PRs and query GET /api/pr-triage
        pr_triage.sync_inbound_prs(
            self.root,
            "repo-acme-widget",
            fetcher=lambda *_: [
                {
                    "number": 7,
                    "title": "Add docs test",
                    "url": "https://github.com/acme/widget/pull/7",
                    "author": {"login": "dana"},
                    "additions": 10,
                    "deletions": 2,
                    "files": [{"path": "docs/readme.md"}],
                    "body": "Clarifies setup.",
                    "ci": "pass",
                }
            ],
        )
        status, body, _ = ui.dispatch(
            self.root,
            "GET",
            "/api/pr-triage",
            {"repo": "repo-acme-widget"},
            None,
            token_ok=True,
        )
        self.assertEqual(status, 200, body)
        triage_json = json.loads(body)
        self.assertEqual(triage_json["counts"]["quick_win"], 1)
        self.assertIn("Inbound PR triage", triage_json["markdown"])

        # Allowed-repo scoping enforced on /api/pr-triage
        status_denied, _, _ = ui.dispatch(
            self.root,
            "GET",
            "/api/pr-triage",
            {"repo": "repo-acme-widget"},
            None,
            token_ok=True,
            allowed_repos={"repo-other"},
        )
        self.assertEqual(status_denied, 403)

        # 3. POST /api/factory/run with repo input
        status, body, _ = ui.dispatch(
            self.root,
            "POST",
            "/api/factory/run",
            {},
            {"factory": "inbound-pr-triage", "repo": "repo-acme-widget"},
            token_ok=True,
        )
        self.assertEqual(status, 200, body)
        run_res = json.loads(body)
        self.assertEqual(run_res["repo"], "repo-acme-widget")

        # 4. POST /api/sync with inbound_prs=true forwards to sync.sync_github(..., inbound_prs=True)
        with patch("ctx.sync.sync_github", return_value={
            "offline": False,
            "repos_scope": ["acme/widget"],
            "fetched": 0,
            "new": 0,
            "updated": 0,
            "inbound_prs": 1,
            "reconciled": 0,
            "reconciled_prs": 0,
            "issues_removed": 0,
            "issues_closed": 0,
            "repos": 1,
            "contributions": 1,
        }) as mocked_sync:
            status, body, _ = ui.dispatch(
                self.root,
                "POST",
                "/api/sync",
                {},
                {"offline": False, "repos": ["acme/widget"], "inbound_prs": True},
                token_ok=True,
            )
            self.assertEqual(status, 200, body)
            self.assertTrue(mocked_sync.called)
            self.assertTrue(mocked_sync.call_args.kwargs.get("inbound_prs"))

            with redirect_stdout(io.StringIO()):
                rc_sync = cli.main([
                    "--root", str(self.root),
                    "sync", "github", "--repo", "acme/widget", "--inbound-prs",
                ])
            self.assertEqual(rc_sync, 0)
            self.assertTrue(mocked_sync.call_args.kwargs.get("inbound_prs"))

        # 5. Cockpit HTML parity markers
        html = ui.render_page()
        for needle in (
            'name="template"',
            'value="inbound-pr-triage"',
            'name="input"',
            '<option value="repo">repo</option>',
            'id="sync-inbound-prs"',
            "data-pr-triage=",
            "/api/pr-triage?repo=",
        ):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()
