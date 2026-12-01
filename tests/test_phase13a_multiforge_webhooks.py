"""Phase 13A regression tests: GitLab state/branch-encoding/sync/author checks,
Forgejo adapter, forge-routed issue filing + stale lock reclaim, and signed webhooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from ctx import cli, comment, config, db, events, forge, frontmatter, issue_file, objects, sync, ui
from tests.test_ctx import make_root


class Phase13AMultiForgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        self.code = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.code, ignore_errors=True))

    def test_gitlab_view_pr_normalizes_opened_and_url_encodes_branch_protection(self) -> None:
        adapter = forge.adapter_for_repo({"forge": "gitlab"})
        seen: list[list[str]] = []

        def runner(argv, _cwd):
            seen.append(argv)
            if argv[:3] == ["glab", "mr", "view"]:
                return json.dumps({
                    "iid": 14,
                    "web_url": "https://gitlab.com/team/sub/app/-/merge_requests/14",
                    "state": "opened",
                    "draft": False,
                    "target_branch": "release/1.0",
                    "source_branch": "stead/14-fix",
                    "sha": "abc123",
                    "head_pipeline": {"status": "success"},
                })
            if "protected_branches/" in argv[-1]:
                return json.dumps({"name": "release/1.0"})
            if argv[-1] == "projects/:id":
                return json.dumps({"only_allow_merge_if_pipeline_succeeds": True})
            raise AssertionError(argv)

        pr = adapter.view_pr(self.code, branch="stead/14-fix", runner=runner)
        self.assertEqual(pr["state"], "OPEN")
        self.assertTrue(adapter.check_branch_protection(self.code, default_branch="release/1.0", runner=runner))
        self.assertTrue(any("protected_branches/release%2F1.0" in a[-1] for a in seen))

    def test_forgejo_adapter_resolution_and_operations(self) -> None:
        adapter = forge.adapter_for_repo({"url": "https://codeberg.org/alice/demo"})
        self.assertEqual(adapter.kind, "forgejo")

        def runner(argv, _cwd):
            if argv[:3] == ["tea", "pulls", "create"]:
                return "https://codeberg.org/alice/demo/pulls/5\n"
            if argv[:3] == ["tea", "pulls", "list"]:
                return json.dumps([
                    {
                        "index": 5,
                        "html_url": "https://codeberg.org/alice/demo/pulls/5",
                        "state": "open",
                        "draft": False,
                        "base": {"ref": "main"},
                        "head": {"ref": "stead/5-feat", "sha": "deadbeef"},
                    }
                ])
            if argv[:3] == ["tea", "pulls", "merge"]:
                return "merged"
            raise AssertionError(argv)

        url = adapter.create_pr(
            self.code, base="main", head="stead/5-feat", title="Feat", body="Body",
            draft=False, runner=runner,
        )
        self.assertEqual(url, "https://codeberg.org/alice/demo/pulls/5")
        pr = adapter.view_pr(self.code, branch="stead/5-feat", runner=runner)
        self.assertEqual(pr["state"], "OPEN")
        self.assertEqual(pr["number"], 5)
        self.assertEqual(
            adapter.merge_pr(self.code, number=5, method="squash", expected_sha="deadbeef", runner=runner),
            "merged",
        )

    def test_issue_file_routes_through_gitlab_adapter_and_reclaims_dead_lock(self) -> None:
        cli.cmd_repo_add(self.root, "GL App", url="https://gitlab.com/team/gl-app", kind="own")
        rpath, rmeta, rbody = objects.find(self.root, "repo", "repo-team-gl-app")
        rmeta["forge"] = "gitlab"
        rmeta["allow_issue_file"] = "true"
        rmeta["code_path"] = str(self.code)
        rpath.write_text(frontmatter.dumps(rmeta, rbody), encoding="utf-8")

        cpath = self.root / "context/contributions/team-gl-app-issue-local-1.md"
        cmeta = {
            "id": "contribution-team-gl-app-issue-local-1",
            "type": "contribution",
            "title": "Add GitLab feature",
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "repo": "repo-team-gl-app",
            "kind": "issue",
            "number": 0,
            "role": "author",
            "state": "open",
            "visibility": "public",
        }
        cpath.parent.mkdir(parents=True, exist_ok=True)
        cpath.write_text(frontmatter.dumps(cmeta, "# Add GitLab feature\n\nDetails.\n"), encoding="utf-8")

        # Plant a stale lock with dead PID — file_issue must reclaim it instead of deadlocking.
        stale = issue_file._acquire_file_lock(cpath)
        stale.write_text(json.dumps({"pid": 99999999, "host": __import__("socket").gethostname()}), encoding="utf-8")

        def runner(argv, _cwd):
            self.assertEqual(argv[:3], ["glab", "issue", "create"])
            return "https://gitlab.com/team/gl-app/-/issues/42\n"

        res = issue_file.file_issue(self.root, "contribution-team-gl-app-issue-local-1", runner=runner)
        self.assertEqual(res["number"], 42)
        self.assertEqual(res["url"], "https://gitlab.com/team/gl-app/-/issues/42")

    def test_gitlab_comment_checks_author_before_updating_note(self) -> None:
        cli.cmd_repo_add(self.root, "GL App", url="https://gitlab.com/team/gl-app", kind="own")
        rpath, rmeta, rbody = objects.find(self.root, "repo", "repo-team-gl-app")
        rmeta["forge"] = "gitlab"
        rmeta["allow_comment"] = "true"
        rmeta["code_path"] = str(self.code)
        rpath.write_text(frontmatter.dumps(rmeta, rbody), encoding="utf-8")
        cli.cmd_contribution_add(self.root, "Issue 7", "repo-team-gl-app", "issue", 7)

        calls: list[list[str]] = []

        def runner(argv, _cwd):
            calls.append(argv)
            if argv == ["glab", "api", "user"]:
                return json.dumps({"username": "stead-bot"})
            if argv == ["glab", "api", "projects/:id/issues/7/notes"]:
                # Another user planted our marker — must NOT PUT overwrite their note!
                return json.dumps([
                    {"id": 99, "body": f"{comment.COMMENT_MARKER}\nhijacked", "author": {"username": "stranger"}}
                ])
            if argv[:3] == ["glab", "issue", "note"]:
                return "https://gitlab.com/team/gl-app/-/issues/7#note_100"
            raise AssertionError(argv)

        res = comment.comment(
            self.root,
            "contribution-team-gl-app-issue-7",
            "https://gitlab.com/team/gl-app/-/merge_requests/12",
            runner=runner,
        )
        self.assertTrue(res["created"])
        self.assertFalse(any("-X" in c and "PUT" in c for c in calls))
        evts = [e for e in events.read_events(self.root) if e.get("kind") == "comment_posted"]
        self.assertEqual(len(evts), 1)

    def test_sync_gitlab_caches_open_mrs_and_issues(self) -> None:
        cli.cmd_repo_add(self.root, "GL App", url="https://gitlab.com/team/gl-app", kind="own")
        rpath, rmeta, rbody = objects.find(self.root, "repo", "repo-team-gl-app")
        rmeta["forge"] = "gitlab"
        rmeta["code_path"] = str(self.code)
        rpath.write_text(frontmatter.dumps(rmeta, rbody), encoding="utf-8")

        def runner(argv, _cwd):
            if argv[:3] == ["glab", "mr", "list"]:
                return json.dumps([{"iid": 3, "title": "Fix parser", "web_url": "https://gitlab.com/team/gl-app/-/merge_requests/3"}])
            if argv[:3] == ["glab", "issue", "list"]:
                return json.dumps([{"iid": 9, "title": "Add docs", "web_url": "https://gitlab.com/team/gl-app/-/issues/9", "labels": ["stead-build"]}])
            raise AssertionError(argv)

        res = sync.sync_gitlab(self.root, runner=runner)
        self.assertEqual(res["fetched"], 2)
        self.assertEqual(res["new"], 2)
        self.assertIsNotNone(objects.find(self.root, "contribution", "contribution-team-gl-app-pr-3"))
        self.assertIsNotNone(objects.find(self.root, "contribution", "contribution-team-gl-app-issue-9"))


class Phase13ASignedWebhookHttpTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        self.hook_secret = config.set_hook_token(self.root)
        self.httpd = ui.make_server(self.root, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.shutdown)
        self.addCleanup(self.httpd.server_close)

    def _post_hook(self, body: dict, headers: dict[str, str]) -> tuple[int, dict]:
        raw = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/hook",
            data=raw,
            method="POST",
            headers={"Content-Type": "application/json", **headers},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_github_hmac_signature_replay_dedup_ping_gitlab_and_revoke(self) -> None:
        payload = {
            "action": "labeled",
            "repository": {"full_name": "me/app"},
            "issue": {"number": 55, "title": "Ship feature", "html_url": "https://github.com/me/app/issues/55", "labels": [{"name": "stead-build"}]},
        }
        raw = json.dumps(payload).encode("utf-8")
        good_sig = "sha256=" + hmac.new(self.hook_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

        # Bad signature -> 401
        code, _ = self._post_hook(payload, {"X-Hub-Signature-256": "sha256=deadbeef", "X-GitHub-Event": "issues"})
        self.assertEqual(code, 401)

        # Valid HMAC -> 200 + event recorded + inbox note written
        code, body = self._post_hook(
            payload,
            {"X-Hub-Signature-256": good_sig, "X-GitHub-Event": "issues", "X-GitHub-Delivery": "deliv-1"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["event"], "webhook_issue")

        # Duplicate delivery ID -> 200 duplicate without re-capturing
        code2, body2 = self._post_hook(
            payload,
            {"X-Hub-Signature-256": good_sig, "X-GitHub-Event": "issues", "X-GitHub-Delivery": "deliv-1"},
        )
        self.assertEqual(code2, 200)
        self.assertTrue(body2["duplicate"])

        # Ping returns pong without creating an inbox file
        ping_sig = "sha256=" + hmac.new(self.hook_secret.encode("utf-8"), b"{}", hashlib.sha256).hexdigest()
        code3, body3 = self._post_hook({}, {"X-Hub-Signature-256": ping_sig, "X-GitHub-Event": "ping"})
        self.assertEqual(code3, 200)
        self.assertTrue(body3["pong"])

        # GitLab X-Gitlab-Token works cleanly
        gl_payload = {
            "project": {"path_with_namespace": "team/app"},
            "object_attributes": {"iid": 8, "title": "GL MR", "url": "https://gitlab.com/team/app/-/merge_requests/8"},
        }
        code4, body4 = self._post_hook(
            gl_payload,
            {"X-Gitlab-Token": self.hook_secret, "X-Gitlab-Event": "Merge Request Hook"},
        )
        self.assertEqual(code4, 200)
        self.assertEqual(body4["event"], "webhook_gitlab")

        # Revoking token disables /hook (404)
        status, raw_rev, _ct = ui.dispatch(self.root, "POST", "/api/hook", {}, {"revoke": True}, token_ok=True)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw_rev)["revoked"])
        code5, _ = self._post_hook(gl_payload, {"X-Gitlab-Token": self.hook_secret})
        self.assertEqual(code5, 404)


if __name__ == "__main__":
    unittest.main()
