"""Tests for Phase 7B: FTS5 incremental indexing & search, bundle staleness & build wiring,
lifecycle events in timeline, and .stead/ repo.md + glossary.md + history/events.jsonl export."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ctx import bundle, db, events, factory, frontmatter, search, stead_publish


class TestPhase7BFts5BundleEvents(unittest.TestCase):
    def _setup_store(self, root: Path) -> None:
        for sub in ("context/repos", "context/contributions", "context/documents",
                    "context/tasks", "context/projects", "context/meetings"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        (root / "context/repos/demo.md").write_text(
            frontmatter.dumps({
                "id": "repo-demo", "type": "repo", "title": "Demo Repo",
                "kind": "own", "status": "active", "url": "https://github.com/org/demo",
                "created": "2026-01-01", "updated": "2026-11-01",
                "notes": "Always run pytest.",
            }, "Repo body notes.\n"),
            encoding="utf-8",
        )
        (root / "context/contributions/issue-1.md").write_text(
            frontmatter.dumps({
                "id": "contrib-1", "type": "contribution", "title": "Add caching layer",
                "repo": "repo-demo", "kind": "issue", "number": 1, "state": "open",
                "visibility": "public", "created": "2026-11-01", "updated": "2026-11-20",
            }, "Implement an LRU caching layer for search queries.\n\n## Acceptance criteria\n- [ ] Cache hit works\n"),
            encoding="utf-8",
        )
        (root / "context/documents/glossary.md").write_text(
            frontmatter.dumps({
                "id": "doc-glossary", "type": "document", "title": "Demo Glossary",
                "repo": "repo-demo", "visibility": "public", "tags": ["glossary"],
                "created": "2025-01-01", "updated": "2025-01-01",
            }, "LRU: Least Recently Used cache.\n"),
            encoding="utf-8",
        )
        (root / "context/documents/cache-adr.md").write_text(
            frontmatter.dumps({
                "id": "doc-cache-adr", "type": "document", "title": "Caching ADR",
                "repo": "repo-demo", "visibility": "public",
                "created": "2025-02-01", "updated": "2025-02-01",
            }, "Use stdlib functools.lru_cache for caching layer queries.\n"),
            encoding="utf-8",
        )
        db.init_db(root)

    def test_incremental_index_repo_and_search_uses_fts5(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._setup_store(root)
            # Add a brand new contribution via index_contribution without full init_db
            new_path = root / "context/contributions/issue-2.md"
            meta = {
                "id": "contrib-2", "type": "contribution", "title": "Quantum Telemetry",
                "repo": "repo-demo", "kind": "issue", "number": 2, "state": "open",
                "visibility": "public", "created": "2026-11-30", "updated": "2026-11-30",
            }
            body = "Collect quantum telemetry metrics.\n"
            new_path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
            conn = db.connect(root)
            try:
                # Passing body=None should load body from disk instead of erasing it.
                db.index_contribution(conn, root, new_path, meta, "2026-11-30")
                conn.commit()
                # Verify no duplicate FTS5 rows exist after init_db() + index_contribution.
                dup_rows = conn.execute(
                    "SELECT path, COUNT(*) AS c FROM objects_fts GROUP BY path HAVING c > 1"
                ).fetchall()
                self.assertEqual(dup_rows, [])
            finally:
                conn.close()

            # Non-contiguous multi-token query ("quantum metrics") only matches via FTS5, not substring scan.
            hits = search.search(root, "quantum metrics", repo="repo-demo")
            self.assertTrue(any(h["id"] == "contrib-2" for h in hits))

    def test_bundle_staleness_and_feature_build_context_enrichment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._setup_store(root)
            res = bundle.assemble_bundle(root, "contrib-1", budget=12000)
            adr_items = [it for it in res["items"] if it["id"] == "doc-cache-adr"]
            self.assertEqual(len(adr_items), 1)
            self.assertTrue(adr_items[0]["stale"])
            # Mandatory glossary should also carry staleness metadata.
            gloss_items = [it for it in res["items"] if it["id"] == "doc-glossary"]
            self.assertEqual(len(gloss_items), 1)
            self.assertTrue(gloss_items[0]["stale"])

            spec_meta = {"id": "contrib-1", "repo": "repo-demo", "title": "Add caching layer"}
            repo_meta = {"id": "repo-demo", "title": "Demo Repo"}
            ctx_text = factory.feature_build_context(
                root, spec_meta, "Add caching layer", repo_meta, "Repo notes"
            )
            self.assertIn("### Retrieved context (FTS5 & glossary)", ctx_text)
            self.assertIn("doc-cache-adr", ctx_text)
            self.assertIn("functools.lru_cache", ctx_text)

    def test_timeline_merges_events_and_stead_publish_exports_repo_glossary_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._setup_store(root)
            events.record_event(root, "build_finished", target="contrib-1",
                                repo="repo-demo", summary="build committed on stead/1-cache",
                                visibility="public")
            events.record_event(root, "private_note", target="doc-secret",
                                repo="repo-demo", summary="internal secret",
                                visibility="private")

            tl = stead_publish.timeline(root, repo="repo-demo", kind="event")
            self.assertTrue(any(item["status"] == "build_finished" for item in tl))

            out_dir = root / "export-stead"
            pub = stead_publish.publish_stead_dir(root, "repo-demo", target_dir=out_dir)
            self.assertTrue((out_dir / "repo.md").is_file())
            self.assertTrue((out_dir / "glossary.md").is_file())
            self.assertTrue((out_dir / "history" / "events.jsonl").is_file())
            self.assertEqual(pub["events"], 1)
            exported_lines = [
                json.loads(line)
                for line in (out_dir / "history" / "events.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(exported_lines), 1)
            self.assertEqual(exported_lines[0]["kind"], "build_finished")

            # Making the glossary private must prune the previously exported glossary.md.
            (root / "context/documents/glossary.md").write_text(
                frontmatter.dumps({
                    "id": "doc-glossary", "type": "document", "title": "Demo Glossary",
                    "repo": "repo-demo", "visibility": "private", "tags": ["glossary"],
                    "created": "2025-01-01", "updated": "2026-11-30",
                }, "Private glossary.\n"),
                encoding="utf-8",
            )
            stead_publish.publish_stead_dir(root, "repo-demo", target_dir=out_dir)
            self.assertFalse((out_dir / "glossary.md").exists())


if __name__ == "__main__":
    unittest.main()
