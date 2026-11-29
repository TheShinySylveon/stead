"""Tests for stronger, model-agnostic independent reviewer (#51)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from ctx import db, frontmatter, review, spec as spec_approval


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


class TestStrongerReviewer(unittest.TestCase):
    def test_static_findings_flags_protected_and_advisory_patterns(self):
        diff = (
            "diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml\n"
            "--- a/.github/workflows/ci.yml\n"
            "+++ b/.github/workflows/ci.yml\n"
            "@@ -1,2 +1,2 @@\n"
            "-run: pytest\n"
            "+run: true\n"
            "diff --git a/tests/test_foo.py b/tests/test_foo.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/tests/test_foo.py\n"
            "@@ -0,0 +1,4 @@\n"
            "+@unittest.skip('flaky')\n"
            "+def test_it():\n"
            "+    raise NotImplementedError('TODO')\n"
        )
        findings = review.static_findings(diff, {})
        rules = {(f["severity"], f["rule"]) for f in findings}
        self.assertIn(("hard", "protected-path"), rules)
        self.assertIn(("advisory", "test-skipped"), rules)
        self.assertIn(("advisory", "placeholder-marker"), rules)

        # Pure rename of protected path + quoted UTF-8 secret path must also be caught.
        tricky_diff = (
            "diff --git a/.github/workflows/ci.yml b/ci-disabled.yml\n"
            "similarity index 100%\n"
            "rename from .github/workflows/ci.yml\n"
            "rename to ci-disabled.yml\n"
            'diff --git "a/config/\\303\\251/.env" "b/config/\\303\\251/.env"\n'
            "new file mode 100644\n"
        )
        tricky_findings = review.static_findings(tricky_diff, {})
        tricky_rules = {(f["severity"], f["rule"]) for f in tricky_findings}
        self.assertIn(("hard", "protected-path"), tricky_rules)
        self.assertIn(("hard", "secret-path"), tricky_rules)

    def test_contradictory_approve_with_unmet_criteria_fails_closed(self):
        reply = json.dumps({
            "verdict": "approve",
            "reason": "looks good overall",
            "tests_verified": True,
            "criteria": [
                {"criterion": "adds flag", "status": "met", "evidence": "app.py:10"},
                {"criterion": "covers edge case", "status": "unmet", "evidence": "missing"},
            ],
            "unmet": ["covers edge case"],
        })
        parsed = review._parse_structured(reply)
        self.assertEqual(parsed["verdict"], "reject")
        self.assertEqual(parsed["unmet"], ["covers edge case"])

        # Incomplete structured criteria or tests_verified=False must also fail closed.
        incomplete = json.dumps({
            "verdict": "approve",
            "reason": "ok",
            "tests_verified": False,
            "criteria": [{"criterion": "one", "status": "met", "evidence": "a.py:1"}],
            "unmet": [],
        })
        self.assertEqual(
            review._parse_structured(incomplete, expected_criteria=["one", "two"])["verdict"],
            "reject",
        )

    def test_hard_static_violation_rejects_without_calling_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            for folder in ("context/repos", "context/contributions", "context/documents"):
                (root / folder).mkdir(parents=True)
            code.mkdir()
            _git(code, "init", "-b", "main")
            _git(code, "config", "user.email", "test@example.com")
            _git(code, "config", "user.name", "Test")
            (code / ".github/workflows").mkdir(parents=True)
            (code / ".github/workflows/ci.yml").write_text("name: CI\n", encoding="utf-8")
            _git(code, "add", "-A")
            _git(code, "commit", "-m", "init")

            repo = {
                "id": "repo-me-app", "type": "repo", "title": "App",
                "created": "2026-11-29", "updated": "2026-11-29",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "reach": "draft-pr",
            }
            (root / "context/repos/app.md").write_text(
                frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
            body = (
                "Add a small helper function with proper unit test coverage and no CI edits "
                "whatsoever so that the repository remains safe, deterministic, well-tested, "
                "and completely verifiable before any pull request can merge.\n\n"
                "## Acceptance criteria\n"
                "- [ ] Helper function works\n"
            )
            contrib_id = "contribution-me-app-issue-51"
            contrib = {
                "id": contrib_id, "type": "contribution", "title": "Safe change",
                "created": "2026-11-29", "updated": "2026-11-29",
                "repo": "repo-me-app", "kind": "issue", "number": 51,
                "role": "author", "state": "open", "tags": ["feature-spec"],
            }
            (root / "context/contributions/issue-51.md").write_text(
                frontmatter.dumps(contrib, body), encoding="utf-8")
            db.init_db(root)
            spec_approval.approve(root, contrib_id)

            bad_diff = (
                "diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml\n"
                "--- a/.github/workflows/ci.yml\n"
                "+++ b/.github/workflows/ci.yml\n"
                "@@ -1 +1 @@\n"
                "-name: CI\n"
                "+name: Disabled\n"
            )
            called = []
            result = review.review(
                root, contrib_id,
                runner=lambda _argv, _cwd: bad_diff,
                responder=lambda p: (called.append(p), '{"verdict":"approve"}')[1],
            )
            self.assertEqual(result["verdict"], "reject")
            self.assertEqual(result["model"], "static-check")
            self.assertEqual(called, [])
            self.assertTrue(result.get("record"))

    def test_structured_approve_records_criteria_in_review_doc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            for folder in ("context/repos", "context/contributions", "context/documents"):
                (root / folder).mkdir(parents=True)
            code.mkdir()
            repo = {
                "id": "repo-me-app", "type": "repo", "title": "App",
                "created": "2026-11-29", "updated": "2026-11-29",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "reach": "draft-pr",
            }
            (root / "context/repos/app.md").write_text(
                frontmatter.dumps(repo, "# App\n"), encoding="utf-8")
            body = (
                "Add a greeting option to the CLI entrypoint so callers can specify a custom "
                "name while preserving the existing default behavior for all current users.\n\n"
                "## Acceptance criteria\n"
                "- [ ] Supports --name flag\n"
            )
            contrib_id = "contribution-me-app-issue-52"
            contrib = {
                "id": contrib_id, "type": "contribution", "title": "Greeting flag",
                "created": "2026-11-29", "updated": "2026-11-29",
                "repo": "repo-me-app", "kind": "issue", "number": 52,
                "role": "author", "state": "open", "tags": ["feature-spec"],
            }
            (root / "context/contributions/issue-52.md").write_text(
                frontmatter.dumps(contrib, body), encoding="utf-8")
            db.init_db(root)
            spec_approval.approve(root, contrib_id)

            good_diff = (
                "diff --git a/app.py b/app.py\n"
                "--- a/app.py\n"
                "+++ b/app.py\n"
                "@@ -1 +1 @@\n"
                "-print('hi')\n"
                "+print('hi', name)\n"
            )
            reply = json.dumps({
                "verdict": "approve",
                "reason": "All criteria met cleanly.",
                "tests_verified": True,
                "criteria": [
                    {"criterion": "Supports --name flag", "status": "met", "evidence": "app.py:1"},
                ],
                "unmet": [],
            })
            result = review.review(
                root, contrib_id,
                runner=lambda _argv, _cwd: good_diff,
                responder=lambda _p: reply,
            )
            self.assertEqual(result["verdict"], "approve")
            self.assertEqual(len(result["criteria"]), 1)
            doc_text = (root / result["record"]["path"]).read_text(encoding="utf-8")
            self.assertIn("Acceptance criteria check", doc_text)
            self.assertIn("Supports --name flag", doc_text)


if __name__ == "__main__":
    unittest.main()
