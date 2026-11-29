"""Tests for .stead/ publish and global chronological timeline (#65)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ctx import db, frontmatter, stead_publish


class TestSteadPublishAndTimeline(unittest.TestCase):
    def test_publish_exports_only_public_specs_and_opted_in_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            for folder in ("context/repos", "context/contributions", "context/documents"):
                (root / folder).mkdir(parents=True)
            code.mkdir()

            repo = {
                "id": "repo-me-app", "type": "repo", "title": "App",
                "created": "2026-11-29", "updated": "2026-11-29",
                "status": "active", "kind": "own", "code_path": str(code),
            }
            (root / "context/repos/app.md").write_text(
                frontmatter.dumps(repo, "# App\n"), encoding="utf-8")

            spec = {
                "id": "contrib-me-app-issue-1", "type": "contribution",
                "title": "Public spec", "created": "2026-11-28", "updated": "2026-11-29",
                "repo": "repo-me-app", "kind": "issue", "number": 1,
                "visibility": "public", "state": "open",
            }
            (root / "context/contributions/issue-1.md").write_text(
                frontmatter.dumps(spec, "Public feature spec body.\n"), encoding="utf-8")

            # Opted-in public document -> MUST be exported.
            pub_doc = {
                "id": "document-arch", "type": "document", "title": "Architecture",
                "created": "2026-11-27", "updated": "2026-11-29",
                "repo": "repo-me-app", "visibility": "public", "status": "active",
            }
            (root / "context/documents/arch.md").write_text(
                frontmatter.dumps(pub_doc, "Public architecture notes.\n"), encoding="utf-8")

            # Private document -> MUST NOT be exported.
            priv_doc = {
                "id": "document-secret-strategy", "type": "document",
                "title": "Private Strategy", "created": "2026-11-27", "updated": "2026-11-29",
                "repo": "repo-me-app", "status": "active",
            }
            (root / "context/documents/secret.md").write_text(
                frontmatter.dumps(priv_doc, "TOP SECRET PRIVATE NOTES.\n"), encoding="utf-8")

            db.init_db(root)

            res = stead_publish.publish_stead_dir(root, "repo-me-app")
            self.assertTrue(res["published"])
            self.assertEqual(res["specs"], 1)
            self.assertEqual(res["docs"], 1)
            stead_dir = code / ".stead"
            self.assertTrue((stead_dir / "README.md").is_file())
            all_exported = "\n".join(
                p.read_text(encoding="utf-8") for p in stead_dir.rglob("*.md"))
            self.assertIn("Public feature spec body.", all_exported)
            self.assertIn("Public architecture notes.", all_exported)
            self.assertNotIn("TOP SECRET PRIVATE NOTES", all_exported)

            # Removing public opt-in and re-publishing prunes the old exported doc.
            pub_doc["visibility"] = "private"
            (root / "context/documents/arch.md").write_text(
                frontmatter.dumps(pub_doc, "Now private.\n"), encoding="utf-8")
            res2 = stead_publish.publish_stead_dir(root, "repo-me-app")
            self.assertEqual(res2["docs"], 0)
            all_exported2 = "\n".join(
                p.read_text(encoding="utf-8") for p in stead_dir.rglob("*.md"))
            self.assertNotIn("Public architecture notes.", all_exported2)

            # Collision-free slugs for long IDs (>60 chars).
            s1 = stead_publish._slug("contribution-very-long-organization-name-very-long-repository-issue-101")
            s2 = stead_publish._slug("contribution-very-long-organization-name-very-long-repository-issue-102")
            self.assertNotEqual(s1, s2)

    def test_global_timeline_orders_newest_first_and_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("context/projects", "context/tasks", "context/documents"):
                (root / folder).mkdir(parents=True)
            (root / "context/projects/p1.md").write_text(
                frontmatter.dumps({
                    "id": "project-alpha", "type": "project", "title": "Alpha",
                    "created": "2026-11-01", "updated": "2026-11-10", "status": "active",
                }, "# Alpha\n"), encoding="utf-8")
            (root / "context/tasks/t1.md").write_text(
                frontmatter.dumps({
                    "id": "task-1", "type": "task", "title": "Ship feature",
                    "created": "2026-11-05", "updated": "2026-11-25",
                    "project": "project-alpha", "status": "doing",
                }, "# Task\n"), encoding="utf-8")
            (root / "context/documents/d1.md").write_text(
                frontmatter.dumps({
                    "id": "doc-1", "type": "document", "title": "Design note",
                    "created": "2026-11-20", "updated": "2026-11-29", "status": "active",
                }, "# Doc\n"), encoding="utf-8")
            db.init_db(root)

            all_items = stead_publish.timeline(root)
            self.assertEqual([i["id"] for i in all_items], ["doc-1", "task-1", "project-alpha"])

            filtered = stead_publish.timeline(root, since="2026-11-20", kind="task")
            self.assertEqual([i["id"] for i in filtered], ["task-1"])


if __name__ == "__main__":
    unittest.main()
