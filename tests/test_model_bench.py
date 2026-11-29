"""Tests for model readiness self-test (`stead model bench`, #241)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import bench, cli, db, models, ui


_GOOD_REPLIES = [
    json.dumps({"action": "read", "path": "app.py"}),
    json.dumps({
        "action": "edit",
        "path": "greet.py",
        "old": '    prefix = "Hello"',
        "new": '    prefix = "Hi"',
    }),
    json.dumps({
        "action": "patch",
        "path": "calc.py",
        "diff": (
            "@@ -1,3 +1,3 @@\n"
            " def add(a, b):\n"
            "-    total = a + b\n"
            "+    total = a + b + 1\n"
            "     return total\n"
        ),
    }),
]


def _queue_responder(replies: list[str]):
    items = list(replies)

    def _respond(_prompt: str) -> str:
        return items.pop(0)

    return _respond


class ModelBenchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (self.root / "context" / folder).mkdir(parents=True)
        (self.root / "inbox").mkdir()
        db.init_db(self.root)

    def test_bench_model_all_pass_with_fake_responder(self) -> None:
        result = bench.bench_model(
            self.root,
            role="build",
            responder=_queue_responder(_GOOD_REPLIES),
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["ready"])
        self.assertEqual(result["passed"], 3)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["role"], "build")
        self.assertEqual(
            [c["id"] for c in result["checks"]],
            ["json_action", "exact_edit", "unified_diff"],
        )
        for chk in result["checks"]:
            self.assertTrue(chk["passed"], chk)
            self.assertIsInstance(chk["ms"], int)
            self.assertGreaterEqual(chk["ms"], 0)
            self.assertTrue(chk["label"])
            self.assertTrue(chk["detail"])

    def test_bench_model_partial_fail_bad_json_and_broken_edit(self) -> None:
        replies = [
            "not json at all",
            json.dumps({
                "action": "edit",
                "path": "greet.py",
                "old": "nonexistent line",
                "new": "replacement",
            }),
            _GOOD_REPLIES[2],
        ]
        result = bench.bench_model(
            self.root,
            role="draft",
            responder=_queue_responder(replies),
        )
        self.assertTrue(result["ok"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["passed"], 1)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["role"], "draft")
        by_id = {c["id"]: c for c in result["checks"]}
        self.assertFalse(by_id["json_action"]["passed"])
        self.assertFalse(by_id["exact_edit"]["passed"])
        self.assertIn("not found", by_id["exact_edit"]["detail"])
        self.assertTrue(by_id["unified_diff"]["passed"])

    def test_bench_model_broken_unified_diff_fails_check(self) -> None:
        replies = [
            _GOOD_REPLIES[0],
            _GOOD_REPLIES[1],
            json.dumps({"action": "patch", "path": "calc.py", "diff": "bad diff"}),
        ]
        result = bench.bench_model(
            self.root,
            responder=_queue_responder(replies),
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["passed"], 2)
        by_id = {c["id"]: c for c in result["checks"]}
        self.assertFalse(by_id["unified_diff"]["passed"])

    def test_bench_model_rejects_missing_or_wrong_path_on_edit_and_patch(self) -> None:
        # Missing path on both edit and patch
        missing_replies = [
            _GOOD_REPLIES[0],
            json.dumps({
                "action": "edit",
                "old": '    prefix = "Hello"',
                "new": '    prefix = "Hi"',
            }),
            json.dumps({
                "action": "patch",
                "diff": (
                    "@@ -1,3 +1,3 @@\n"
                    " def add(a, b):\n"
                    "-    total = a + b\n"
                    "+    total = a + b + 1\n"
                    "     return total\n"
                ),
            }),
        ]
        res_missing = bench.bench_model(
            self.root, responder=_queue_responder(missing_replies)
        )
        self.assertFalse(res_missing["ready"])
        self.assertEqual(res_missing["passed"], 1)
        by_id = {c["id"]: c for c in res_missing["checks"]}
        self.assertFalse(by_id["exact_edit"]["passed"])
        self.assertIn("greet.py", by_id["exact_edit"]["detail"])
        self.assertFalse(by_id["unified_diff"]["passed"])
        self.assertIn("calc.py", by_id["unified_diff"]["detail"])

        # Wrong path on both edit and patch
        wrong_replies = [
            _GOOD_REPLIES[0],
            json.dumps({
                "action": "edit",
                "path": "other.py",
                "old": '    prefix = "Hello"',
                "new": '    prefix = "Hi"',
            }),
            json.dumps({
                "action": "patch",
                "path": "wrong.py",
                "diff": (
                    "@@ -1,3 +1,3 @@\n"
                    " def add(a, b):\n"
                    "-    total = a + b\n"
                    "+    total = a + b + 1\n"
                    "     return total\n"
                ),
            }),
        ]
        res_wrong = bench.bench_model(
            self.root, responder=_queue_responder(wrong_replies)
        )
        self.assertFalse(res_wrong["ready"])
        self.assertEqual(res_wrong["passed"], 1)
        by_id_wrong = {c["id"]: c for c in res_wrong["checks"]}
        self.assertFalse(by_id_wrong["exact_edit"]["passed"])
        self.assertIn("other.py", by_id_wrong["exact_edit"]["detail"])
        self.assertFalse(by_id_wrong["unified_diff"]["passed"])
        self.assertIn("wrong.py", by_id_wrong["unified_diff"]["detail"])

    def test_bench_model_scrubs_echoed_api_key_in_check_detail(self) -> None:
        secret = "sk-echoed-secret-key-42"
        models.set_model(
            self.root,
            provider="openai",
            name="gpt-4.1-mini",
            api_key=secret,
        )
        echo_replies = [
            json.dumps({"action": "read", "path": f"leaked-{secret}.py"}),
            json.dumps({"action": "edit", "path": f"bad-{secret}.py", "old": "a", "new": "b"}),
            json.dumps({"action": "patch", "path": "calc.py", "diff": f"bad-{secret}"}),
        ]

        def fake_complete(_prompt, _settings, **_kw):
            return echo_replies.pop(0)

        with patch("ctx.models.complete", side_effect=fake_complete):
            result = bench.bench_model(self.root, role="build")

        self.assertFalse(result["ready"])
        serialized = json.dumps(result)
        self.assertNotIn(secret, serialized)
        for chk in result["checks"]:
            self.assertIn("[redacted]", chk["detail"])

    def test_bench_model_resolves_role_and_never_leaks_api_key(self) -> None:
        secret = "sk-super-secret-bench-key-999"
        models.set_model(
            self.root,
            provider="openai",
            name="gpt-4.1-mini",
            api_key=secret,
        )
        queue = list(_GOOD_REPLIES)

        def fake_complete(prompt, settings, *, timeout=60, temperature=0, **_kw):
            self.assertEqual(settings["name"], "gpt-4.1-mini")
            self.assertEqual(temperature, 0)
            return queue.pop(0)

        with patch("ctx.models.complete", side_effect=fake_complete):
            result = bench.bench_model(self.root, role="build")

        self.assertTrue(result["ready"])
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["model"], "gpt-4.1-mini")
        self.assertNotIn(secret, json.dumps(result))

    def test_bench_model_invalid_role_raises_model_error(self) -> None:
        with self.assertRaises(models.ModelError):
            bench.bench_model(self.root, role="nonexistent")

    def test_cli_model_bench_json_and_text_output(self) -> None:
        ready_result = bench.bench_model(
            self.root, responder=_queue_responder(_GOOD_REPLIES)
        )
        ready_result["provider"] = "ollama"
        ready_result["model"] = "qwen2.5-coder:7b"

        buf = io.StringIO()
        with patch("ctx.bench.bench_model", return_value=ready_result), redirect_stdout(buf):
            code = cli.main(["--root", str(self.root), "model", "bench", "--json"])
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["ready"])
        self.assertEqual(parsed["passed"], 3)

        buf_text = io.StringIO()
        with patch("ctx.bench.bench_model", return_value=ready_result), redirect_stdout(buf_text):
            code = cli.main(["--root", str(self.root), "model", "bench", "--role", "build"])
        self.assertEqual(code, 0)
        text = buf_text.getvalue()
        self.assertIn("[PASS] json_action", text)
        self.assertIn("READY (3/3 passed)", text)

        not_ready = bench.bench_model(
            self.root, responder=_queue_responder(["bad", "bad", "bad"])
        )
        buf_fail = io.StringIO()
        with patch("ctx.bench.bench_model", return_value=not_ready), redirect_stdout(buf_fail):
            code = cli.main(["--root", str(self.root), "model", "bench"])
        self.assertEqual(code, 1)
        self.assertIn("NOT READY (0/3 passed)", buf_fail.getvalue())

    def test_ui_dispatch_model_bench(self) -> None:
        fake_result = bench.bench_model(
            self.root, responder=_queue_responder(_GOOD_REPLIES)
        )
        with patch("ctx.bench.bench_model", return_value=fake_result) as mocked:
            status, raw_body, _ctype = ui.dispatch(
                self.root, "POST", "/api/model/bench", {}, {"role": "review", "timeout": "45"},
                token_ok=True,
            )
        self.assertEqual(status, 200)
        body = json.loads(raw_body.decode("utf-8"))
        self.assertTrue(body["ok"])
        self.assertTrue(body["ready"])
        self.assertEqual(body["passed"], 3)
        mocked.assert_called_once_with(self.root, role="review", timeout=45)

    def test_model_bench_endpoint_is_admin_only(self) -> None:
        self.assertIn("/api/model/bench", ui.ADMIN_ONLY_PATHS)
        self.assertIsNotNone(ui.check_permission("viewer", "POST", "/api/model/bench"))
        self.assertIsNotNone(ui.check_permission("editor", "POST", "/api/model/bench"))
        self.assertIsNone(ui.check_permission("admin", "POST", "/api/model/bench"))

    def test_cockpit_html_exposes_model_bench_control_and_endpoint(self) -> None:
        html = ui.render_page()
        self.assertIn("data-model-bench", html)
        self.assertIn("model-bench-role", html)
        self.assertIn("model-bench-timeout", html)
        self.assertIn("/api/model/bench", html)


if __name__ == "__main__":
    unittest.main()
