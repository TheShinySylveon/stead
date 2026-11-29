"""Tests for confirmation-gated upstream issue filing (#63)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ctx import db, frontmatter, issue_file, objects


class TestIssueFile(unittest.TestCase):
    def _setup_store(self, tmp: str, *, kind: str = "own", allow: bool = True, url: str = ""):
        root = Path(tmp)
        for folder in ("context/repos", "context/contributions"):
            (root / folder).mkdir(parents=True)
        repo = {
            "id": "repo-me-app", "type": "repo", "title": "App",
            "created": "2026-11-29", "updated": "2026-11-29",
            "status": "active", "kind": kind,
            "url": "https://github.com/me/app",
            "allow_issue_file": "true" if allow else "false",
        }
        (root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
        contrib = {
            "id": "contrib-me-app-local-1", "type": "contribution",
            "title": "Add export flag", "created": "2026-11-29", "updated": "2026-11-29",
            "repo": "repo-me-app", "kind": "issue", "number": 0,
            "role": "author", "state": "open",
        }
        if url:
            contrib["url"] = url
        (root / "context/contributions/local-1.md").write_text(
            frontmatter.dumps(contrib, "Public issue description.\n"), encoding="utf-8")
        db.init_db(root)
        return root, "contrib-me-app-local-1"

    def test_refuses_when_not_opted_in_or_oss_or_already_filed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cid = self._setup_store(tmp, allow=False)
            with self.assertRaises(issue_file.IssueFileError):
                issue_file.file_issue(root, cid, runner=lambda *_: "")
        with tempfile.TemporaryDirectory() as tmp:
            root, cid = self._setup_store(tmp, kind="oss", allow=True)
            with self.assertRaises(issue_file.IssueFileError):
                issue_file.file_issue(root, cid, runner=lambda *_: "")
        with tempfile.TemporaryDirectory() as tmp:
            root, cid = self._setup_store(
                tmp, allow=True, url="https://github.com/me/app/issues/99")
            with self.assertRaises(issue_file.IssueFileError):
                issue_file.file_issue(root, cid, runner=lambda *_: "")

    def test_files_upstream_and_updates_frontmatter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cid = self._setup_store(tmp, allow=True)
            captured = []

            def fake_run(argv, _cwd):
                captured.append(argv)
                return "https://github.com/me/app/issues/142\n"

            res = issue_file.file_issue(root, cid, labels=["stead-build"], runner=fake_run)
            self.assertTrue(res["filed"])
            self.assertEqual(res["number"], 142)
            self.assertEqual(res["url"], "https://github.com/me/app/issues/142")
            self.assertEqual(captured[0][:5], ["gh", "issue", "create", "--repo", "me/app"])
            self.assertIn("--label", captured[0])

            _path, meta, _body = objects.find(root, "contribution", cid)
            self.assertEqual(meta["url"], "https://github.com/me/app/issues/142")
            self.assertEqual(int(meta["number"]), 142)

            # A subsequent GitHub sync must update the existing filed issue by URL
            # rather than creating a duplicate file.
            from ctx import sync
            synced_path, is_new = sync.write_contribution(
                root,
                {
                    "repo_full": "me/app", "kind": "issue", "number": 142,
                    "title": "Add export flag", "url": "https://github.com/me/app/issues/142",
                    "state": "open", "role": "author", "ci": "none", "review": "none",
                },
                "me", "2026-11-29",
            )
            self.assertFalse(is_new)
            self.assertEqual(synced_path.name, "local-1.md")
            self.assertEqual(len(list((root / "context/contributions").glob("*.md"))), 1)


if __name__ == "__main__":
    unittest.main()
