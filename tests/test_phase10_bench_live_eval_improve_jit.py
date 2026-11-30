"""Tests for Phase 10: model bench ledger & comparison (#241), live pipeline eval replay,
active improve auto-indexing, and JIT context tools."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ctx import bench, db, frontmatter, pipeline_eval, ui, writeback


class TestPhase10BenchLiveEvalImprove(unittest.TestCase):
    def test_bench_ledger_records_history_and_compares_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # Record two synthetic benchmark runs for different profiles/models
            bench.record_bench(root, {
                "role": "build", "profile": "qwen", "provider": "ollama",
                "model": "qwen3-coder", "ready": True, "passed": 3, "total": 3,
                "checks": [{"id": "json_action", "passed": True, "ms": 120}],
            })
            bench.record_bench(root, {
                "role": "build", "profile": "deepseek", "provider": "openrouter",
                "model": "deepseek-v3", "ready": False, "passed": 2, "total": 3,
                "checks": [{"id": "json_action", "passed": True, "ms": 300}],
            })
            hist = bench.bench_history(root)
            self.assertEqual(len(hist), 2)
            comp = bench.compare_profiles(root)
            self.assertEqual(len(comp), 2)
            # Ready profile sorts ahead of not-ready profile
            self.assertEqual(comp[0]["profile"], "qwen")

            status, body, _ = ui.dispatch(root, "GET", "/api/model/bench/history", "", {}, token_ok=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(len(data["comparison"]), 2)

    def test_live_pipeline_eval_replay_applies_model_json_and_runs_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            case = {
                "id": "live-add-fn",
                "title": "Add helper returning 42",
                "spec": "Update app.py so answer() returns 42.",
                "files": {
                    "app.py": "def answer():\n    return 0\n",
                    "test_app.py": "import app\nassert app.answer() == 42\n",
                },
                "checks": "python test_app.py",
                "max_diff_lines": 20,
            }

            def fake_responder(_prompt: str) -> str:
                return json.dumps({"files": {"app.py": "def answer():\n    return 42\n"}})

            res = pipeline_eval.replay_case_live(root, case, responder=fake_responder)
            self.assertTrue(res["passed"], res)
            self.assertTrue(res["checks_passed"])
            self.assertEqual(res["source"], "live")

            # Attempting to overwrite the fixture test file must be rejected.
            bad = pipeline_eval.replay_case_live(
                root, case, responder=lambda _p: json.dumps({"files": {"test_app.py": "pass\n"}})
            )
            self.assertFalse(bad["passed"])
            self.assertIn("protected/test", bad["check_excerpt"])

    def test_accept_improvement_auto_indexes_prompt_and_eval_case_in_state_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "factories/feature-builder/prompts").mkdir(parents=True)
            (root / "factories/feature-builder/evals").mkdir(parents=True)
            (root / "factories/feature-builder/FACTORY.md").write_text("# Feature Builder\n", encoding="utf-8")
            (root / "factories/feature-builder/prompts/v1.md").write_text("v1 prompt\n", encoding="utf-8")
            (root / "inbox").mkdir(parents=True)
            db.init_db(root)

            prop = root / "inbox/propose-improvement-prompt-v2.md"
            prop.write_text(frontmatter.dumps({
                "id": "prop-1", "type": "document", "title": "Better prompt",
                "improvement_type": "prompt", "factory": "feature-builder",
                "created": "2026-11-30", "updated": "2026-11-30",
            }, "# Better prompt\n\n## Rationale\n\nClearer rules.\n\n## Change\n\nv2 improved prompt\n"), encoding="utf-8")

            res = writeback.accept_improvement(root, prop.name)
            self.assertTrue(res["path"].endswith("v2.md"))
            conn = db.connect(root)
            try:
                versions = [
                    r["version"] for r in conn.execute(
                        "SELECT version FROM prompt_versions WHERE factory = 'feature-builder'"
                    ).fetchall()
                ]
            finally:
                conn.close()
            self.assertIn("v2", versions)


if __name__ == "__main__":
    unittest.main()
