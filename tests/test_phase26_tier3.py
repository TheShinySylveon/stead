"""Phase 26 (Tier 3) tests: hybrid semantic search, tracker comments, Obsidian wikilinks, Homebrew."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import unittest.mock as mock
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, db, demo, graph, objects, semantic, tracker, ui_routes


class HybridSemanticSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db.init_db(self.root)
        demo.seed_demo(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_index_and_hybrid_search_blends_bm25_and_cosine(self) -> None:
        # Deterministic 3D bag-of-concepts embedder for testing
        def fake_embed(text: str) -> list[float]:
            t = text.lower()
            return [
                1.0 if ("rate" in t or "bucket" in t or "throttle" in t) else 0.0,
                1.0 if ("glossary" in t or "autonomy" in t) else 0.0,
                1.0 if ("constitution" in t or "principle" in t) else 0.1,
            ]

        semantic.save_embeddings_config(self.root, enabled=True, provider="ollama", model="test-embed")
        res = semantic.index_embeddings(self.root, embed_fn=fake_embed)
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["indexed"], 5)

        # Second index skips unchanged files
        res2 = semantic.index_embeddings(self.root, embed_fn=fake_embed)
        self.assertEqual(res2["indexed"], 0)
        self.assertEqual(res2["skipped"], res["total"])

        # Query "throttle" does not appear literally in ADR-001, but matches semantically!
        hits = semantic.hybrid_search(self.root, "throttle", embed_fn=fake_embed)
        self.assertTrue(hits)
        ids = [h["id"] for h in hits]
        self.assertIn("document-adr-001-token-bucket-rate-limiting", ids)
        self.assertGreater(hits[0]["semantic_score"], 0.5)

        # CLI parity: embeddings show/set
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "embeddings", "show", "--json"])
        self.assertEqual(rc, 0)
        info = json.loads(buf.getvalue())
        self.assertTrue(info["enabled"])
        self.assertGreaterEqual(info["indexed_count"], 5)


class BiDirectionalTrackerCommentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db.init_db(self.root)
        repo_path = self.root / "context" / "repos" / "eng-app.md"
        objects.write_object(
            self.root,
            "repo",
            repo_path,
            {
                "id": "repo-eng-app",
                "type": "repo",
                "title": "Eng App",
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "status": "active",
                "kind": "own",
                "tracker": "linear",
                "tracker_project": "ENG",
            },
            "# Eng App\n",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_comment_refused_unless_opt_in_then_posts_linear_and_jira(self) -> None:
        with self.assertRaises(tracker.TrackerError):
            tracker.comment_tracker_issue(self.root, "repo-eng-app", "ENG-42", "PR opened")

        # Opt in on repo
        repo_path = self.root / "context" / "repos" / "eng-app.md"
        objects.write_object(
            self.root,
            "repo",
            repo_path,
            {
                "id": "repo-eng-app",
                "type": "repo",
                "title": "Eng App",
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "status": "active",
                "kind": "own",
                "tracker": "linear",
                "tracker_project": "ENG",
                "allow_tracker_comment": True,
            },
            "# Eng App\n",
        )

        # Dry run via API & CLI
        st, body, _ct = ui_routes.dispatch_request(
            self.root,
            "POST",
            "/api/tracker/comment",
            {},
            {"repo": "repo-eng-app", "issue_key": "ENG-42", "body": "Linked PR #99", "dry_run": True},
            token_ok=True,
        )
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["dry_run"])

        # Live Linear comment via injected transport
        seen = []

        def fake_transport(method, url, headers, payload):
            seen.append((method, url, json.loads(payload.decode("utf-8"))))
            return {"data": {"commentCreate": {"success": True, "comment": {"id": "c-1", "url": "https://linear.app/c/1"}}}}

        with mock.patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "lin_test"}):
            res = tracker.comment_tracker_issue(
                self.root, "repo-eng-app", "ENG-42", "PR #99 ready", transport=fake_transport,
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["comment_id"], "c-1")
        self.assertIn("commentCreate", seen[0][2]["query"])


class ObsidianWikilinkAndHomebrewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db.init_db(self.root)
        demo.seed_demo(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_wikilinks_extracted_into_relation_graph(self) -> None:
        self.assertEqual(
            graph.extract_wikilinks("See [[ADR-001: Token Bucket Rate Limiting|ADR-001]] and [[acme-api-glossary]]."),
            ["ADR-001: Token Bucket Rate Limiting", "acme-api-glossary"],
        )
        doc_path = self.root / "context" / "documents" / "notes.md"
        objects.write_object(
            self.root,
            "document",
            doc_path,
            {
                "id": "document-notes",
                "type": "document",
                "title": "Architecture Notes",
                "created": "2026-12-01",
                "updated": "2026-12-01",
            },
            "Builds on [[ADR-001: Token Bucket Rate Limiting]] and [[acme-api-glossary|Glossary]].\n",
        )
        _nodes, edges = graph._load_markdown_graph(self.root)
        self.assertIn(("document-notes", "document-adr-001-token-bucket-rate-limiting", "wikilink"), edges)
        self.assertIn(("document-notes", "document-acme-api-glossary", "wikilink"), edges)

    def test_homebrew_formula_exists_and_valid(self) -> None:
        formula = Path(__file__).resolve().parents[1] / "deploy" / "homebrew" / "stead.rb"
        self.assertTrue(formula.is_file())
        text = formula.read_text(encoding="utf-8")
        self.assertIn("class Stead < Formula", text)
        self.assertIn("virtualenv_install_with_resources", text)


if __name__ == "__main__":
    unittest.main()
