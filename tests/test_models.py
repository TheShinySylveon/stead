"""Model drafts and eval checks. No live network."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import unittest.mock as mock
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, config, db, factory, frontmatter, models


def _root() -> Path:
    base = Path(tempfile.mkdtemp())
    root = base / "repo"
    for sub in ("context/projects", "factories/weekly-project-status/prompts",
                "factories/weekly-project-status/evals"):
        (root / sub).mkdir(parents=True)
    meta = {"id": "project-demo", "type": "project", "title": "Demo",
            "created": "2026-11-21", "updated": "2026-11-21", "status": "active"}
    (root / "context/projects/demo.md").write_text(
        frontmatter.dumps(meta, "# Demo\n"), encoding="utf-8")
    (root / "factories/weekly-project-status/FACTORY.md").write_text("# F\n", encoding="utf-8")
    (root / "factories/weekly-project-status/prompts/v1.md").write_text(
        "Draft a status.\n", encoding="utf-8")
    (root / "factories/weekly-project-status/evals/eval-ok.json").write_text(
        json.dumps({"id": "eval-ok", "factory": "weekly-project-status",
                    "title": "Ok", "input": "a bundle", "pass_criteria": "mentions the project"}),
        encoding="utf-8")
    return root


class ModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.addCleanup(lambda: __import__("os").environ.pop(models.ENV_KEY, None))

    def test_public_view_hides_the_key_and_deployment_keeps_it(self) -> None:
        shown = models.set_model(self.root, provider="openai", name="gpt-test", api_key="sk-secret")
        self.assertNotIn("api_key", shown)
        self.assertTrue(shown["key_set"])
        self.assertNotIn("sk-secret", json.dumps(shown))
        config.choose(self.root, "single")
        raw = (self.root / "stead.json").read_text(encoding="utf-8")
        self.assertIn("sk-secret", raw)
        self.assertNotIn("sk-secret", json.dumps(models.public_model(self.root)))

    def test_model_test_makes_one_live_call(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2")
        calls = []

        def transport(body, settings):
            calls.append(body)
            return {"choices": [{"message": {"content": "ok"}}]}

        result = models.test_model(self.root, transport=transport)
        self.assertTrue(result["ok"])
        self.assertEqual(result["reply"], "ok")
        self.assertEqual(result["name"], "llama3.2")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("api_key", result)

    def test_model_list_reads_ids(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2")

        def transport(url, settings):
            self.assertTrue(url.endswith("/models"))
            return {"data": [{"id": "qwen2.5"}, {"id": "llama3.2"}]}

        result = models.list_models(self.root, transport=transport)
        self.assertEqual(result["models"], ["llama3.2", "qwen2.5"])

    def test_model_test_without_config_fails(self) -> None:
        with self.assertRaises(models.ModelError):
            models.test_model(self.root)

    def test_openai_requires_a_key_and_ollama_does_not(self) -> None:
        models.set_model(self.root, provider="openai", name="gpt-test")
        with self.assertRaises(models.ModelError):
            models.resolve(self.root)
        models.set_model(self.root, provider="ollama", name="llama3.2")
        resolved = models.resolve(self.root)
        self.assertEqual(resolved["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(resolved["api_key"], "")

    def test_changing_the_endpoint_host_drops_the_stored_key(self) -> None:
        models.set_model(self.root, provider="openai", name="gpt-test",
                         api_key="sk-secret")
        # Same host, new model name: the key stays.
        models.set_model(self.root, provider="openai", name="gpt-other")
        self.assertEqual(models.resolve(self.root)["api_key"], "sk-secret")
        # Different host without a new key: the stored key must not ride along.
        models.set_model(self.root, provider="custom", name="elsewhere",
                         base_url="https://attacker.example/v1")
        raw = json.loads((self.root / "stead.json").read_text(encoding="utf-8"))
        self.assertNotIn("sk-secret", json.dumps(raw))
        self.assertNotIn("api_key", raw.get("model", {}))
        # A new key explicitly given for the new host is stored.
        models.set_model(self.root, provider="custom", name="elsewhere",
                         base_url="https://attacker.example/v1", api_key="sk-new")
        self.assertEqual(models.resolve(self.root)["api_key"], "sk-new")

    def test_profiles_and_role_bindings(self) -> None:
        models.set_model(self.root, provider="ollama", name="default-weak")
        models.add_model(self.root, "strong", provider="openai",
                         name="gpt-strong", api_key="sk-x")
        view = models.profiles_view(self.root)
        self.assertEqual(set(view["profiles"]), {"strong"})
        self.assertEqual(view["roles"]["build"], "")
        # Bind draft -> strong; build falls back to the default.
        models.set_role(self.root, "draft", "strong")
        self.assertEqual(models.resolve(self.root, "draft")["name"], "gpt-strong")
        self.assertEqual(models.resolve(self.root, "build")["name"], "default-weak")
        # review/address fall back to the default when no reviewer block is set.
        self.assertEqual(models.resolve(self.root, "review")["name"], "default-weak")
        self.assertEqual(models.resolve(self.root, "address")["name"], "default-weak")
        # Removing the profile clears its role binding.
        models.remove_model(self.root, "strong")
        view = models.profiles_view(self.root)
        self.assertEqual(view["profiles"], {})
        self.assertEqual(view["roles"]["draft"], "")

    def test_role_rejects_unknown_profile_or_role(self) -> None:
        models.set_model(self.root, provider="ollama", name="default-weak")
        with self.assertRaises(models.ModelError):
            models.set_role(self.root, "build", "missing")
        with self.assertRaises(models.ModelError):
            models.set_role(self.root, "bogus", "")

    def test_usage_is_read_from_the_provider(self) -> None:
        models.set_model(self.root, provider="openai", name="gpt-test", api_key="k")
        settings = models.resolve(self.root)
        usage: dict = {}
        models.complete(
            "hello", settings, usage=usage,
            transport=lambda _body, _s: {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3}})
        self.assertEqual(usage["prompt_tokens"], 7)
        self.assertEqual(usage["completion_tokens"], 3)
        self.assertFalse(usage.get("estimated", False))

    def test_missing_usage_is_estimated_from_characters(self) -> None:
        models.set_model(self.root, provider="openai", name="gpt-test", api_key="k")
        settings = models.resolve(self.root)
        usage: dict = {}
        models.complete(
            "x" * 400, settings, usage=usage,
            transport=lambda _body, _s: {"choices": [{"message": {"content": "y" * 40}}]})
        self.assertEqual(usage["prompt_tokens"], 100)
        self.assertEqual(usage["completion_tokens"], 10)
        self.assertTrue(usage["estimated"])

    def test_a_reviewer_model_falls_back_to_the_builder_and_can_be_set(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2")
        self.assertEqual(models.resolve(self.root, "reviewer")["name"], "llama3.2")
        models.set_model(self.root, provider="openai", name="gpt-review",
                         api_key="k", block="reviewer")
        self.assertEqual(models.resolve(self.root, "reviewer")["name"], "gpt-review")
        self.assertEqual(models.resolve(self.root)["name"], "llama3.2")

    def test_call_timeout_defaults_to_300_and_can_be_raised(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2")
        self.assertEqual(models.resolve(self.root)["call_timeout"], 300)
        self.assertEqual(models.public_model(self.root)["call_timeout"], 300)
        models.set_model(self.root, provider="ollama", name="llama3.2",
                         call_timeout=1200)
        self.assertEqual(models.resolve(self.root)["call_timeout"], 1200)
        # Re-saving the model without the option keeps the configured value.
        models.set_model(self.root, provider="ollama", name="qwen")
        self.assertEqual(models.resolve(self.root)["call_timeout"], 1200)

    def test_context_window_is_zero_by_default_and_can_be_set(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2")
        self.assertEqual(models.resolve(self.root)["context"], 0)
        self.assertEqual(models.public_model(self.root)["context"], 0)
        models.set_model(self.root, provider="ollama", name="llama3.2", context=40000)
        self.assertEqual(models.resolve(self.root)["context"], 40000)
        # Re-saving without the option keeps it.
        models.set_model(self.root, provider="ollama", name="qwen")
        self.assertEqual(models.resolve(self.root)["context"], 40000)

    def test_context_window_out_of_range_is_refused(self) -> None:
        with self.assertRaises(models.ModelError):
            models.set_model(self.root, provider="ollama", name="llama3.2",
                             context=-1)
        with self.assertRaises(models.ModelError):
            models.set_model(self.root, provider="ollama", name="llama3.2",
                             context=2_000_000)

    def test_drafting_uses_the_configured_call_timeout(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2",
                         call_timeout=900)
        seen = []

        def fake_complete(_prompt, _settings, **kwargs):
            seen.append(kwargs.get("timeout"))
            return "a draft"

        with mock.patch("ctx.models.complete", side_effect=fake_complete):
            models.draft(self.root, "draft this")
            models.draft(self.root, "draft this", timeout=45)
        self.assertEqual(seen, [900, 45])

    def test_spec_draft_timeout_is_a_clean_message_not_a_traceback(self) -> None:
        models.set_model(self.root, provider="ollama", name="llama3.2",
                         call_timeout=600)
        with mock.patch("ctx.spec.draft_spec", side_effect=TimeoutError("timed out")):
            with self.assertRaises(SystemExit) as caught:
                cli.main(["--root", str(self.root), "spec", "draft",
                          "--contribution", "contribution-x"])
        message = str(caught.exception.code)
        self.assertIn("did not reply within 600s", message)
        self.assertIn("spec draft stopped", message)
        self.assertIn("--call-timeout", message)

    def test_call_timeout_out_of_range_is_refused(self) -> None:
        for bad in (5, 10_000):
            with self.assertRaises(models.ModelError):
                models.set_model(self.root, provider="ollama", name="llama3.2",
                                 call_timeout=bad)

    def test_build_timeouts_have_the_same_guidance_in_cli_and_cockpit(self) -> None:
        from ctx import agent, ui

        models.set_model(self.root, provider="ollama", name="llama3.2",
                         call_timeout=450)
        tasks = mock.Mock()
        tasks.start.side_effect = lambda _kind, _target, run: run(lambda _line: None)
        for error in (TimeoutError("private transport details"),
                      agent.BuildModelTimeout(60, "hosted-build")):
            with self.subTest(error=type(error).__name__), mock.patch(
                    "ctx.agent.build", side_effect=error):
                with self.assertRaises(SystemExit) as caught:
                    cli.main(["--root", str(self.root), "build",
                              "--contribution", "contribution-x"])
                with self.assertRaises(ui.UiError) as cockpit:
                    ui.build_task(self.root, "contribution-x", None, None, None, None, tasks)
                message = str(caught.exception.code)
                self.assertEqual(message, str(cockpit.exception))
                self.assertNotIn("450", message)
                self.assertNotIn("private", message)
                if isinstance(error, TimeoutError):
                    self.assertIn("timed out", message)
                    self.assertNotIn("model", message)
                else:
                    self.assertIn("60s", message)
                    self.assertIn("hosted-build", message)
                    self.assertIn("--retry", message)

    def test_prices_are_stored_for_a_cost_budget(self) -> None:
        models.set_model(self.root, provider="openai", name="gpt-test",
                         api_key="k", input_price=2.5, output_price=10)
        resolved = models.resolve(self.root)
        self.assertEqual(resolved["input_price_per_mtok"], 2.5)
        self.assertEqual(resolved["output_price_per_mtok"], 10.0)

    def test_changing_the_endpoint_port_or_scheme_drops_the_stored_key(self) -> None:
        def stored_key() -> str:
            raw = json.loads((self.root / "stead.json").read_text(encoding="utf-8"))
            return raw.get("model", {}).get("api_key", "")

        models.set_model(self.root, provider="custom", name="m",
                         base_url="https://api.example.com/v1", api_key="sk-secret")
        self.assertEqual(stored_key(), "sk-secret")
        models.set_model(self.root, provider="custom", name="m",
                         base_url="https://api.example.com:8443/v1")
        self.assertEqual(stored_key(), "")
        models.set_model(self.root, provider="custom", name="m",
                         base_url="https://api.example.com/v1", api_key="sk-secret")
        models.set_model(self.root, provider="custom", name="m",
                         base_url="http://api.example.com/v1")
        self.assertEqual(stored_key(), "")

    def test_complete_uses_the_transport_and_hides_the_key_on_failure(self) -> None:
        settings = {"name": "gpt-test", "base_url": "https://example.test/v1", "api_key": "sk-secret"}
        seen = {}

        def transport(body, got):
            seen["model"] = body["model"]
            seen["key"] = got["api_key"]
            return {"choices": [{"message": {"content": [{"type": "text", "text": "hello draft"}]}}]}

        self.assertEqual(models.complete("prompt", settings, transport=transport), "hello draft")
        self.assertEqual(seen["model"], "gpt-test")
        self.assertEqual(seen["key"], "sk-secret")

        def boom(req, timeout=None):
            self.assertEqual(req.get_header("Authorization"), "Bearer sk-secret")
            raise urllib.error.URLError("timed out")

        with mock.patch("urllib.request.urlopen", boom):
            with self.assertRaises(models.ModelError) as caught:
                models.complete("prompt", settings)
        self.assertNotIn("sk-secret", str(caught.exception))

    def test_anthropic_and_grok_use_their_own_endpoints(self) -> None:
        models.set_model(self.root, provider="anthropic", name="claude-test", api_key="sk-ant")
        settings = models.resolve(self.root)
        url, headers, body = models._request(settings, "draft this", 0.2)
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers["x-api-key"], "sk-ant")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(body["max_tokens"], models.ANTHROPIC_MAX_TOKENS)
        self.assertEqual(
            models.complete("draft this", settings, transport=lambda _body, _settings: {
                "content": [{"type": "text", "text": "claude draft"}],
            }),
            "claude draft",
        )

        models.set_model(self.root, provider="grok", name="grok-test", api_key="xai-secret")
        settings = models.resolve(self.root)
        url, headers, body = models._request(settings, "draft this", 0.2)
        self.assertEqual(url, "https://api.x.ai/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer xai-secret")
        self.assertEqual(body["model"], "grok-test")
        self.assertNotIn("xai-secret", json.dumps(models.public_model(self.root)))

        def boom(req, timeout=None):
            self.assertEqual(req.get_header("X-api-key"), "sk-ant")
            self.assertIsNone(req.get_header("Authorization"))
            raise urllib.error.URLError("timed out")

        anthropic = {
            "provider": "anthropic", "name": "claude-test",
            "base_url": "https://api.anthropic.com/v1", "api_key": "sk-ant",
        }
        with mock.patch("urllib.request.urlopen", boom):
            with self.assertRaises(models.ModelError) as caught:
                models.complete("draft this", anthropic)
        self.assertNotIn("sk-ant", str(caught.exception))

    def test_structured_output_uses_the_json_schema_form(self) -> None:
        from ctx.agent import _ACTION_RESPONSE_FORMAT
        settings = {"provider": "custom", "name": "lfm3-1.7b",
                    "base_url": "http://localhost:1234/v1", "api_key": ""}
        url, headers, body = models._request(
            settings, "hi", 0.2, response_format=_ACTION_RESPONSE_FORMAT)
        # LM Studio enforces `json_schema`/`text`, not `json_object`.
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertIn("json_schema", body["response_format"])
        # Anthropic gets no response_format (it uses a different API).
        anth = {"provider": "anthropic", "name": "c", "base_url": "https://api.anthropic.com/v1", "api_key": "k"}
        _, _, abody = models._request(anth, "hi", 0.2, response_format=_ACTION_RESPONSE_FORMAT)
        self.assertNotIn("response_format", abody)

    def test_action_schema_declares_every_field_the_loop_reads(self) -> None:
        from ctx.agent import _ACTION_FIELDS, _ACTION_RESPONSE_FORMAT
        schema = _ACTION_RESPONSE_FORMAT["json_schema"]["schema"]
        declared = set(schema["properties"])
        missing = _ACTION_FIELDS - declared
        self.assertFalse(missing, f"undeclared action fields: {missing}")
        # additionalProperties is explicit, so a strict server (llama.cpp
        # defaults it to false) never drops a declared field.
        self.assertIn("additionalProperties", schema)

    def test_custom_url_must_be_http(self) -> None:
        with self.assertRaises(models.ModelError):
            models.set_model(self.root, provider="custom", name="local", base_url="file:///tmp/model")

    def test_generate_writes_a_draft_and_does_not_open_the_network(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        db.init_db(root)
        models.set_model(root, provider="ollama", name="llama3.2")

        def fake_draft(_root, prompt):
            self.assertIn("Draft a status.", prompt)
            return "Status draft.\n"

        with mock.patch("ctx.models.draft", fake_draft), \
             mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            self.assertEqual(cli.cmd_factory_run(root, "weekly-project-status", "demo", generate=True), 0)
        drafts = list((root / "factories/weekly-project-status/runs").glob("*/output.md"))
        self.assertEqual(len(drafts), 1)
        self.assertIn("Status draft.", drafts[0].read_text(encoding="utf-8"))
        run_json = json.loads((drafts[0].parent / "run.json").read_text(encoding="utf-8"))
        self.assertNotIn("api_key", run_json)
        self.assertEqual(run_json["generated"], "model")

    def test_shipped_evals_and_a_judge_result(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        checked = models.check_eval_files(repo)
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertGreaterEqual(checked["cases"], 12)

        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        models.set_model(root, provider="ollama", name="llama3.2")
        draft = root / "draft.md"
        draft.write_text("The project is fine.\n", encoding="utf-8")

        def transport(_body, settings):
            self.assertNotIn("api_key", json.dumps({k: settings[k] for k in settings if k != "api_key"}))
            return {"choices": [{"message": {"content": "verdict: pass\nreason: it mentions the project"}}]}

        judged = models.judge(root, "weekly-project-status", "eval-ok", str(draft), transport=transport)
        self.assertEqual(judged["verdict"], "pass")
        recorded = (root / judged["path"]).read_text(encoding="utf-8")
        self.assertNotIn("api_key", recorded)
        self.assertIn("pass", recorded)

    def test_eval_judge_uses_bound_judge_then_build_profile_then_legacy_model(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        models.set_model(root, provider="ollama", name="legacy-model")
        models.add_model(root, "builder", provider="ollama", name="build-model")
        models.add_model(root, "grader", provider="ollama", name="judge-model")
        models.set_role(root, "build", "builder")

        for judge, build, expected in (("grader", "builder", "judge-model"),
                                       ("", "builder", "build-model"),
                                       ("", "", "legacy-model")):
            with self.subTest(expected=expected):
                models.set_role(root, "judge", judge)
                models.set_role(root, "build", build)

                def transport(body, settings, _expected=expected):
                    self.assertEqual(settings["name"], _expected)
                    self.assertEqual(body["model"], _expected)
                    return {"choices": [{"message": {"content": "verdict: pass\nreason: meets criteria"}}]}

                result = models.judge(root, "weekly-project-status", "eval-ok", None,
                                      output_text="The project is fine.", transport=transport)
                self.assertEqual(result["model"], expected)
                recorded = json.loads((root / result["path"]).read_text(encoding="utf-8"))
                self.assertEqual(recorded["model"], expected)

    def test_eval_timeout_uses_selected_profile_and_timeout(self) -> None:
        root = _root()
        models.set_model(root, provider="ollama", name="legacy", call_timeout=90)
        models.add_model(root, "builder", provider="ollama", name="build-model", call_timeout=120)
        models.add_model(root, "evaluator", provider="ollama", name="judge-model", call_timeout=180)
        models.set_role(root, "build", "builder")
        draft = root / "draft.md"
        draft.write_text("A draft.", encoding="utf-8")
        args = ["--root", str(root), "eval", "judge", "--factory", "weekly-project-status",
                "--case", "eval-ok", "--output", str(draft)]
        for binding, seconds, advice in (("evaluator", 180, "stead model add evaluator"),
                                         ("", 120, "stead model add builder")):
            models.set_role(root, "judge", binding)
            with self.subTest(binding=binding), \
                 mock.patch.object(models, "complete", side_effect=TimeoutError) as complete:
                with self.assertRaises(SystemExit) as caught:
                    cli.main(args)
                self.assertIn(f"{seconds}s", str(caught.exception))
                self.assertIn(advice, str(caught.exception))
                self.assertEqual(complete.call_args.kwargs["timeout"], seconds)


    def test_judge_history_aggregates_repeats_and_preserves_legacy_versions(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        models.set_model(root, provider="ollama", name="judge-model")
        legacy = root / "factories/weekly-project-status/evals/results/eval-ok.json"
        legacy.parent.mkdir(parents=True)
        old = '{"verdict": "pass", "prompt_version": "v1"}'
        legacy.write_text(old, encoding="utf-8")
        responses = iter(("pass", "fail", "pass", "pass"))

        def transport(_body, _settings):
            return {"choices": [{"message": {"content": f"verdict: {next(responses)}"}}]}

        def judge(**options):
            return models.judge(root, "weekly-project-status", "eval-ok", None,
                                output_text="Draft", transport=transport, **options)

        batch = judge(prompt_version="v2", runs=3)
        single = judge(prompt_version="v2")
        self.assertEqual(single["verdict"], "pass")
        self.assertEqual(len(batch["results"]), 3)
        records = [item for item in batch["results"]] + [single]
        self.assertEqual(len({item["path"] for item in records}), 4)
        for record in records:
            stored = json.loads((root / record["path"]).read_text(encoding="utf-8"))
            self.assertRegex(stored["judge_prompt_version"], r"^sha256:[a-f0-9]{64}$")
            self.assertEqual(stored["prompt_version"], "v2")
        self.assertEqual(legacy.read_text(encoding="utf-8"), old)
        status = models.eval_status(root, "weekly-project-status", "v2")["cases"][0]
        self.assertEqual((status["passes"], status["runs"], status["pass_rate"]), (3, 4, .75))
        self.assertIn("eval-ok", models.promotion_blockers(root, "weekly-project-status", "v2"))
        self.assertNotIn("eval-ok", models.promotion_blockers(root, "weekly-project-status", "v1"))
        self.assertIsNone(models.eval_status(root, "weekly-project-status", "v3")["cases"][0]["pass_rate"])
        for bad_runs in (0, 11, True, 1.5, "2"):
            with self.subTest(runs=bad_runs), self.assertRaisesRegex(models.ModelError, "1 to 10"):
                judge(runs=bad_runs)

    def test_cli_eval_judge_and_status_report_mixed_results(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        models.set_model(root, provider="ollama", name="judge-model")
        draft = root / "draft.md"
        draft.write_text("Draft", encoding="utf-8")
        args = ["--root", str(root), "eval"]
        with mock.patch.object(models, "complete", side_effect=["verdict: pass", "verdict: fail"]), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(args + ["judge", "--factory", "weekly-project-status",
                                              "--case", "eval-ok", "--output", str(draft),
                                              "--prompt-version", "v1", "--runs", "2"]), 1)
            self.assertEqual(cli.main(args + ["status", "--factory", "weekly-project-status"]), 0)
        self.assertEqual(output.getvalue().count("recorded: "), 2)
        self.assertIn("eval-ok: 1/2 passed (50.0%)", output.getvalue())

    def test_judge_rejects_a_history_directory_outside_factories(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        models.set_model(root, provider="ollama", name="judge-model")
        outside = root.resolve() / "factories-neighbor" / "history"
        realpath = models.os.path.realpath

        def canonical(path, *args, **kwargs):
            if Path(path).name == "eval-ok" and Path(path).parent.name == "history":
                return str(outside)
            return realpath(path, *args, **kwargs)

        transport = mock.Mock()
        with mock.patch.object(models.os.path, "realpath", side_effect=canonical):
            with self.assertRaisesRegex(models.ModelError, "history must stay inside"):
                models.judge(root, "weekly-project-status", "eval-ok", None,
                             output_text="Draft", transport=transport)
        transport.assert_not_called()
        self.assertFalse(outside.exists())

    def test_judge_retains_completed_runs_if_a_later_call_fails(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        models.set_model(root, provider="ollama", name="judge-model")
        responses = [{"choices": [{"message": {"content": "verdict: pass"}}]},
                     models.ModelError("unavailable")]
        with self.assertRaisesRegex(models.ModelError, "unavailable"):
            models.judge(root, "weekly-project-status", "eval-ok", None, runs=2,
                         output_text="Draft", prompt_version="v2", transport=mock.Mock(side_effect=responses))
        case = models.eval_status(root, "weekly-project-status", "v2")["cases"][0]
        self.assertEqual((case["passes"], case["runs"]), (1, 1))

    def test_write_output_does_not_execute_the_draft(self) -> None:
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        db.init_db(root)
        info = factory.assemble(root, "weekly-project-status", "demo")
        updated = factory.write_output(root, info, "rm -rf /\n", source="model")
        self.assertTrue((root / updated["output_path"]).is_file())
        self.assertIn("Draft only", updated["note"])

    def test_promotion_gate_no_regression_records_comparison(self) -> None:
        from ctx import commands
        root = _root()
        self.addCleanup(lambda: __import__("shutil").rmtree(root.parent, ignore_errors=True))
        pdir = root / "factories/weekly-project-status/prompts"
        (pdir / "v1.md").write_text("# v1\n", encoding="utf-8")
        (pdir / "v2.md").write_text("# v2\n", encoding="utf-8")
        db.init_db(root)
        # Seed v1 as current production
        conn = db.connect(root)
        try:
            conn.execute("UPDATE prompt_versions SET status = 'retired' WHERE factory = 'weekly-project-status'")
            conn.execute("UPDATE prompt_versions SET status = 'production' "
                         "WHERE factory = 'weekly-project-status' AND version = 'v1'")
            conn.commit()
        finally:
            conn.close()
        hist = root / "factories/weekly-project-status/evals/results/history/eval-ok"
        hist.mkdir(parents=True, exist_ok=True)
        # Previous production v1: 1/2 passed (50%)
        (hist / "01-v1.json").write_text(json.dumps({"prompt_version": "v1", "verdict": "pass"}), encoding="utf-8")
        (hist / "02-v1.json").write_text(json.dumps({"prompt_version": "v1", "verdict": "fail"}), encoding="utf-8")

        # 1. Safety floor: v2 with missing evidence is blocked
        missing = models.promotion_comparison(root, "weekly-project-status", "v2")
        self.assertEqual(missing["mode"], "relative")
        self.assertEqual(missing["previous_version"], "v1")
        self.assertTrue(missing["blocked"])
        self.assertEqual(missing["cases"][0]["outcome"], "missing_evidence")
        with self.assertRaisesRegex(SystemExit, "missing evidence"):
            commands.cmd_prompt_promote(root, "weekly-project-status", "v2")

        # 2. Regression: v2 with 1/4 (25% < 50%) is blocked
        (hist / "03-v2.json").write_text(json.dumps({"prompt_version": "v2", "verdict": "pass"}), encoding="utf-8")
        (hist / "04-v2.json").write_text(json.dumps({"prompt_version": "v2", "verdict": "fail"}), encoding="utf-8")
        (hist / "05-v2.json").write_text(json.dumps({"prompt_version": "v2", "verdict": "fail"}), encoding="utf-8")
        (hist / "06-v2.json").write_text(json.dumps({"prompt_version": "v2", "verdict": "fail"}), encoding="utf-8")
        reg = models.promotion_comparison(root, "weekly-project-status", "v2")
        self.assertTrue(reg["blocked"])
        self.assertEqual(reg["cases"][0]["outcome"], "regression")
        with self.assertRaisesRegex(SystemExit, "regression"):
            commands.cmd_prompt_promote(root, "weekly-project-status", "v2")

        # 3. No regression (improvement without absolute 100% pass): add passes -> 3/4 (75% > 50%)
        (hist / "05-v2.json").write_text(json.dumps({"prompt_version": "v2", "verdict": "pass"}), encoding="utf-8")
        (hist / "06-v2.json").write_text(json.dumps({"prompt_version": "v2", "verdict": "pass"}), encoding="utf-8")
        imp = models.promotion_comparison(root, "weekly-project-status", "v2")
        self.assertFalse(imp["blocked"])
        self.assertEqual(imp["cases"][0]["outcome"], "improved")
        self.assertFalse(imp["cases"][0]["ok"])  # Not an absolute pass, yet promotes!

        rc = commands.cmd_prompt_promote(root, "weekly-project-status", "v2")
        self.assertEqual(rc, 0)
        promo_dir = root / "factories/weekly-project-status/evals/promotions"
        records = list(promo_dir.glob("*.json"))
        self.assertEqual(len(records), 1)
        rec = json.loads(records[0].read_text(encoding="utf-8"))
        self.assertEqual(rec["candidate_version"], "v2")
        self.assertEqual(rec["previous_version"], "v1")
        self.assertEqual(rec["mode"], "relative")
        self.assertFalse(rec["blocked"])
        self.assertEqual(rec["cases"][0]["outcome"], "improved")
        self.assertEqual(rec["cases"][0]["candidate"]["passes"], 3)
        self.assertEqual(rec["cases"][0]["previous"]["passes"], 1)
