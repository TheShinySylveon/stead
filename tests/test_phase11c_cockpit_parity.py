"""Phase 11C regression tests: Cockpit/API/CLI bug fixes and JS-to-backend route cross-check."""

from __future__ import annotations

import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, config, db, ui
from tests.test_ctx import make_root

REPO_ROOT = Path(__file__).resolve().parent.parent


class Phase11CRouteCrossCheckTest(unittest.TestCase):
    def test_every_api_route_in_cockpit_js_exists_in_backend(self) -> None:
        js_routes: set[str] = set()
        for js_file in sorted((REPO_ROOT / "ctx" / "cockpit").glob("*.js")):
            text = js_file.read_text(encoding="utf-8")
            for match in re.findall(r'["\'](/api/[a-z0-9/_-]+)["\'\?]', text):
                if not match.endswith("/"):
                    js_routes.add(match)
        self.assertTrue(js_routes, "expected to find /api/ routes in ctx/cockpit/*.js")

        backend_src = (
            (REPO_ROOT / "ctx" / "ui.py").read_text(encoding="utf-8")
            + "\n"
            + (REPO_ROOT / "ctx" / "ui_server.py").read_text(encoding="utf-8")
        )
        backend_routes = set(re.findall(r'["\'](/api/[a-z0-9/_-]+)["\']', backend_src))
        missing = sorted(r for r in js_routes if r not in backend_routes)
        self.assertEqual(
            missing,
            [],
            f"Cockpit JS references non-existent backend API routes: {missing}",
        )


class Phase11CApiAndCliFixesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        cli.cmd_repo_add(self.root, "My App", url="https://github.com/testuser/my-app")

    def test_create_local_only_contribution_with_description_and_criteria(self) -> None:
        res = ui.create_contribution(
            self.root,
            {
                "title": "Local spec",
                "repo": "repo-testuser-my-app",
                "kind": "issue",
                "number": 0,
                "description": "Local issue description.",
                "criteria": "first criterion\nsecond criterion",
            },
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["id"], "contribution-testuser-my-app-issue-local-1")
        created_path = self.root / "context/contributions/testuser-my-app-issue-local-1.md"
        self.assertTrue(created_path.is_file())
        text = created_path.read_text(encoding="utf-8")
        self.assertIn("Local issue description.", text)
        self.assertIn("- [ ] first criterion", text)

    def test_set_repo_accepts_universal_reach_aliases(self) -> None:
        for alias, expected in (("observe", "shadow"), ("build", "pr"), ("deliver", "merge")):
            res = ui.set_repo(self.root, "repo-testuser-my-app", {"reach": alias})
            self.assertTrue(res["ok"])
            repo_text = (self.root / "context/repos/testuser-my-app.md").read_text(encoding="utf-8")
            self.assertIn(f"reach: {expected}", repo_text)

    def test_improve_reject_missing_proposal_raises_ui_error_not_500(self) -> None:
        status, raw, _ct = ui.dispatch(
            self.root, "POST", "/api/improve/reject", {},
            {"name": "nonexistent.md"}, token_ok=True,
        )
        body = json.loads(raw)
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_review_address_requires_confirm_and_refuses_shared_server_push(self) -> None:
        status, raw, _ct = ui.dispatch(
            self.root,
            "POST",
            "/api/review/address",
            {},
            {"contribution": "contribution-testuser-my-app-issue-1"},
            token_ok=True,
        )
        body = json.loads(raw)
        self.assertEqual(status, 400)
        self.assertIn("confirm", str(body.get("error", "")).lower())

        config.choose(self.root, "multi")
        status2, raw2, _ct2 = ui.dispatch(
            self.root,
            "POST",
            "/api/review/address",
            {},
            {"contribution": "contribution-testuser-my-app-issue-1", "confirm": True},
            token_ok=True,
        )
        body2 = json.loads(raw2)
        self.assertEqual(status2, 400)
        self.assertIn("shared server", str(body2.get("error", "")).lower())

    def test_contribution_list_json_emits_empty_array_when_no_matches(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.cmd_contribution_list(self.root, json=True)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), [])


if __name__ == "__main__":
    unittest.main()
