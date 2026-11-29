"""Tests for unified-diff patch edits and lifted per-file size cap (#55)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from ctx import agent, db, frontmatter, spec as spec_approval


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, encoding="utf-8")
    return done.stdout


class TestUnifiedDiff(unittest.TestCase):
    def test_single_hunk_with_headers(self):
        src = "alpha\nbeta\ngamma\ndelta\n"
        diff = (
            "--- a/file.txt\n"
            "+++ b/file.txt\n"
            "@@ -1,4 +1,4 @@\n"
            " alpha\n"
            "-beta\n"
            "+BETA\n"
            " gamma\n"
            " delta\n"
        )
        out, note = agent._apply_unified_diff(src, diff)
        self.assertEqual(out, "alpha\nBETA\ngamma\ndelta\n")
        self.assertIn("1 hunk", note)

    def test_multi_hunk_tracks_line_offset(self):
        src = "\n".join(f"line {i}" for i in range(1, 21)) + "\n"
        diff = (
            "@@ -2,3 +2,5 @@\n"
            " line 2\n"
            "+inserted A\n"
            "+inserted B\n"
            " line 3\n"
            " line 4\n"
            "@@ -18,3 +20,2 @@\n"
            " line 18\n"
            "-line 19\n"
            " line 20\n"
        )
        out, note = agent._apply_unified_diff(src, diff)
        lines = out.splitlines()
        self.assertEqual(lines[1:5], ["line 2", "inserted A", "inserted B", "line 3"])
        self.assertEqual(lines[-2:], ["line 18", "line 20"])
        self.assertIn("2 hunk", note)

    def test_fuzzy_unique_line_fallback(self):
        src = "one\ntwo\nthree\nfour\nfive\n"
        # Header claims line 1, actual context starts at line 3.
        diff = (
            "@@ -1,3 +1,3 @@\n"
            " three\n"
            "-four\n"
            "+FOUR\n"
            " five\n"
        )
        out, _note = agent._apply_unified_diff(src, diff)
        self.assertEqual(out, "one\ntwo\nthree\nFOUR\nfive\n")

    def test_mismatch_and_malformed_raise(self):
        with self.assertRaises(ValueError):
            agent._apply_unified_diff("a\nb\n", "")
        with self.assertRaises(ValueError):
            agent._apply_unified_diff("a\nb\n", "not a diff")
        with self.assertRaises(ValueError):
            agent._apply_unified_diff(
                "a\nb\n",
                "@@ -1,2 +1,2 @@\n a\n-missing\n+x\n",
            )
        # Incomplete replacement count must be rejected.
        with self.assertRaises(ValueError):
            agent._apply_unified_diff(
                "a\nb\n",
                "@@ -1,2 +1,3 @@\n a\n-b\n+B\n",
            )

    def test_empty_file_and_newline_preservation(self):
        # Deleting the only line returns empty string, not "\n".
        out, _ = agent._apply_unified_diff("a\n", "@@ -1,1 +0,0 @@\n-a\n")
        self.assertEqual(out, "")
        # Inserting into an empty file does not add an extra blank line.
        out, _ = agent._apply_unified_diff("", "@@ -0,0 +1,2 @@\n+one\n+two\n")
        self.assertEqual(out, "one\ntwo\n")
        # Respects "\ No newline at end of file".
        out, _ = agent._apply_unified_diff(
            "a\n", "@@ -1,1 +1,1 @@\n-a\n+b\n\\ No newline at end of file\n")
        self.assertEqual(out, "b")

    def test_fuzzy_displacement_carried_to_later_insertion(self):
        src = "zero\none\ntwo\nthree\nfour\n"
        # First hunk claims line 1 but matches at line 2 (+1 shift);
        # second hunk inserts after old line 3 (which is actually line 4).
        diff = (
            "@@ -1,2 +1,2 @@\n"
            " one\n"
            "-two\n"
            "+TWO\n"
            "@@ -3,0 +4,1 @@\n"
            "+AFTER_THREE\n"
        )
        out, _ = agent._apply_unified_diff(src, diff)
        self.assertEqual(out, "zero\none\nTWO\nthree\nAFTER_THREE\nfour\n")

    def test_schemas_include_patch_and_diff(self):
        build_props = agent._ACTION_RESPONSE_FORMAT["json_schema"]["schema"]["properties"]
        self.assertIn("patch", build_props["action"]["enum"])
        self.assertIn("diff", build_props)
        self.assertIn("diff", agent._ACTION_FIELDS)

        addr_props = agent._ADDRESS_RESPONSE_FORMAT["json_schema"]["schema"]["properties"]
        self.assertIn("patch", addr_props["action"]["enum"])
        self.assertIn("diff", addr_props)

    def test_patch_and_edit_work_on_file_larger_than_max_file_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ctx"
            code = Path(tmp) / "repo"
            root.mkdir()
            code.mkdir()
            for folder in ("context/repos", "context/contributions"):
                (root / folder).mkdir(parents=True)

            # Initialize a real git repo with a >200KB file.
            _git(code, "init", "-b", "main")
            _git(code, "config", "user.email", "test@example.com")
            _git(code, "config", "user.name", "Test")
            big_lines = [f"# padding line {i:05d} " + ("x" * 60) for i in range(3200)]
            big_lines[10] = "MARKER = 'before'"
            big_lines[-5] = "TAIL_MARKER = 'old_tail'"
            big_text = "\n".join(big_lines) + "\n"
            self.assertGreater(len(big_text.encode("utf-8")), agent.MAX_FILE_BYTES)
            (code / "big.py").write_text(big_text, encoding="utf-8")
            _git(code, "add", "big.py")
            _git(code, "commit", "-m", "initial")

            repo_id = "repo-example-demo"
            repo = {
                "id": repo_id, "type": "repo", "title": "demo",
                "created": "2026-11-29", "updated": "2026-11-29",
                "status": "active", "kind": "own", "default_branch": "main",
                "code_path": str(code), "reach": "shadow",
                "trigger": "on-demand", "require_tests": "false",
            }
            (root / "context/repos/demo.md").write_text(
                frontmatter.dumps(repo, "# demo\n"), encoding="utf-8")

            body = (
                "Update the two markers inside the large source file using a unified diff "
                "patch and an in-place edit without rewriting the entire file from scratch "
                "so files larger than two hundred kilobytes can still be modified safely.\n\n"
                "## Acceptance criteria\n"
                "- [ ] `MARKER` is updated to `'after'`\n"
                "- [ ] `TAIL_MARKER` is updated to `'new_tail'`\n\n"
                "## Plan\n"
                "- Patch `big.py` with a unified diff and verify the file.\n"
            )
            contrib_id = "contrib-demo-issue-55"
            contrib = {
                "id": contrib_id, "type": "contribution", "title": "Patch large file",
                "created": "2026-11-29", "updated": "2026-11-29",
                "repo": repo_id, "kind": "issue", "number": 55,
                "role": "author", "state": "open", "tags": ["feature-spec"],
            }
            (root / "context/contributions/issue-55.md").write_text(
                frontmatter.dumps(contrib, body), encoding="utf-8")
            db.init_db(root)
            spec_approval.approve(root, contrib_id)

            diff_text = (
                "@@ -10,3 +10,3 @@\n"
                f" {big_lines[9]}\n"
                "-MARKER = 'before'\n"
                "+MARKER = 'after'\n"
                f" {big_lines[11]}\n"
            )
            replies = iter([
                json.dumps({"action": "plan", "summary": "Patch big.py markers."}),
                json.dumps({"action": "patch", "path": "big.py", "diff": diff_text}),
                json.dumps({
                    "action": "edit",
                    "path": "big.py",
                    "old": "TAIL_MARKER = 'old_tail'",
                    "new": "TAIL_MARKER = 'new_tail'",
                }),
                json.dumps({"action": "finish", "summary": "Updated both markers in big.py."}),
            ])

            result = agent.build(root, contrib_id, responder=lambda _p: next(replies))
            self.assertTrue(result.get("commit"))
            # Verify the committed branch has both edits applied.
            committed = _git(code, "show", f"{result['branch']}:big.py")
            self.assertIn("MARKER = 'after'", committed)
            self.assertIn("TAIL_MARKER = 'new_tail'", committed)
            self.assertGreater(len(committed.encode("utf-8")), agent.MAX_FILE_BYTES)


if __name__ == "__main__":
    unittest.main()
