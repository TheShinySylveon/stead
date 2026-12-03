"""Tests for Slice 28A: Gemini/LM Studio presets, multi-turn prompt caching,
cached_tokens spend accounting, and batched read-only agent turns."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
import unittest.mock
from datetime import UTC, datetime
from pathlib import Path

from ctx import agent, db, frontmatter, models, spec as spec_approval, spend


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


class ProvidersPresetTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_gemini_and_lmstudio_presets_and_labels(self) -> None:
        self.assertEqual(
            models.PROVIDERS["gemini"],
            "https://generativelanguage.googleapis.com/v1beta/openai",
        )
        self.assertEqual(models.PROVIDER_LABELS["gemini"], "Google Gemini")
        self.assertEqual(models.PROVIDERS["lmstudio"], "http://127.0.0.1:1234/v1")
        self.assertEqual(models.PROVIDER_LABELS["lmstudio"], "LM Studio, this computer")

    def test_lmstudio_does_not_need_api_key_and_gemini_does(self) -> None:
        models.set_model(self.root, provider="lmstudio", name="qwen2.5-coder")
        resolved = models.resolve(self.root)
        self.assertEqual(resolved["base_url"], "http://127.0.0.1:1234/v1")
        self.assertEqual(resolved["api_key"], "")
        self.assertFalse(
            models._needs_key({"provider": "lmstudio", "base_url": "http://192.168.1.5:1234/v1"})
        )

        models.set_model(self.root, provider="gemini", name="gemini-2.5-pro")
        with self.assertRaises(models.ModelError):
            models.resolve(self.root)

        models.set_model(self.root, provider="gemini", name="gemini-2.5-pro", api_key="gem-key")
        gem = models.resolve(self.root)
        url, headers, body = models._request(gem, "hello", 0.1)
        self.assertEqual(
            url,
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        self.assertEqual(headers["Authorization"], "Bearer gem-key")
        self.assertEqual(body["model"], "gemini-2.5-pro")


class MultiTurnCachingAndUsageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_anthropic_multiturn_rolling_cache_control_breakpoints(self) -> None:
        settings = {
            "provider": "anthropic",
            "name": "claude-sonnet-4-5",
            "base_url": "https://api.anthropic.com/v1",
            "api_key": "sk-ant-test",
            "max_tokens": 4096,
            "prompt_caching": True,
        }
        orig_msgs = [
            {"role": "user", "content": "Begin with your plan action."},
            {"role": "assistant", "content": '{"action":"plan","summary":"Add flag"}'},
            {"role": "user", "content": "Plan recorded."},
            {"role": "assistant", "content": '{"action":"read","path":"app.py"}'},
            {"role": "user", "content": "read app.py:\nprint('hi')"},
        ]
        url, headers, body = models._request(
            settings,
            "ignored-when-messages-present",
            0.0,
            system="Stable system prompt",
            messages=orig_msgs,
        )
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers.get("anthropic-beta"), "prompt-caching-2024-07-31")
        self.assertEqual(
            body["system"],
            [{"type": "text", "text": "Stable system prompt", "cache_control": {"type": "ephemeral"}}],
        )
        self.assertEqual(len(body["messages"]), 5)
        # Second-to-last message gets the rolling ephemeral cache breakpoint.
        self.assertEqual(
            body["messages"][-2],
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "text",
                        "text": '{"action":"read","path":"app.py"}',
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
            },
        )
        # Other turns remain plain strings and caller list is not mutated.
        self.assertIsInstance(body["messages"][0]["content"], str)
        self.assertIsInstance(body["messages"][-1]["content"], str)
        self.assertIsInstance(orig_msgs[-2]["content"], str)

    def test_anthropic_multiturn_single_message_and_disabled_caching(self) -> None:
        settings = {
            "provider": "anthropic",
            "name": "claude-sonnet-4-5",
            "base_url": "https://api.anthropic.com/v1",
            "api_key": "sk-ant-test",
            "prompt_caching": True,
        }
        _, _, body1 = models._request(
            settings,
            "",
            0.0,
            system="System",
            messages=[{"role": "user", "content": "Turn 1"}],
        )
        self.assertEqual(body1["messages"], [{"role": "user", "content": "Turn 1"}])
        self.assertIsInstance(body1["system"], list)

        settings_no_cache = {**settings, "prompt_caching": False}
        _, headers_nc, body_nc = models._request(
            settings_no_cache,
            "",
            0.0,
            system="System",
            messages=[
                {"role": "user", "content": "Turn 1"},
                {"role": "assistant", "content": "Reply 1"},
                {"role": "user", "content": "Turn 2"},
            ],
        )
        self.assertNotIn("anthropic-beta", headers_nc)
        self.assertEqual(body_nc["system"], "System")
        self.assertEqual(body_nc["messages"][-2]["content"], "Reply 1")

    def test_openai_compatible_multiturn_prepends_system_message(self) -> None:
        settings = {
            "provider": "gemini",
            "name": "gemini-2.5-pro",
            "base_url": models.PROVIDERS["gemini"],
            "api_key": "gem-k",
        }
        msgs = [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
        ]
        _, _, body = models._request(settings, "", 0.2, system="Sys prompt", messages=msgs)
        self.assertEqual(
            body["messages"],
            [
                {"role": "system", "content": "Sys prompt"},
                {"role": "user", "content": "u1"},
                {"role": "assistant", "content": "a1"},
                {"role": "user", "content": "u2"},
            ],
        )

    def test_cached_tokens_extraction_and_90pct_spend_discount(self) -> None:
        # Anthropic cache_read_input_tokens
        u_anth: dict = {}
        models._add_usage(
            u_anth,
            {"usage": {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 800}},
            "p",
            "r",
        )
        self.assertEqual(u_anth["prompt_tokens"], 1000)
        self.assertEqual(u_anth["completion_tokens"], 200)
        self.assertEqual(u_anth["cached_tokens"], 800)

        # OpenAI / Gemini prompt_tokens_details.cached_tokens
        u_oai: dict = {}
        models._add_usage(
            u_oai,
            {
                "usage": {
                    "prompt_tokens": 2000,
                    "completion_tokens": 100,
                    "prompt_tokens_details": {"cached_tokens": 1500},
                }
            },
            "p",
            "r",
        )
        self.assertEqual(u_oai["prompt_tokens"], 2000)
        self.assertEqual(u_oai["completion_tokens"], 100)
        self.assertEqual(u_oai["cached_tokens"], 1500)

        # Spend math: 90% discount on cached tokens
        pricing = {"input_price_per_mtok": 10.0, "output_price_per_mtok": 20.0}
        # 1M prompt tokens (800k cached at $1/M + 200k uncached at $10/M) + 0 completion
        # = 0.8 + 2.0 = $2.80 (vs $10.00 uncached)
        self.assertAlmostEqual(
            spend.compute_cost_usd(1_000_000, 0, pricing, cached_tokens=800_000),
            2.8,
            places=6,
        )
        # Clamping when cached_tokens > prompt_tokens: never negative, 100% at 0.1x
        self.assertAlmostEqual(
            spend.compute_cost_usd(500_000, 0, pricing, cached_tokens=999_999),
            0.5,
            places=6,
        )
        # Provider-reported cost still takes precedence
        self.assertAlmostEqual(
            spend.compute_cost_usd(1_000_000, 0, pricing, provider_cost_usd=1.23, cached_tokens=800_000),
            1.23,
            places=6,
        )

    def test_complete_records_cached_tokens_and_discounted_spend(self) -> None:
        models.set_model(
            self.root,
            provider="anthropic",
            name="claude-sonnet-4-5",
            api_key="sk-ant",
            input_price=10.0,
            output_price=20.0,
            prompt_caching=True,
        )
        settings = models.resolve(self.root)
        usage: dict = {}
        reply = models.complete(
            "hello",
            settings,
            usage=usage,
            transport=lambda _body, _s: {
                "content": [{"type": "text", "text": "ok"}],
                "usage": {
                    "input_tokens": 1_000_000,
                    "output_tokens": 100_000,
                    "cache_read_input_tokens": 800_000,
                },
            },
        )
        self.assertEqual(reply, "ok")
        self.assertEqual(usage["cached_tokens"], 800_000)
        summary = spend.summarize_spend(self.root, now=datetime.now(UTC))
        self.assertEqual(summary["cached_tokens"], 800_000)
        # 200k*10/1M ($2.00) + 800k*1/1M ($0.80) + 100k*20/1M ($2.00) = $4.80
        self.assertAlmostEqual(summary["total_usd"], 4.8, places=4)


class AgentEnginePhase28ATest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.code = self.root / "code"
        for folder in ("context/repos", "context/contributions", "context/documents"):
            (self.root / folder).mkdir(parents=True)
        self.code.mkdir()
        _git(self.code, "init", "-b", "main")
        _git(self.code, "config", "user.email", "test@example.com")
        _git(self.code, "config", "user.name", "Test")
        (self.code / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (self.code / "util.py").write_text("VALUE = 42\n", encoding="utf-8")
        _git(self.code, "add", "-A")
        _git(self.code, "commit", "-m", "start")
        repo = {
            "id": "repo-me-app",
            "type": "repo",
            "title": "App",
            "created": "2026-11-21",
            "updated": "2026-11-21",
            "status": "active",
            "kind": "own",
            "default_branch": "main",
            "code_path": str(self.code),
            "reach": "draft-pr",
            "trigger": "on-demand",
            "require_tests": "false",
        }
        (self.root / "context/repos/app.md").write_text(
            frontmatter.dumps(repo, "# App\n"), encoding="utf-8"
        )
        (self.root / "context/documents/note-1.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-note-1",
                    "type": "document",
                    "title": "Architecture Note",
                    "created": "2026-11-21",
                    "updated": "2026-11-21",
                    "status": "active",
                    "repo": "repo-me-app",
                    "visibility": "public",
                },
                "Greeting uses argparse.\n",
            ),
            encoding="utf-8",
        )
        body = (
            "The greeting script should accept a --name option so a caller can "
            "address a specific person without editing the source. The default "
            "output must stay the same when the flag is absent, and the new path "
            "should be covered cleanly.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] the greeting uses the flag\n"
        )
        spec = {
            "id": "contribution-me-app-issue-42",
            "type": "contribution",
            "title": "Add a name flag",
            "created": "2026-11-21",
            "updated": "2026-11-21",
            "repo": "repo-me-app",
            "kind": "issue",
            "number": 42,
            "role": "author",
            "state": "open",
            "ci": "none",
            "review": "none",
            "method": "builtin",
            "visibility": "public",
            "tags": ["feature-spec"],
        }
        (self.root / "context/contributions/issue-42.md").write_text(
            frontmatter.dumps(spec, body), encoding="utf-8"
        )
        db.init_db(self.root)
        spec_approval.approve(self.root, "contribution-me-app-issue-42")

    def test_default_responder_uses_rolling_multiturn_messages_and_cached_spend(self) -> None:
        models.set_model(
            self.root,
            provider="anthropic",
            name="claude-sonnet-4-5",
            api_key="sk-ant-test",
            input_price=10.0,
            output_price=20.0,
            prompt_caching=True,
        )
        seen_bodies: list[dict] = []
        script = [
            (
                {"action": "plan", "summary": "Read app.py and update greeting."},
                {"input_tokens": 100_000, "output_tokens": 10_000, "cache_read_input_tokens": 0},
            ),
            (
                {"action": "read", "path": "app.py"},
                {"input_tokens": 100_000, "output_tokens": 10_000, "cache_read_input_tokens": 80_000},
            ),
            (
                {"action": "write", "path": "app.py", "content": "print('hello')\n"},
                {"input_tokens": 100_000, "output_tokens": 10_000, "cache_read_input_tokens": 90_000},
            ),
            (
                {"action": "finish", "summary": "Done."},
                {"input_tokens": 100_000, "output_tokens": 10_000, "cache_read_input_tokens": 90_000},
            ),
        ]

        def fake_post(_url, body, _headers, _key, _timeout):
            seen_bodies.append(json.loads(json.dumps(body)))
            reply_obj, usage_obj = script.pop(0)
            return {
                "content": [{"type": "text", "text": json.dumps(reply_obj)}],
                "usage": usage_obj,
            }

        with unittest.mock.patch("ctx.models._post", side_effect=fake_post):
            result = agent.build(self.root, "contribution-me-app-issue-42")

        self.assertTrue(result["ok"])
        self.assertEqual(len(seen_bodies), 4)
        # Step 1: 1 user message; Step 2: 3 msgs; Step 3: 5 msgs; Step 4: 7 msgs
        self.assertEqual([len(b["messages"]) for b in seen_bodies], [1, 3, 5, 7])
        # Strict user/assistant alternation on final turn
        self.assertEqual(
            [m["role"] for m in seen_bodies[-1]["messages"]],
            ["user", "assistant", "user", "assistant", "user", "assistant", "user"],
        )
        # Rolling cache_control breakpoint on messages[-2] for steps >= 2
        for body in seen_bodies[1:]:
            self.assertIsInstance(body["system"], list)
            self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
            bp_content = body["messages"][-2]["content"]
            self.assertIsInstance(bp_content, list)
            self.assertEqual(bp_content[0]["cache_control"], {"type": "ephemeral"})
        # Verify cached_tokens discount applied in agent cost accounting:
        # Step 1: 100k*10/1M + 10k*20/1M = 1.00 + 0.20 = 1.20
        # Step 2: (20k*10 + 80k*1)/1M + 0.20 = 0.28 + 0.20 = 0.48
        # Step 3: (10k*10 + 90k*1)/1M + 0.20 = 0.19 + 0.20 = 0.39
        # Step 4: (10k*10 + 90k*1)/1M + 0.20 = 0.19 + 0.20 = 0.39
        # Total = 2.46 (vs 4.80 without cache discount)
        self.assertEqual(result["cached_tokens"], 260_000)
        self.assertAlmostEqual(result["cost_usd"], 2.46, places=4)
        summary = spend.summarize_spend(self.root)
        self.assertEqual(summary["cached_tokens"], 260_000)
        self.assertAlmostEqual(summary["total_usd"], 2.46, places=4)

    def test_batched_readonly_actions_execute_in_one_step(self) -> None:
        prompts: list[str] = []
        replies = [
            {"action": "plan", "summary": "Inspect repo and context in one batch, then edit."},
            {
                "actions": [
                    {"action": "list", "path": "."},
                    {"action": "read", "path": "app.py"},
                    {"action": "read", "path": "util.py"},
                    {"action": "search", "query": "VALUE"},
                    {"action": "context_search", "query": "argparse"},
                    {"action": "context_read", "id": "document-note-1"},
                ]
            },
            {"action": "write", "path": "app.py", "content": "print('batched')\n"},
            {"action": "finish", "summary": "Updated app.py."},
        ]

        def responder(prompt: str) -> str:
            prompts.append(prompt)
            return json.dumps(replies.pop(0))

        result = agent.build(self.root, "contribution-me-app-issue-42", responder=responder)
        self.assertTrue(result["ok"])
        self.assertEqual(len(prompts), 4)
        # All 6 batched read-only outputs should appear in the very next prompt (prompts[2])
        after_batch = prompts[2]
        self.assertIn("list .:", after_batch)
        self.assertIn("read app.py:", after_batch)
        self.assertIn("read util.py:", after_batch)
        self.assertIn("VALUE = 42", after_batch)
        self.assertIn("context_search 'argparse':", after_batch)
        self.assertIn("Architecture Note", after_batch)
        # 1 plan + 6 batched reads + 1 write = 8 recorded actions (finish isn't appended)
        self.assertEqual(result["steps"], 8)

    def test_batched_rejects_empty_oversized_and_mixed_batches(self) -> None:
        prompts: list[str] = []
        replies = [
            {"action": "plan", "summary": "Test batch rejections."},
            {"actions": []},
            {"actions": [{"action": "read", "path": "app.py"}] * 7},
            {
                "actions": [
                    {"action": "read", "path": "app.py"},
                    {"action": "write", "path": "app.py", "content": "should not run\n"},
                ]
            },
            {"action": "write", "path": "app.py", "content": "print('clean')\n"},
            {"action": "finish", "summary": "Done."},
        ]

        def responder(prompt: str) -> str:
            prompts.append(prompt)
            return json.dumps(replies.pop(0))

        result = agent.build(self.root, "contribution-me-app-issue-42", responder=responder)
        self.assertTrue(result["ok"])
        self.assertIn('Empty {"actions": []} batch', prompts[2])
        self.assertIn("max 6", prompts[3])
        self.assertIn("Only read-only actions", prompts[4])
        # The rejected mixed batch must NOT have executed the read or the write
        self.assertNotIn("read app.py:", prompts[4])
        self.assertEqual(
            _git(self.code, "show", "stead/42-add-a-name-flag:app.py"),
            "print('clean')\n",
        )


if __name__ == "__main__":
    unittest.main()
