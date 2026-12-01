"""Tests for Phase 18B: deterministic context-drift linter and first-class rejection memory."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import bundle, cli, commands, db, doctor, drift, events, factory, frontmatter, spec, ui


def _init_store(root: Path) -> None:
    for folder in (
        "projects",
        "tasks",
        "documents",
        "meetings",
        "repos",
        "contributions",
        "actors",
    ):
        (root / "context" / folder).mkdir(parents=True, exist_ok=True)
    (root / "inbox").mkdir(exist_ok=True)
    factory.seed_builtin_factories(root)
    db.init_db(root)


class ContextDriftTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        _init_store(self.root)
        self.code = self.root / "checkout"
        (self.code / "ctx").mkdir(parents=True)
        (self.code / "ctx" / "mod.py").write_text(
            "MAX_ITEMS = 10\n\nclass Helper:\n    pass\n\ndef real_func():\n    return 1\n",
            encoding="utf-8",
        )
        (self.root / "context/repos/demo.md").write_text(
            frontmatter.dumps(
                {
                    "id": "repo-demo",
                    "type": "repo",
                    "title": "Demo",
                    "kind": "own",
                    "status": "active",
                    "code_path": str(self.code),
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Main module is `ctx/mod.py`.\n",
            ),
            encoding="utf-8",
        )

    def test_clean_citations_and_valid_supersession_pass(self) -> None:
        (self.root / "context/documents/old-adr.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-old-adr",
                    "type": "document",
                    "title": "Old ADR",
                    "repo": "repo-demo",
                    "status": "superseded",
                    "superseded_by": "document-new-adr",
                    "created": "2026-11-01",
                    "updated": "2026-11-15",
                },
                "Old approach.\n",
            ),
            encoding="utf-8",
        )
        (self.root / "context/documents/new-adr.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-new-adr",
                    "type": "document",
                    "title": "New ADR",
                    "repo": "repo-demo",
                    "status": "active",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                (
                    "Uses `ctx/mod.py`, `ctx.mod.real_func`, `ctx/mod.py:Helper`, and `ctx.mod.MAX_ITEMS`.\n"
                    "Ignores placeholders like `examples/demo/file.py`, `<owner>/<repo>.py`, "
                    "`factories/feature-builder/runs/r1/bundle.md`, `.stead/repo.md`, and `foo/.../bar.py`.\n"
                ),
            ),
            encoding="utf-8",
        )
        self.assertEqual(drift.check_drift(self.root), [])
        base_report = doctor.run(self.root)
        self.assertNotIn("drift", base_report)
        self.assertEqual(base_report["errors"], [])
        self.assertEqual(base_report["warnings"], [])

        drift_report = doctor.run(self.root, drift=True)
        self.assertEqual(drift_report["drift"], [])
        self.assertEqual(drift_report["warnings"], [])

    def test_flags_dead_path_and_dead_symbol_in_doc_and_stead_dir(self) -> None:
        (self.root / "context/documents/stale-notes.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-stale-notes",
                    "type": "document",
                    "title": "Stale Notes",
                    "repo": "repo-demo",
                    "status": "active",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                (
                    "See `ctx/ghost_file.py` and `ctx.mod.missing_func` "
                    "and `ctx/mod.py:GhostClass`.\n"
                ),
            ),
            encoding="utf-8",
        )
        (self.code / ".stead").mkdir(parents=True)
        (self.code / ".stead" / "spec.md").write_text(
            "# Exported Spec\nTouches `src/deleted.py`.\n",
            encoding="utf-8",
        )
        findings = drift.check_drift(self.root)
        kinds = {item["kind"] for item in findings}
        self.assertEqual(kinds, {"dead-path", "dead-symbol"})
        self.assertTrue(any("ctx/ghost_file.py" in f["message"] for f in findings))
        self.assertTrue(any("src/deleted.py" in f["message"] for f in findings))
        self.assertTrue(any("missing_func" in f["message"] for f in findings))
        self.assertTrue(any("GhostClass" in f["message"] for f in findings))
        self.assertTrue(all(f.get("repo") == "repo-demo" for f in findings))

        # Repo filter excludes other repos
        self.assertEqual(drift.check_drift(self.root, repo_id="repo-other"), [])

    def test_flags_broken_circular_and_stale_supersession_chains(self) -> None:
        (self.root / "context/documents/broken.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-broken",
                    "type": "document",
                    "title": "Broken",
                    "status": "superseded",
                    "superseded_by": "document-does-not-exist",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Missing replacement.\n",
            ),
            encoding="utf-8",
        )
        (self.root / "context/documents/cycle-a.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-cycle-a",
                    "type": "document",
                    "title": "Cycle A",
                    "status": "superseded",
                    "superseded_by": "document-cycle-b",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Cycle A.\n",
            ),
            encoding="utf-8",
        )
        (self.root / "context/documents/cycle-b.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-cycle-b",
                    "type": "document",
                    "title": "Cycle B",
                    "status": "superseded",
                    "superseded_by": "document-cycle-a",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Cycle B.\n",
            ),
            encoding="utf-8",
        )
        (self.root / "context/documents/active-stale-ref.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-active-stale-ref",
                    "type": "document",
                    "title": "Active Ref",
                    "status": "active",
                    "related": ["document-cycle-a"],
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Points at superseded doc.\n",
            ),
            encoding="utf-8",
        )
        findings = drift.check_drift(self.root)
        msgs = [f["message"] for f in findings]
        self.assertTrue(all(f["kind"] == "supersession" for f in findings))
        self.assertTrue(any("document-does-not-exist" in m for m in msgs))
        self.assertTrue(any("circular superseded_by chain" in m for m in msgs))
        self.assertTrue(any("superseded document 'document-cycle-a'" in m for m in msgs))

    def test_maintenance_bundle_and_doctor_cli_ui_parity(self) -> None:
        (self.root / "context/documents/drift-doc.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-drift-doc",
                    "type": "document",
                    "title": "Drift Doc",
                    "repo": "repo-demo",
                    "status": "draft",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Broken cite: `ctx/nope.py`.\n",
            ),
            encoding="utf-8",
        )
        db.init_db(self.root)
        maint = factory.assemble_maintenance(self.root)
        self.assertEqual(len(maint["drift"]), 1)
        bundle_text = (self.root / maint["run_dir"] / "bundle.md").read_text(encoding="utf-8")
        self.assertIn("## Context drift", bundle_text)
        self.assertIn("[dead-path]", bundle_text)
        self.assertIn("ctx/nope.py", bundle_text)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "doctor", "--drift", "--repo", "repo-demo", "--json"])
        self.assertEqual(rc, 0)
        cli_rep = json.loads(buf.getvalue())
        self.assertEqual(len(cli_rep["drift"]), 1)

        status, raw, _ct = ui.dispatch(
            self.root, "GET", "/api/doctor", {"drift": "1", "repo": "repo-demo"}, None, token_ok=True
        )
        self.assertEqual(status, 200)
        api_rep = json.loads(raw)
        self.assertEqual(api_rep["drift"], cli_rep["drift"])


class RejectionMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        _init_store(self.root)

    def _add_repo_and_issue(self, *, kind: str, title_slug: str = "demo") -> tuple[str, str]:
        commands.cmd_repo_add(
            self.root,
            title_slug,
            kind=kind,
            url=f"https://github.com/acme/{title_slug}",
            notes="Stdlib only.",
        )
        repo_id = f"repo-acme-{title_slug}"
        commands.cmd_contribution_add(
            self.root,
            "Add global cache",
            repo_id,
            kind="issue",
            number=11,
            role="author",
            state="open",
        )
        cid = f"contribution-acme-{title_slug}-issue-11"
        found = ui.objects.find(self.root, "contribution", cid)
        assert found is not None
        cpath, cmeta, _ = found
        cmeta["tags"] = ["feature-spec"]
        spec_body = (
            "Add a global cache across all repos to store parsed metadata with deterministic keys, "
            "explicit size caps, clear eviction boundaries, and predictable invalidation across concurrent "
            "workers and isolated background processes.\n\n"
            "## Acceptance criteria\n"
            "- [ ] `ctx/cache.py` exposes `get_cached(key)`\n\n"
            "## Plan\n"
            "Edit `ctx/cache.py` to add `get_cached`.\n"
        )
        cpath.write_text(frontmatter.dumps(cmeta, spec_body), encoding="utf-8")
        db.init_db(self.root)
        return repo_id, cid

    def test_spec_reject_clears_approval_writes_private_doc_and_surfaces_safely(self) -> None:
        own_repo, own_cid = self._add_repo_and_issue(kind="own", title_slug="ownproj")
        spec.approve(self.root, own_cid)
        found = ui.objects.find(self.root, "contribution", own_cid)
        assert found is not None
        self.assertTrue(found[1].get("spec_sha"))

        res = spec.reject(self.root, own_cid, "Global mutable cache caused stale reads across worktrees.")
        self.assertTrue(res["ok"])
        self.assertEqual(res["contribution"], own_cid)
        doc_path = self.root / res["path"]
        self.assertTrue(doc_path.is_file())
        dmeta, dbody = frontmatter.parse(doc_path.read_text(encoding="utf-8"))
        self.assertEqual(dmeta["status"], "rejected")
        self.assertEqual(dmeta["visibility"], "private")
        self.assertIn("rejection-memory", dmeta["tags"])
        self.assertEqual(dmeta["repo"], own_repo)
        self.assertEqual(dmeta["related"], [own_cid])
        self.assertIn("stale reads across worktrees", dbody)

        # Approval hash cleared
        reloaded = ui.objects.find(self.root, "contribution", own_cid)
        assert reloaded is not None
        self.assertNotIn("spec_sha", reloaded[1])
        self.assertNotIn("spec_approved", reloaded[1])

        # Event logged
        ev_list = events.read_events(self.root)
        self.assertTrue(any(e["kind"] == "spec_rejected" and e["target"] == own_cid for e in ev_list))

        # Own repo bundle surfaces Known Dead Ends
        bun_own = bundle.assemble_bundle(self.root, own_cid, budget=12000)
        self.assertEqual(bun_own["dead_ends"], 1)
        self.assertIn("## Known Dead Ends (Do Not Re-Propose)", bun_own["markdown"])
        self.assertIn("stale reads across worktrees", bun_own["markdown"])

        # Own repo spec draft prompt injects Known Dead Ends
        commands.cmd_contribution_add(
            self.root,
            "Raw cache issue",
            own_repo,
            kind="issue",
            number=12,
            role="author",
            state="open",
        )
        raw_cid = f"contribution-acme-ownproj-issue-12"
        raw_found = ui.objects.find(self.root, "contribution", raw_cid)
        assert raw_found is not None
        raw_found[0].write_text(
            frontmatter.dumps(raw_found[1], "Implement caching for queries.\n"),
            encoding="utf-8",
        )
        seen_prompts: list[str] = []

        def fake_responder(prompt: str) -> str:
            seen_prompts.append(prompt)
            return (
                "Implement per-request caching in `ctx/search.py`.\n\n"
                "## Acceptance criteria\n"
                "- [ ] `search.search` caches per-call results\n\n"
                "## Plan\n"
                "Edit `ctx/search.py`.\n"
            )

        spec.draft_spec(self.root, raw_cid, responder=fake_responder)
        self.assertTrue(seen_prompts)
        self.assertIn("## Known Dead Ends (Do Not Re-Propose)", seen_prompts[0])
        self.assertIn("stale reads across worktrees", seen_prompts[0])

    def test_private_rejection_memory_never_leaks_into_oss_bundle_or_draft(self) -> None:
        oss_repo, oss_cid = self._add_repo_and_issue(kind="oss", title_slug="ossproj")
        drift.record_rejection_memory(
            self.root,
            title="Secret private rejection",
            reason="INTERNAL ONLY: confidential reason must not leak to OSS",
            repo=oss_repo,
            source_ref=oss_cid,
        )
        bun_oss = bundle.assemble_bundle(self.root, oss_cid, budget=12000, include_private=False)
        self.assertEqual(bun_oss["dead_ends"], 0)
        self.assertNotIn("INTERNAL ONLY", bun_oss["markdown"])
        self.assertNotIn("Known Dead Ends", bun_oss["markdown"])

        # With include_private=True it IS included
        bun_priv = bundle.assemble_bundle(self.root, oss_cid, budget=12000, include_private=True)
        self.assertEqual(bun_priv["dead_ends"], 1)
        self.assertIn("INTERNAL ONLY", bun_priv["markdown"])

        # OSS spec draft must not leak private rejection memory
        commands.cmd_contribution_add(
            self.root,
            "OSS issue",
            oss_repo,
            kind="issue",
            number=15,
            role="author",
            state="open",
        )
        oss_raw = "contribution-acme-ossproj-issue-15"
        raw_found = ui.objects.find(self.root, "contribution", oss_raw)
        assert raw_found is not None
        raw_found[0].write_text(
            frontmatter.dumps(raw_found[1], "Fix parsing edge case.\n"),
            encoding="utf-8",
        )
        prompts: list[str] = []

        def fake_oss_responder(prompt: str) -> str:
            prompts.append(prompt)
            return (
                "Fix parsing edge case in `ctx/frontmatter.py`.\n\n"
                "## Acceptance criteria\n"
                "- [ ] Edge case passes\n\n"
                "## Plan\n"
                "Edit `ctx/frontmatter.py`.\n"
            )

        spec.draft_spec(self.root, oss_raw, responder=fake_oss_responder)
        self.assertTrue(prompts)
        self.assertNotIn("INTERNAL ONLY", prompts[0])

    def test_cli_and_ui_parity_for_spec_reject_and_run_verdict_remember(self) -> None:
        _repo_id, cid = self._add_repo_and_issue(kind="own", title_slug="parity")

        # CLI spec reject --json
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(
                [
                    "--root",
                    str(self.root),
                    "spec",
                    "reject",
                    "--contribution",
                    cid,
                    "--reason",
                    "CLI rejected reason",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        cli_res = json.loads(buf.getvalue())
        self.assertTrue(cli_res["ok"])
        self.assertTrue((self.root / cli_res["path"]).is_file())

        # API /api/spec/reject
        status, body, _ct = ui.dispatch(
            self.root,
            "POST",
            "/api/spec/reject",
            {},
            {"contribution": cid, "reason": "API rejected reason"},
            token_ok=True,
        )
        self.assertEqual(status, 200)
        api_res = json.loads(body)
        self.assertTrue(api_res["ok"])
        self.assertNotEqual(api_res["document_id"], cli_res["document_id"])
        self.assertTrue((self.root / api_res["path"]).is_file())

        # Create two runs and test run verdict --remember via CLI and /api/run/verdict
        conn = db.connect(self.root)
        try:
            conn.execute(
                "INSERT INTO runs (factory, task_ref, prompt_version, mode, verdict, created) "
                "VALUES ('feature-builder', ?, 'v2', 'shadow', 'pending', '2026-12-01T00:00:00Z')",
                (cid,),
            )
            run1 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO runs (factory, task_ref, prompt_version, mode, verdict, created) "
                "VALUES ('feature-builder', ?, 'v2', 'shadow', 'pending', '2026-12-01T00:01:00Z')",
                (cid,),
            )
            run2 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
        finally:
            conn.close()

        rc_ver = cli.main(
            [
                "--root",
                str(self.root),
                "run",
                "verdict",
                "--run",
                str(run1),
                "--verdict",
                "rejected",
                "--note",
                "CLI run dead end note",
                "--remember",
            ]
        )
        self.assertEqual(rc_ver, 0)

        st2, raw2, _ct2 = ui.dispatch(
            self.root,
            "POST",
            "/api/run/verdict",
            {},
            {"id": run2, "verdict": "rejected", "output": "API run dead end note", "remember": True},
            token_ok=True,
        )
        self.assertEqual(st2, 200)
        ver_res = json.loads(raw2)
        self.assertTrue(ver_res["ok"])
        self.assertTrue(ver_res.get("document_id"))
        self.assertTrue((self.root / ver_res["path"]).is_file())

        # Empty note with remember=True should NOT create a rejection memory
        conn = db.connect(self.root)
        try:
            conn.execute(
                "INSERT INTO runs (factory, task_ref, prompt_version, mode, verdict, created) "
                "VALUES ('feature-builder', ?, 'v2', 'shadow', 'pending', '2026-12-01T00:02:00Z')",
                (cid,),
            )
            run3 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
        finally:
            conn.close()
        st3, raw3, _ = ui.dispatch(
            self.root,
            "POST",
            "/api/run/verdict",
            {},
            {"id": run3, "verdict": "rejected", "output": "", "remember": True},
            token_ok=True,
        )
        self.assertEqual(st3, 200)
        self.assertNotIn("document_id", json.loads(raw3))
