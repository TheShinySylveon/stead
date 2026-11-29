"""Tests for Issue #249: Unresolved PR comment badge and post-address summary."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import agent, cli, db, frontmatter, spec, sync, ui, ui_snapshot, writeback


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True,
    )
    return proc.stdout.strip()


class UxAddressSummaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "store"
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        db.init_db(self.root)

    def _write_obj(self, folder: str, stem: str, meta: dict, body: str) -> Path:
        path = self.root / "context" / folder / f"{stem}.md"
        path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
        return path

    def _setup_published_spec_with_pr(self, unresolved: int | str = 3,
                                      pr_key: str = "unresolved_comments") -> tuple[str, str, str]:
        self._write_obj("repos", "owner-app", {
            "id": "repo-owner-app", "type": "repo", "title": "owner/app",
            "created": "2026-11-29", "updated": "2026-11-29",
            "status": "active", "kind": "own",
            "url": "https://github.com/owner/app",
            "reach": "draft-pr",
        }, "# owner/app\n")
        spec_body = (
            "# Add badge\n\n"
            "Display the count of unresolved pull request review threads directly on the "
            "cockpit pipeline card so maintainers do not have to switch back and forth "
            "between GitHub and the local cockpit when addressing review comments.\n\n"
            "## Acceptance criteria\n"
            "- [ ] `ctx/ui_snapshot.py` propagates `unresolved_comments` onto the collapsed spec card\n"
            "- [ ] `ctx/agent_address.py` returns `addressed_comments` and persists `last_address`\n\n"
            "## Plan\n"
            "- Update `ctx/ui_snapshot.py` in `_published_flow()` to propagate unresolved comment count.\n"
            "- Do not touch `PLAN.md`.\n"
        )
        spec_id = "contribution-owner-app-issue-249"
        self._write_obj("contributions", "owner-app-issue-249", {
            "id": spec_id, "type": "contribution", "title": "Add badge",
            "created": "2026-11-29", "updated": "2026-11-29",
            "repo": "repo-owner-app", "kind": "issue", "number": "249",
            "url": "https://github.com/owner/app/issues/249",
            "role": "author", "state": "open", "ci": "none", "review": "none",
            "method": "builtin", "visibility": "public",
            "tags": ["feature-spec"],
        }, spec_body)
        spec.approve(self.root, spec_id)
        pr_url = "https://github.com/owner/app/pull/99"
        writeback.record_delivery(self.root, spec_id, {
            "branch": "stead/249-add-badge",
            "commit": "abcdef1234567890",
            "published": True,
            "pr_url": pr_url,
            "files": ["app.py"],
        })
        pr_meta = {
            "id": "contribution-owner-app-pr-99", "type": "contribution",
            "title": "Add badge", "created": "2026-11-29", "updated": "2026-11-29",
            "repo": "repo-owner-app", "kind": "pr", "number": "99",
            "url": pr_url, "role": "author", "state": "open",
            "ci": "pass", "review": "changes", "method": "builtin",
            "visibility": "public",
        }
        if unresolved is not None:
            pr_meta[pr_key] = unresolved
        self._write_obj("contributions", "owner-app-pr-99", pr_meta, "# PR #99\n")
        return spec_id, "contribution-owner-app-pr-99", pr_url

    def test_sync_unresolved_threads_read_only_and_graceful_fallback(self) -> None:
        gql_response = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "reviewThreads": {
                            "nodes": [
                                {"isResolved": False},
                                {"isResolved": True},
                                {"isResolved": False},
                            ]
                        }
                    }
                }
            }
        }
        with patch.object(sync, "_gh_json", return_value=gql_response) as mock_gh:
            count = sync._unresolved_pr_threads("https://github.com/owner/app/pull/42")
        self.assertEqual(count, 2)
        called_args = mock_gh.call_args[0][0]
        self.assertEqual(called_args[:2], ["api", "graphql"])
        self.assertIn("reviewThreads", " ".join(called_args))

        # Pagination across multiple pages of reviewThreads
        page1 = {
            "data": {"repository": {"pullRequest": {"reviewThreads": {
                "nodes": [{"isResolved": False}, {"isResolved": True}],
                "pageInfo": {"hasNextPage": True, "endCursor": "CUR1"},
            }}}}
        }
        page2 = {
            "data": {"repository": {"pullRequest": {"reviewThreads": {
                "nodes": [{"isResolved": False}, {"isResolved": False}],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }}}}
        }
        with patch.object(sync, "_gh_json", side_effect=[page1, page2]) as mock_paged:
            paged_count = sync._unresolved_pr_threads("https://github.com/owner/app/pull/42")
        self.assertEqual(paged_count, 3)
        self.assertEqual(mock_paged.call_count, 2)
        self.assertIn("after=CUR1", mock_paged.call_args_list[1][0][0])

        # Graceful fallback when gh fails / offline: returns None, never raises
        with patch.object(sync, "_gh_json", side_effect=SystemExit("offline")):
            self.assertIsNone(sync._unresolved_pr_threads("https://github.com/owner/app/pull/42"))

        # write_contribution stores unresolved_comments when present and preserves it when absent
        item = {
            "repo_full": "owner/app", "kind": "pr", "number": 42,
            "title": "Fix bug", "url": "https://github.com/owner/app/pull/42",
            "state": "open", "role": "author", "ci": "pass", "review": "changes",
            "unresolved_comments": 2,
        }
        path, _ = sync.write_contribution(self.root, item, "owner", "2026-11-29")
        meta, _ = frontmatter.parse(path.read_text(encoding="utf-8"))
        self.assertEqual(meta.get("unresolved_comments"), "2")

        item_no_count = dict(item)
        item_no_count.pop("unresolved_comments")
        sync.write_contribution(self.root, item_no_count, "owner", "2026-11-29")
        meta2, _ = frontmatter.parse(path.read_text(encoding="utf-8"))
        self.assertEqual(meta2.get("unresolved_comments"), "2")

    def test_pipeline_contribs_propagates_unresolved_comments_and_action_label(self) -> None:
        spec_id, _pr_id, _pr_url = self._setup_published_spec_with_pr(unresolved=3)
        cards = ui_snapshot._pipeline_contribs(self.root)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["act_id"], spec_id)
        self.assertEqual(card["stage"], "published")
        self.assertEqual(card["unresolved_comments"], 3)
        addr_action = next(a for a in card["actions"] if a["key"] == "address")
        self.assertEqual(addr_action["label"], "Address 3 comments")

        # Singular label for 1 comment (also tests unresolved_threads fallback key)
        self._setup_published_spec_with_pr(unresolved=1, pr_key="unresolved_threads")
        cards_one = ui_snapshot._pipeline_contribs(self.root)
        self.assertEqual(cards_one[0]["unresolved_comments"], 1)
        addr_one = next(a for a in cards_one[0]["actions"] if a["key"] == "address")
        self.assertEqual(addr_one["label"], "Address 1 comment")

        # Zero comments keeps default "Address review"
        self._setup_published_spec_with_pr(unresolved=0)
        cards_zero = ui_snapshot._pipeline_contribs(self.root)
        self.assertEqual(cards_zero[0]["unresolved_comments"], 0)
        addr_zero = next(a for a in cards_zero[0]["actions"] if a["key"] == "address")
        self.assertEqual(addr_zero["label"], "Address review")

    def test_address_review_returns_addressed_comments_and_persists_summary(self) -> None:
        code = Path(self._tmp.name) / "repo"
        code.mkdir()
        _git(code, "init", "-b", "main")
        _git(code, "config", "user.email", "dev@example.com")
        _git(code, "config", "user.name", "Dev")
        (code / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        _git(code, "add", "app.py")
        _git(code, "commit", "-m", "init")
        spec_id, pr_id, pr_url = self._setup_published_spec_with_pr(unresolved=2)
        branch = agent.branch_for({"id": spec_id, "number": "249", "title": "Add badge"})
        _git(code, "checkout", "-b", branch)
        _git(code, "checkout", "main")

        # Point repo code_path at our local git repo
        repo_path = self.root / "context" / "repos" / "owner-app.md"
        rmeta, rbody = frontmatter.parse(repo_path.read_text(encoding="utf-8"))
        rmeta["code_path"] = str(code)
        repo_path.write_text(frontmatter.dumps(rmeta, rbody), encoding="utf-8")

        replies = iter([
            json.dumps({"action": "read", "path": "app.py"}),
            json.dumps({"action": "edit", "path": "app.py",
                        "old": "return 'hi'", "new": "return 'hello'"}),
            json.dumps({"action": "finish", "summary": "Updated greeting"}),
        ])
        comments = [
            {"id": 101, "path": "app.py", "line": 2, "body": "Return 'hello' instead of 'hi'."},
            {"id": 102, "path": "app.py", "line": 1, "body": "Keep signature clean."},
            {"id": 103, "path": "untouched.py", "line": 9, "body": "Unrelated comment."},
        ]
        res = agent.address_review(
            self.root, spec_id,
            responder=lambda _p: next(replies),
            push=False,
            comments=comments,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["resolved"], 0)
        self.assertEqual(res["files"], ["app.py"])
        self.assertEqual(res["pr_url"], pr_url)
        # Only comments on modified files are reported in addressed_comments
        self.assertEqual(len(res["addressed_comments"]), 2)
        self.assertTrue(all(c["path"] == "app.py" for c in res["addressed_comments"]))
        self.assertEqual(res["addressed_comments"][0]["line"], 2)
        self.assertIn("hello", res["addressed_comments"][0]["summary"])

        # Persisted last_address surfaces on the collapsed pipeline card
        cards = ui_snapshot._pipeline_contribs(self.root)
        last_addr = cards[0].get("last_address")
        self.assertIsInstance(last_addr, dict)
        self.assertEqual(last_addr["commit"], res["commit"])
        self.assertEqual(last_addr["files"], ["app.py"])
        self.assertEqual(len(last_addr["addressed_comments"]), 2)

        # When pushed + resolved > 0, record_address decrements cached unresolved_comments
        writeback.record_address(self.root, spec_id, {
            **res, "pushed": True, "resolved": 2,
        })
        pr_path = self.root / "context" / "contributions" / "owner-app-pr-99.md"
        pr_meta, _ = frontmatter.parse(pr_path.read_text(encoding="utf-8"))
        self.assertEqual(pr_meta.get("unresolved_comments"), "0")

    def test_cli_address_json_and_text_output(self) -> None:
        fake_result = {
            "ok": True,
            "branch": "stead/249-add-badge",
            "commit": "1234567890abcdef",
            "pushed": True,
            "files": ["ctx/sync.py", "ctx/ui_snapshot.py"],
            "pr_url": "https://github.com/owner/app/pull/99",
            "resolved": 2,
            "addressed_comments": [
                {"path": "ctx/sync.py", "line": 110, "summary": "Handle offline error"},
                {"path": "ctx/ui_snapshot.py", "line": 205, "summary": "Pluralize label"},
            ],
        }
        buf = io.StringIO()
        with patch.object(agent, "address_review", return_value=fake_result), redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "address",
                           "--contribution", "contribution-owner-app-issue-249", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["commit"], "1234567890abcdef")
        self.assertEqual(parsed["resolved"], 2)
        self.assertEqual(len(parsed["addressed_comments"]), 2)

        buf_text = io.StringIO()
        with patch.object(agent, "address_review", return_value=fake_result), redirect_stdout(buf_text):
            rc2 = cli.main(["--root", str(self.root), "address",
                            "--contribution", "contribution-owner-app-issue-249"])
        self.assertEqual(rc2, 0)
        out = buf_text.getvalue()
        self.assertIn("1234567890ab", out)
        self.assertIn("addressed: 2 comments, resolved: 2 threads", out)
        self.assertIn("ctx/sync.py:110", out)
        self.assertIn("https://github.com/owner/app/pull/99", out)

    def test_resolve_review_threads_deduplicates_same_thread(self) -> None:
        from ctx import agent_address
        gql_threads = json.dumps({
            "data": {"repository": {"pullRequest": {"reviewThreads": {"nodes": [
                {"id": "THREAD_1", "comments": {"nodes": [
                    {"databaseId": 101}, {"databaseId": 102},
                ]}},
            ]}}}}
        })
        mutations: list[list[str]] = []

        def fake_run(cmd, _cwd):
            if any("reviewThreads" in a for a in cmd):
                return gql_threads
            if any("resolveReviewThread" in a for a in cmd):
                mutations.append(cmd)
                return '{"data":{"resolveReviewThread":{"thread":{"isResolved":true}}}}'
            return "{}"

        resolved = agent_address._resolve_review_threads(
            fake_run, "owner/app", 99,
            [{"id": 101, "path": "app.py", "body": "First"},
             {"id": 102, "path": "app.py", "body": "Follow-up in same thread"}],
            "abcdef123456", self.root,
        )
        self.assertEqual(resolved, 1)
        self.assertEqual(len(mutations), 1)

    def test_cockpit_html_parity_for_badge_and_address_summary(self) -> None:
        html = ui.render_page()
        self.assertIn("data-unresolved-comments", html)
        self.assertIn("data-address-summary", html)
        self.assertIn("data-copy-address-json", html)
        self.assertIn("Addressed summary", html)


if __name__ == "__main__":
    unittest.main()
