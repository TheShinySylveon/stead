"""Tests for Phase 2B: SQLite FTS5 indexing, budgeted context bundles, and event log compaction."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import bundle, cli, commands, db, events, frontmatter, search, ui, ui_server


class Fts5AndBundleTests(unittest.TestCase):
    def test_fts5_indexes_all_objects_and_assembles_budgeted_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            commands.cmd_repo_add(root, "demo", kind="oss", url="https://github.com/acme/demo",
                                  notes="Use stdlib only.")
            commands.cmd_contribution_add(
                root, "Add rate limiter", "repo-acme-demo", kind="issue", number=7,
                role="author", state="open",
            )
            docs = root / "context" / "documents"
            docs.mkdir(parents=True, exist_ok=True)
            # One public decision doc and one private strategy doc
            (docs / "adr-rate-limit.md").write_text(
                frontmatter.dumps({
                    "id": "doc-adr-rate-limit", "type": "document", "title": "Rate limiter ADR",
                    "repo": "repo-acme-demo", "visibility": "public",
                    "created": "2026-11-01", "updated": "2026-11-20",
                }, "We use a sliding window rate limiter in ui_server.py."),
                encoding="utf-8",
            )
            (docs / "private-notes.md").write_text(
                frontmatter.dumps({
                    "id": "doc-private-notes", "type": "document", "title": "Secret rate limiter notes",
                    "repo": "repo-acme-demo", "visibility": "private",
                    "created": "2026-11-01", "updated": "2026-11-25",
                }, "Private internal strategy about rate limiter pricing."),
                encoding="utf-8",
            )
            counts = db.init_db(root)
            self.assertGreaterEqual(counts["objects"], 4)

            hits = search.fts_search(root, "rate limiter", repo="repo-acme-demo")
            hit_ids = [h["id"] for h in hits]
            self.assertIn("doc-adr-rate-limit", hit_ids)

            # OSS bundle includes public ADR and NEVER leaks private note by default
            bun = bundle.assemble_bundle(root, "contribution-acme-demo-issue-7", budget=12000)
            self.assertEqual(bun["used_chars"], len(bun["markdown"]))
            self.assertLessEqual(len(bun["markdown"]), 12000)
            item_ids = [i["id"] for i in bun["items"]]
            self.assertIn("contribution-acme-demo-issue-7", item_ids)
            self.assertIn("doc-adr-rate-limit", item_ids)
            self.assertNotIn("doc-private-notes", item_ids)

            # Repo-tagged build record (tags: ["repo:..."]) is indexed and found via fts_search
            brec = docs / "build-7.md"
            brec.write_text(
                frontmatter.dumps({
                    "id": "doc-build-7", "type": "document", "title": "Build record rate limiter",
                    "tags": ["build-record", "repo:repo-acme-demo"], "visibility": "public",
                    "created": "2026-11-26", "updated": "2026-11-26",
                }, "Previous rate limiter build passed checks."),
                encoding="utf-8",
            )
            db.upsert_object(root, "document", brec, frontmatter.loads(brec.read_text(encoding="utf-8"))[0],
                             frontmatter.loads(brec.read_text(encoding="utf-8"))[1])
            tag_hits = search.fts_search(root, "rate limiter", repo="repo-acme-demo")
            self.assertIn("doc-build-7", [h["id"] for h in tag_hits])

            # Mandatory overflow fails loudly
            with self.assertRaises(bundle.BundleOverflowError):
                bundle.assemble_bundle(root, "contribution-acme-demo-issue-7", budget=210)

            # CLI + API parity
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "context", "bundle",
                               "--contribution", "contribution-acme-demo-issue-7", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["contribution"], "contribution-acme-demo-issue-7")

            status, body, _ctype = ui.dispatch(
                root, "GET", "/api/context/bundle",
                {"contribution": "contribution-acme-demo-issue-7", "budget": "12000"},
                None, token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["ok"])


class EventLogCompactionTests(unittest.TestCase):
    def test_record_events_and_compact_quarter_cli_and_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db.init_db(root)
            events.record_event(root, "spec_approved", target="contribution-1", repo="repo-demo",
                                summary="Approved rate limiter spec", timestamp="2026-11-10T12:00:00+00:00")
            events.record_event(root, "pr_merged", target="contribution-1", repo="repo-demo",
                                summary="Merged PR #10", timestamp="2026-11-15T15:00:00+00:00")
            events.record_event(root, "private_note", target="doc-1", visibility="private",
                                summary="Internal note", timestamp="2026-11-16T15:00:00+00:00")
            events.record_event(root, "pr_merged", target="contribution-2",
                                summary="Earlier quarter", timestamp="2026-08-01T10:00:00+00:00")

            preview = events.compact_quarter(root, "2026-Q4", dry_run=True)
            self.assertEqual(preview["event_count"], 2)
            self.assertIn("Approved rate limiter spec", preview["markdown"])
            self.assertNotIn("Internal note", preview["markdown"])
            self.assertFalse((root / "history" / "2026-Q4.md").exists())

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(root), "context", "compact",
                               "--quarter", "2026-Q4", "--apply", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue((root / "history" / "2026-Q4.md").is_file())

            self.assertIn("/api/context/compact", ui_server.ADMIN_ONLY_PATHS)
            status, body, _ctype = ui.dispatch(
                root, "POST", "/api/context/compact", {},
                payload={"quarter": "2026-Q4", "dry_run": True},
                token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["event_count"], 2)

        html = ui.render_page()
        self.assertIn("data-preview-bundle", html)
        self.assertIn("data-compact-preview", html)
        self.assertIn("data-compact-apply", html)


if __name__ == "__main__":
    unittest.main()
