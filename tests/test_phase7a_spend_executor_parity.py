"""Tests for Phase 7A: global spend ledger in models.complete, executor spec_only/acceptance,
CLI spec approve --build flags, and async /api/factory/watch."""

from __future__ import annotations

import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import cli, executor, models, spend, ui
from ctx.autonomy import set_defaults
from ctx.tasks import TaskRunner


class TestPhase7AGlobalSpendAndParity(unittest.TestCase):
    def test_models_complete_records_role_spend_and_enforces_caps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            models.set_model(root, provider="openai", name="gpt-4o-mini",
                             api_key="sk-test", input_price=1.0, output_price=2.0)
            settings = models.resolve(root, "review")
            self.assertEqual(settings["_role"], "review")
            self.assertEqual(settings["_root"], str(root))

            def fake_transport(body, _s):
                return {
                    "choices": [{"message": {"content": "LGTM"}}],
                    "usage": {"prompt_tokens": 100_000, "completion_tokens": 50_000},
                }

            reply = models.complete("review this diff", settings, transport=fake_transport)
            self.assertEqual(reply, "LGTM")

            summary = spend.summarize_spend(root)
            self.assertEqual(summary["entries"], 1)
            self.assertIn("review", summary["by_role"])
            self.assertEqual(summary["by_role"]["review"]["tokens"], 150_000)
            self.assertGreater(summary["by_role"]["review"]["usd"], 0.0)

            # Tight daily spend cap blocks subsequent non-build calls (e.g. draft/review)
            set_defaults(root, max_spend_per_day_usd=0.05)
            with self.assertRaises(models.ModelError) as ctx_err:
                models.complete("another call", settings, transport=fake_transport)
            self.assertIn("daily spend cap reached", str(ctx_err.exception))

            # record_spend=False skips ledger check/write (used by agent.build to avoid double-counting)
            reply2 = models.complete("build call", settings, transport=fake_transport,
                                     record_spend=False)
            self.assertEqual(reply2, "LGTM")
            self.assertEqual(spend.summarize_spend(root)["entries"], 1)

    def test_executor_spec_only_blocks_code_changes(self) -> None:
        with self.assertRaises(executor.ExecutorError) as ctx_err:
            executor.verify_executor_changes(
                [("src/app.py", " M")], set(), {}, spec_only=True
            )
        self.assertIn("spec reach", str(ctx_err.exception))

        changed, deleted = executor.verify_executor_changes(
            [("docs/spec.md", "??")], set(), {}, spec_only=True
        )
        self.assertEqual(changed, ["docs/spec.md"])
        self.assertEqual(deleted, [])

    def test_cli_spec_approve_accepts_build_flags(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args([
            "spec", "approve", "--contribution", "contrib-1",
            "--build", "--publish", "--wait", "--steps", "50",
            "--max-tokens", "500000", "--max-cost", "1.5",
        ])
        self.assertTrue(args.build)
        self.assertTrue(args.publish)
        self.assertTrue(args.wait)
        self.assertEqual(args.steps, 50)
        self.assertEqual(args.max_tokens, 500000)
        self.assertEqual(args.max_cost, 1.5)

    def test_api_factory_watch_build_runs_async_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            runner = TaskRunner()
            with mock.patch.object(ui, "watch_now", return_value={"ok": True, "ran": [], "skipped": []}):
                status, body, _ = ui.dispatch(root, "POST", "/api/factory/watch", "",
                                              {"build": True, "workers": 2, "async": True},
                                              token_ok=True, tasks=runner)
                import json
                res = json.loads(body) if isinstance(body, (bytes, str)) else body
                self.assertEqual(status, 200)
                self.assertTrue(res.get("async"))
                self.assertTrue(res.get("task"))
                for _ in range(50):
                    t = runner.get(res["task"])
                    if t and t["status"] in ("done", "failed"):
                        break
                    import time
                    time.sleep(0.02)
                self.assertEqual(runner.get(res["task"])["status"], "done")


if __name__ == "__main__":
    unittest.main()
