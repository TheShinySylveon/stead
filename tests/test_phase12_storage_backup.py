"""Phase 12 regression tests: live FTS5 + relations incremental sync, SQLite schema
migrations, LIKE escaping, spend caching, expanded GC, and online backup/restore."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from ctx import backup, cli, db, gc, objects, search, spend, ui
from tests.test_ctx import make_root


class Phase12StorageAndBackupTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)

    def test_live_incremental_fts5_and_relations_on_create_edit_delete(self) -> None:
        # Create project & linked document via ui.py without calling stead init again.
        proj = ui.create_object(self.root, {"type": "project", "title": "Apollo", "status": "active"})
        doc = ui.create_object(
            self.root,
            {
                "type": "document",
                "title": "Orbital Spec",
                "project": proj["id"],
                "body": "UniqueTokenAlpha trajectory guidance.",
            },
        )
        hits = search.fts_search(self.root, "UniqueTokenAlpha")
        self.assertEqual([h["id"] for h in hits], [doc["id"]])

        # Relations table immediately reflects doc -> project.
        rels = db.query_relations(self.root, proj["id"])
        self.assertTrue(any(r["id"] == doc["id"] and r["rel_type"] == "project" for r in rels["incoming"]))

        # Body edit updates FTS5 immediately.
        ui.save_body(self.root, "document", doc["id"], "ReplacedTokenBeta lunar descent.")
        self.assertEqual(search.fts_search(self.root, "UniqueTokenAlpha"), [])
        hits2 = search.fts_search(self.root, "ReplacedTokenBeta")
        self.assertEqual([h["id"] for h in hits2], [doc["id"]])

        # Delete removes row from objects, objects_fts, and relations immediately (no ghost rows).
        ui.delete_object(self.root, "document", doc["id"])
        self.assertEqual(search.fts_search(self.root, "ReplacedTokenBeta"), [])
        rels_after = db.query_relations(self.root, proj["id"])
        self.assertEqual(rels_after["incoming"], [])

    def test_schema_version_and_underscore_repo_like_escape(self) -> None:
        conn = db.connect(self.root)
        try:
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(ver, db.SCHEMA_VERSION)
        finally:
            conn.close()

        cli.cmd_repo_add(self.root, "my_org app", url="https://github.com/my_org/app")
        cli.cmd_repo_add(self.root, "myXorg app", url="https://github.com/myXorg/app")
        p1 = self.root / "context/documents/doc1.md"
        objects.write_object(
            self.root,
            "document",
            p1,
            {
                "id": "document-d1",
                "type": "document",
                "title": "SharedKeyword doc",
                "repo": "repo-myxorg-app",
                "created": "2026-12-01",
                "updated": "2026-12-01",
            },
            "SharedKeyword body only for myxorg.",
        )
        # Underscore in repo filter must NOT match 'x'.
        hits = search.fts_search(self.root, "SharedKeyword", repo="repo-my_org-app")
        self.assertEqual(hits, [])

    def test_spend_cache_invalidates_on_append(self) -> None:
        s0 = spend.summarize_spend(self.root)
        self.assertEqual(s0["entries"], 0)
        spend.record_spend(self.root, provider="openai", model="m1", prompt_tokens=100, cost_usd=0.05)
        s1 = spend.summarize_spend(self.root)
        self.assertEqual(s1["entries"], 1)
        self.assertAlmostEqual(s1["total_usd"], 0.05)
        # Cached hit matches; second append invalidates cache.
        self.assertEqual(spend.summarize_spend(self.root)["entries"], 1)
        spend.record_spend(self.root, provider="openai", model="m1", prompt_tokens=200, cost_usd=0.10)
        s2 = spend.summarize_spend(self.root)
        self.assertEqual(s2["entries"], 2)
        self.assertAlmostEqual(s2["total_usd"], 0.15)

    def test_gc_preserves_build_started_marker_and_prunes_old_eval_runs(self) -> None:
        runs_dir = self.root / "factories/feature-builder/runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        marker = runs_dir / ".build-started-deadbeef.json"
        marker.write_text('{"pid": 1}', encoding="utf-8")
        old_ts = time.time() - 90 * 86400
        os.utime(marker, (old_ts, old_ts))

        eval_runs = self.root / "factories/feature-builder/evals/pipeline-runs"
        eval_runs.mkdir(parents=True, exist_ok=True)
        old_eval = eval_runs / "20250101T000000Z.json"
        old_eval.write_text("{}", encoding="utf-8")
        os.utime(old_eval, (old_ts, old_ts))

        res = gc.collect_runs(self.root, older_than_days=30, keep_last=0, dry_run=False)
        self.assertTrue(marker.exists(), ".build-started-* marker must never be pruned by GC")
        self.assertFalse(old_eval.exists(), "old eval pipeline run should be pruned")
        self.assertEqual(res["pruned_count"], 1)

    def test_gc_sweeps_orphaned_private_sidecars_and_preserves_active_contributions(self) -> None:
        import io
        from contextlib import redirect_stdout
        from ctx import local_review, proof, steer

        with redirect_stdout(io.StringIO()):
            cli.main(["--root", str(self.root), "repo", "add", "--title", "GcRepo", "--kind", "own"])
            cli.main([
                "--root", str(self.root), "contribution", "add",
                "--title", "Live Spec", "--repo", "repo-gcrepo", "--kind", "issue", "--number", "1",
            ])
            cli.main([
                "--root", str(self.root), "contribution", "add",
                "--title", "Deleted Spec", "--repo", "repo-gcrepo", "--kind", "issue", "--number", "2",
            ])

        live_id = "contribution-gcrepo-issue-1"
        dead_id = "contribution-gcrepo-issue-2"

        for cid in (live_id, dead_id):
            local_review.add_note(self.root, cid, path="ctx/cli.py", line=10, body="check")
            proof.record_proof(
                self.root, cid, command="pytest -q", exit_code=0, ok=True, duration_ms=12, output="ok"
            )
            steer.queue_steer(self.root, cid, "keep minimal")

        # Delete contribution #2 so its 3 private sidecars become orphaned.
        with redirect_stdout(io.StringIO()):
            cli.main(["--root", str(self.root), "delete", "contribution", dead_id, "--force"])

        # 1. --no-orphans skips orphan sweep on CLI
        buf_skip = io.StringIO()
        with redirect_stdout(buf_skip):
            rc = cli.main([
                "--root", str(self.root), "gc", "--older-than", "0", "--keep-last", "0",
                "--no-orphans", "--json",
            ])
        self.assertEqual(rc, 0)
        skipped = json.loads(buf_skip.getvalue())
        self.assertFalse(skipped["prune_orphans"])
        self.assertEqual(skipped["orphans_pruned"], 0)

        # 2. Factory-scoped GC never sweeps global private/ sidecars
        scoped = gc.collect_runs(
            self.root, older_than_days=0, keep_last=0, factory="feature-builder", dry_run=False
        )
        self.assertEqual(scoped["orphans_pruned"], 0)

        # 3. HTTP POST /api/gc preview reports 3 orphans and keeps 3 live sidecars untouched
        st_prev, raw_prev, _ct = ui.dispatch(
            self.root,
            "POST",
            "/api/gc",
            {},
            {"older_than_days": 30, "keep_last": 20, "prune_orphans": True, "dry_run": True},
            token_ok=True,
        )
        self.assertEqual(st_prev, 200)
        prev = json.loads(raw_prev)
        self.assertEqual(prev["orphans_pruned"], 3)
        self.assertEqual(prev["pruned_count"], 3)
        self.assertEqual(prev["kept_count"], 3)

        # 4. Apply via CLI deletes the 3 orphaned files while keeping live contribution #1's sidecars
        buf_apply = io.StringIO()
        with redirect_stdout(buf_apply):
            rc2 = cli.main(["--root", str(self.root), "gc", "--apply", "--json"])
        self.assertEqual(rc2, 0)
        applied = json.loads(buf_apply.getvalue())
        self.assertEqual(applied["orphans_pruned"], 3)
        self.assertEqual(len(local_review.list_notes(self.root, live_id)), 1)
        self.assertIsNotNone(proof.load_proof(self.root, live_id))
        self.assertEqual(len(steer.list_steers(self.root, live_id)), 1)
        for store in ("local_reviews", "proofs", "steer"):
            files = list((self.root / "private" / store).glob("*.json"))
            self.assertEqual(len(files), 1, f"expected only live sidecar in {store}, got {files}")

    def test_online_backup_and_verified_restore_roundtrip_and_tamper_rejection(self) -> None:
        ui.create_object(self.root, {"type": "project", "title": "BackupProj", "status": "active"})
        status, raw, _ct = ui.dispatch(
            self.root, "POST", "/api/backup", {}, {"include_private": True}, token_ok=True
        )
        self.assertEqual(status, 200)
        created = json.loads(raw)
        archive = Path(created["path"])
        self.assertTrue(archive.is_file())
        self.assertTrue(created["has_state_db"])

        # Restoring into non-empty workspace without force fails.
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(self.root, archive, force=False)

        # Restore into a brand-new directory succeeds and preserves objects + DB integrity.
        fresh = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(fresh, ignore_errors=True))
        restored = backup.restore_backup(fresh, archive, force=False)
        self.assertTrue(restored["ok"])
        self.assertTrue(restored["db_integrity"])
        self.assertIsNotNone(objects.find(fresh, "project", "project-backupproj"))

        # Tampering with a file inside the zip triggers checksum rejection.
        tampered = fresh / "tampered.zip"
        with zipfile.ZipFile(archive, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.endswith("backupproj.md"):
                    data = data + b"\nTAMPERED\n"
                zout.writestr(item, data)
        fresh2 = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(fresh2, ignore_errors=True))
        with self.assertRaises(backup.BackupError) as caught:
            backup.restore_backup(fresh2, tampered, force=False)
        self.assertIn("checksum mismatch", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
