"""Tests for feature-builder code-pipeline evals (#57)."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from ctx import frontmatter, pipeline_eval


class TestPipelineEval(unittest.TestCase):
    def test_shipped_pipeline_fixtures_pass(self):
        root = Path(__file__).resolve().parent.parent
        cases = pipeline_eval.list_pipeline_cases(root, "feature-builder")
        self.assertGreaterEqual(len(cases), 2)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "stead"
            shutil.copytree(
                root / "factories" / "feature-builder" / "evals" / "pipeline",
                work / "factories" / "feature-builder" / "evals" / "pipeline",
            )
            report = pipeline_eval.run_pipeline_evals(work, "feature-builder")
            self.assertEqual(report["total"], len(cases))
            self.assertEqual(report["passed"], len(cases))
            by_id = {c["id"]: c for c in report["cases"]}
            self.assertTrue(by_id["pipeline-add-greeting-flag"]["checks_passed"])
            self.assertLessEqual(by_id["pipeline-add-greeting-flag"]["diff_lines"], 40)
            self.assertEqual(by_id["pipeline-add-greeting-flag"]["human_acceptance"], "accepted")
            self.assertFalse(by_id["pipeline-broken-check-detected"]["checks_passed"])
            self.assertTrue(report.get("saved"))
            self.assertTrue((work / report["saved"]).is_file())

    def test_oversized_diff_fails_budget(self):
        case = {
            "id": "pipeline-too-big",
            "title": "Exceeds diff budget",
            "checks": "",
            "max_diff_lines": 2,
            "expected_checks": True,
            "human_accepted": True,
            "files": {"a.txt": "1\n"},
            "candidate_files": {"a.txt": "1\n2\n3\n4\n5\n"},
        }
        res = pipeline_eval.replay_case(case)
        self.assertFalse(res["within_diff_budget"])
        self.assertFalse(res["passed"])

    def test_past_spec_scores_reads_build_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "context" / "documents"
            docs.mkdir(parents=True)
            meta = {
                "id": "document-build-1", "type": "document",
                "title": "Build: demo", "created": "2026-11-29", "updated": "2026-11-29",
                "tags": ["build-record"], "outcome": "committed",
                "correct": "true", "diff_lines": 18,
            }
            (docs / "build-1.md").write_text(
                frontmatter.dumps(meta, "# Build\n"), encoding="utf-8")
            history = pipeline_eval.past_spec_scores(root)
            self.assertEqual(len(history), 1)
            self.assertTrue(history[0]["checks_passed"])
            self.assertEqual(history[0]["diff_lines"], 18)
            self.assertEqual(history[0]["human_acceptance"], "accepted")
            self.assertTrue(history[0]["passed"])


if __name__ == "__main__":
    unittest.main()
