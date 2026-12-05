"""Phase 28B tests: streaming CLI executor telemetry, MCP config injection, and steer parity."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import db, executor, frontmatter, isolation, steer


def _make_root_with_contribution(tmp: Path, contrib_id: str = "contrib-28b") -> Path:
    root = tmp / "ctx"
    (root / "context" / "contributions").mkdir(parents=True)
    (root / "context" / "repos").mkdir(parents=True)
    db.init_db(root)
    contrib = {
        "id": contrib_id,
        "type": "contribution",
        "title": "Phase 28B executor parity",
        "created": "2026-12-03",
        "updated": "2026-12-03",
        "repo": "repo-demo",
        "kind": "issue",
        "number": 28,
        "role": "author",
        "state": "open",
    }
    (root / "context" / "contributions" / f"{contrib_id}.md").write_text(
        frontmatter.dumps(contrib, "Test spec body.\n"),
        encoding="utf-8",
    )
    return root


class ExecutorStreamParsingTests(unittest.TestCase):
    def test_non_json_and_unrecognized_json_return_none(self) -> None:
        for line in (
            "",
            "   ",
            "plain log output from pytest",
            "{not valid json",
            "[1, 2, 3]",
            '"just a string"',
            '{"unrelated": "value"}',
        ):
            self.assertIsNone(executor.parse_executor_stream_line(line), msg=line)

    def test_claude_code_event_shapes(self) -> None:
        sys_ev = executor.parse_executor_stream_line(
            json.dumps({"type": "system", "subtype": "init", "model": "claude-sonnet-4-5"})
        )
        self.assertIsNotNone(sys_ev)
        self.assertEqual(sys_ev["kind"], "message")
        self.assertIn("init", sys_ev["summary"])
        self.assertIn("claude-sonnet-4-5", sys_ev["summary"])

        tool_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Edit", "input": {"file_path": "src/app.py"}},
                    ],
                    "usage": {"input_tokens": 500, "cache_read_input_tokens": 120, "output_tokens": 40},
                },
            })
        )
        self.assertIsNotNone(tool_ev)
        self.assertEqual(tool_ev["kind"], "tool")
        self.assertIn("Edit", tool_ev["summary"])
        self.assertIn("src/app.py", tool_ev["summary"])
        self.assertEqual(tool_ev["prompt_tokens"], 500)
        self.assertEqual(tool_ev["cached_tokens"], 120)
        self.assertEqual(tool_ev["completion_tokens"], 40)

        user_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "user",
                "message": {
                    "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True}],
                },
            })
        )
        self.assertIsNotNone(user_ev)
        self.assertEqual(user_ev["kind"], "tool")
        self.assertIn("error", user_ev["summary"])

        res_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "result",
                "subtype": "success",
                "total_cost_usd": 0.0425,
                "usage": {"input_tokens": 1200, "cache_read_input_tokens": 300, "output_tokens": 450},
                "result": "Updated app.py",
            })
        )
        self.assertIsNotNone(res_ev)
        self.assertEqual(res_ev["kind"], "result")
        self.assertEqual(res_ev["prompt_tokens"], 1200)
        self.assertEqual(res_ev["cached_tokens"], 300)
        self.assertEqual(res_ev["completion_tokens"], 450)
        self.assertAlmostEqual(res_ev["cost_usd"], 0.0425)

    def test_codex_event_shapes(self) -> None:
        cmd_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "item.completed",
                "item": {"type": "command_execution", "command": "python -m unittest"},
            })
        )
        self.assertIsNotNone(cmd_ev)
        self.assertEqual(cmd_ev["kind"], "tool")
        self.assertIn("python -m unittest", cmd_ev["summary"])

        file_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "item.completed",
                "item": {"type": "file_change", "changes": [{"path": "ctx/executor.py"}]},
            })
        )
        self.assertIsNotNone(file_ev)
        self.assertEqual(file_ev["kind"], "tool")
        self.assertIn("ctx/executor.py", file_ev["summary"])

        msg_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "item.completed",
                "item": {"type": "agent_message", "text": "All tests pass now."},
            })
        )
        self.assertIsNotNone(msg_ev)
        self.assertEqual(msg_ev["kind"], "message")
        self.assertIn("All tests pass", msg_ev["summary"])

        turn_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "turn.completed",
                "usage": {"input_tokens": 2000, "cached_input_tokens": 500, "output_tokens": 300},
            })
        )
        self.assertIsNotNone(turn_ev)
        self.assertEqual(turn_ev["kind"], "result")
        self.assertEqual(turn_ev["prompt_tokens"], 2000)
        self.assertEqual(turn_ev["cached_tokens"], 500)
        self.assertEqual(turn_ev["completion_tokens"], 300)
        self.assertIsNone(turn_ev["cost_usd"])

    def test_gemini_cli_and_generic_telemetry_shapes(self) -> None:
        tool_ev = executor.parse_executor_stream_line(
            json.dumps({
                "type": "tool_use",
                "tool_name": "replace",
                "parameters": {"file_path": "app.py"},
            })
        )
        self.assertIsNotNone(tool_ev)
        self.assertEqual(tool_ev["kind"], "tool")
        self.assertIn("replace", tool_ev["summary"])
        self.assertIn("app.py", tool_ev["summary"])

        res_flat = executor.parse_executor_stream_line(
            json.dumps({
                "type": "result",
                "status": "success",
                "stats": {"input_tokens": 900, "cached": 150, "output_tokens": 250, "cost_usd": 0.015},
            })
        )
        self.assertIsNotNone(res_flat)
        self.assertEqual(res_flat["kind"], "result")
        self.assertEqual(res_flat["prompt_tokens"], 900)
        self.assertEqual(res_flat["cached_tokens"], 150)
        self.assertEqual(res_flat["completion_tokens"], 250)
        self.assertAlmostEqual(res_flat["cost_usd"], 0.015)

        res_nested = executor.parse_executor_stream_line(
            json.dumps({
                "type": "result",
                "status": "success",
                "stats": {
                    "models": {
                        "gemini-2.5-pro": {"tokens": {"prompt": 400, "cached": 50, "candidates": 100}},
                        "gemini-2.5-flash": {"tokens": {"prompt": 200, "cached": 25, "candidates": 60}},
                    }
                },
            })
        )
        self.assertIsNotNone(res_nested)
        self.assertEqual(res_nested["prompt_tokens"], 600)
        self.assertEqual(res_nested["cached_tokens"], 75)
        self.assertEqual(res_nested["completion_tokens"], 160)

        generic = executor.parse_executor_stream_line(
            json.dumps({
                "usage": {
                    "prompt_tokens": 300,
                    "completion_tokens": 80,
                    "prompt_tokens_details": {"cached_tokens": 90},
                    "cost": 0.004,
                }
            })
        )
        self.assertIsNotNone(generic)
        self.assertEqual(generic["kind"], "result")
        self.assertEqual(generic["prompt_tokens"], 300)
        self.assertEqual(generic["cached_tokens"], 90)
        self.assertEqual(generic["completion_tokens"], 80)
        self.assertAlmostEqual(generic["cost_usd"], 0.004)


class ExecutorTelemetryAggregationTests(unittest.TestCase):
    def test_claude_stream_prefers_result_usage_without_double_counting(self) -> None:
        raw = "\n".join([
            "non-json banner line",
            json.dumps({
                "type": "assistant",
                "message": {
                    "content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "a.py"}}],
                    "usage": {"input_tokens": 500, "cache_read_input_tokens": 100, "output_tokens": 80},
                },
            }),
            json.dumps({
                "type": "assistant",
                "message": {
                    "content": [{"type": "text", "text": "Finished edits."}],
                    "usage": {"input_tokens": 700, "cache_read_input_tokens": 200, "output_tokens": 120},
                },
            }),
            json.dumps({
                "type": "result",
                "subtype": "success",
                "total_cost_usd": 0.031,
                "usage": {"input_tokens": 1200, "cache_read_input_tokens": 300, "output_tokens": 200},
            }),
        ])
        tel = executor.extract_executor_telemetry(raw)
        self.assertEqual(tel["prompt_tokens"], 1200)
        self.assertEqual(tel["cached_tokens"], 300)
        self.assertEqual(tel["completion_tokens"], 200)
        self.assertAlmostEqual(tel["cost_usd"], 0.031)
        self.assertTrue(tel["provider_reported"])
        self.assertEqual(len(tel["events"]), 3)

    def test_codex_multi_turn_sums_result_events(self) -> None:
        raw = "\n".join([
            json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}}),
            json.dumps({
                "type": "turn.completed",
                "usage": {"input_tokens": 1000, "cached_input_tokens": 400, "output_tokens": 100},
            }),
            json.dumps({
                "type": "turn.completed",
                "usage": {"input_tokens": 1500, "cached_input_tokens": 900, "output_tokens": 150},
            }),
        ])
        tel = executor.extract_executor_telemetry(raw)
        self.assertEqual(tel["prompt_tokens"], 2500)
        self.assertEqual(tel["cached_tokens"], 1300)
        self.assertEqual(tel["completion_tokens"], 250)
        self.assertIsNone(tel["cost_usd"])
        self.assertTrue(tel["provider_reported"])

    def test_plain_output_reports_not_provider_reported(self) -> None:
        tel = executor.extract_executor_telemetry("hello world\nall done\n")
        self.assertEqual(tel["prompt_tokens"], 0)
        self.assertEqual(tel["cached_tokens"], 0)
        self.assertEqual(tel["completion_tokens"], 0)
        self.assertIsNone(tel["cost_usd"])
        self.assertFalse(tel["provider_reported"])
        self.assertEqual(tel["events"], [])

    def test_fallback_to_assistant_usage_when_no_result_event(self) -> None:
        raw = "\n".join([
            json.dumps({
                "type": "assistant",
                "message": {
                    "content": [{"type": "text", "text": "Step 1"}],
                    "usage": {"input_tokens": 400, "cache_read_input_tokens": 50, "output_tokens": 60},
                },
            }),
            json.dumps({
                "type": "assistant",
                "message": {
                    "content": [{"type": "text", "text": "Step 2"}],
                    "usage": {"input_tokens": 300, "cache_read_input_tokens": 25, "output_tokens": 40},
                },
            }),
        ])
        tel = executor.extract_executor_telemetry(raw)
        self.assertEqual(tel["prompt_tokens"], 700)
        self.assertEqual(tel["cached_tokens"], 75)
        self.assertEqual(tel["completion_tokens"], 100)
        self.assertIsNone(tel["cost_usd"])
        self.assertTrue(tel["provider_reported"])
        self.assertEqual(tel["events"], ["Step 1", "Step 2"])


class McpConfigLifecycleTests(unittest.TestCase):
    def test_write_temp_mcp_config_mode_payload_and_public_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "code"
            root = Path(tmp) / "root"
            code.mkdir()
            root.mkdir()
            path = executor.write_temp_mcp_config(code, root)
            self.assertEqual(path.name, executor.MCP_CONFIG_FILENAME)
            self.assertTrue(path.is_file())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            payload = json.loads(path.read_text(encoding="utf-8"))
            stead_cfg = payload["mcpServers"]["stead"]
            self.assertEqual(stead_cfg["command"], sys.executable)
            self.assertEqual(
                stead_cfg["args"],
                ["-m", "stead", "--root", str(root.resolve()), "mcp"],
            )

            path.unlink()
            pub_path = executor.write_temp_mcp_config(code, root, public_only=True)
            pub_payload = json.loads(pub_path.read_text(encoding="utf-8"))
            self.assertEqual(
                pub_payload["mcpServers"]["stead"]["args"],
                ["-m", "stead", "--root", str(root.resolve()), "mcp", "--public-only"],
            )

    def test_write_temp_mcp_config_refuses_existing_file_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "code"
            root = Path(tmp) / "root"
            outside = Path(tmp) / "outside.json"
            code.mkdir()
            root.mkdir()
            outside.write_text("do not overwrite\n", encoding="utf-8")

            # Pre-existing regular file refused.
            mcp_file = code / executor.MCP_CONFIG_FILENAME
            mcp_file.write_text("existing\n", encoding="utf-8")
            with self.assertRaises(executor.ExecutorError):
                executor.write_temp_mcp_config(code, root)
            self.assertEqual(mcp_file.read_text(encoding="utf-8"), "existing\n")
            mcp_file.unlink()

            # Live symlink refused and target untouched.
            try:
                mcp_file.symlink_to(outside)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable in this environment: {exc}")
            with self.assertRaises(executor.ExecutorError):
                executor.write_temp_mcp_config(code, root)
            self.assertEqual(outside.read_text(encoding="utf-8"), "do not overwrite\n")
            mcp_file.unlink()

            # Dangling symlink refused.
            mcp_file.symlink_to(Path(tmp) / "nonexistent-target.json")
            with self.assertRaises(executor.ExecutorError):
                executor.write_temp_mcp_config(code, root)

    def test_verify_executor_changes_ignores_mcp_config_and_prompt(self) -> None:
        changed, deleted = executor.verify_executor_changes(
            [
                (executor.PROMPT_FILENAME, "??"),
                (executor.MCP_CONFIG_FILENAME, "??"),
                ("app.py", " M"),
            ],
            {"app.py"},
            {},
        )
        self.assertEqual(changed, ["app.py"])
        self.assertEqual(deleted, [])

    def test_run_cli_executor_injects_and_cleans_mcp_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "code"
            root = Path(tmp) / "root"
            code.mkdir()
            root.mkdir()
            py = sys.executable.replace("\\", "/")
            cmd = (
                f'"{py}" -c "import json, os, pathlib; '
                "p = pathlib.Path('{mcp_config}'); "
                "assert p.is_file(); "
                "assert os.environ.get('STEAD_MCP_CONFIG') == str(p.resolve()); "
                "data = json.loads(p.read_text(encoding='utf-8')); "
                "print(data['mcpServers']['stead']['args'][3])\""
            )
            repo_meta = {
                "executor": "cli",
                "executor_command": cmd,
                "trust_checks": "host",
            }
            ok, out, mode = executor.run_cli_executor(code, "hello", repo_meta, root=root)
            self.assertTrue(ok, out)
            self.assertEqual(mode, "host")
            self.assertEqual(out.strip(), str(root.resolve()))
            # Cleaned up in finally:
            self.assertFalse((code / executor.MCP_CONFIG_FILENAME).exists())
            self.assertFalse((code / executor.PROMPT_FILENAME).exists())

    def test_run_cli_executor_appends_mcp_flag_for_claude_preset_and_explicit_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "code"
            root = Path(tmp) / "root"
            code.mkdir()
            root.mkdir()
            captured_cmds: list[str] = []

            def fake_run_checks(_c, cmd, _meta, timeout=900):
                captured_cmds.append(cmd)
                self.assertTrue((code / executor.MCP_CONFIG_FILENAME).is_file())
                return True, "ok", "host"

            with mock.patch("ctx.safety.run_checks", side_effect=fake_run_checks):
                # claude-code preset auto-appends --mcp-config by default
                executor.run_cli_executor(
                    code, "hi", {"executor": "claude-code", "trust_checks": "host"}, root=root
                )
                self.assertIn(f"--mcp-config {executor.MCP_CONFIG_FILENAME}", captured_cmds[-1])
                self.assertFalse((code / executor.MCP_CONFIG_FILENAME).exists())

                # executor_auto_mcp: false disables auto-append
                executor.run_cli_executor(
                    code,
                    "hi",
                    {"executor": "claude-code", "trust_checks": "host", "executor_auto_mcp": False},
                    root=root,
                )
                self.assertNotIn("--mcp-config", captured_cmds[-1])

                # explicit executor_mcp: true appends on custom command
                executor.run_cli_executor(
                    code,
                    "hi",
                    {
                        "executor": "cli",
                        "executor_command": "my-agent {prompt_file}",
                        "executor_mcp": True,
                        "trust_checks": "host",
                    },
                    root=root,
                )
                self.assertTrue(
                    captured_cmds[-1].endswith(f"--mcp-config {executor.MCP_CONFIG_FILENAME}")
                )

                # docker isolation does NOT create host MCP config file
                def fake_docker(_c, cmd, _meta, timeout=900):
                    self.assertFalse((code / executor.MCP_CONFIG_FILENAME).exists())
                    return True, "ok", "docker"

            with mock.patch("ctx.safety.run_checks", side_effect=fake_docker):
                executor.run_cli_executor(
                    code,
                    "hi",
                    {
                        "executor": "cli",
                        "executor_command": "my-agent {prompt_file}",
                        "checks_isolation": "docker",
                        "checks_image": "python:3.12-slim",
                    },
                    root=root,
                )


class HostIsolationStreamingTests(unittest.TestCase):
    def test_host_isolation_streams_stdout_and_stderr_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            py = sys.executable.replace("\\", "/")
            script = (
                "import sys, time; "
                "print('line-1', flush=True); "
                "time.sleep(0.15); "
                "print('err-1', file=sys.stderr, flush=True); "
                "print('line-2', flush=True)"
            )
            seen: list[tuple[float, str]] = []
            adapter = isolation.HostIsolationAdapter()
            ok, combined, mode = adapter.run(
                code,
                f'"{py}" -c "{script}"',
                {"checks_isolation": "host"},
                timeout=30,
                env=dict(os.environ),
                on_line=lambda line: seen.append((time.monotonic(), line)),
            )
            self.assertTrue(ok)
            self.assertEqual(mode, "host")
            lines = [text for _ts, text in seen]
            self.assertIn("line-1", lines)
            self.assertIn("err-1", lines)
            self.assertIn("line-2", lines)
            # Confirm live delivery: line-1 arrived noticeably before line-2.
            t1 = next(ts for ts, text in seen if text == "line-1")
            t2 = next(ts for ts, text in seen if text == "line-2")
            self.assertGreaterEqual(t2 - t1, 0.08)
            self.assertIn("line-1", combined)
            self.assertIn("err-1", combined)
            self.assertIn("line-2", combined)

    def test_host_isolation_streaming_kills_process_tree_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            fake_proc = mock.MagicMock()
            fake_proc.pid = 515151
            fake_proc.stdout = iter(())
            fake_proc.stderr = iter(())
            fake_proc.wait.side_effect = [
                subprocess.TimeoutExpired(cmd="sleep", timeout=30),
                0,
            ]
            adapter = isolation.HostIsolationAdapter()
            with mock.patch("ctx.isolation.subprocess.Popen", return_value=fake_proc), \
                    mock.patch("ctx.isolation._kill_process_tree") as mock_kill:
                with self.assertRaises(isolation.IsolationError) as ctx_err:
                    adapter.run(
                        code,
                        "sleep 999",
                        {"checks_isolation": "host"},
                        timeout=30,
                        env={},
                        on_line=lambda _line: None,
                    )
                self.assertIn("timed out", str(ctx_err.exception))
                mock_kill.assert_called_once_with(fake_proc)

    def test_run_cli_executor_streams_progress_callbacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            py = sys.executable.replace("\\", "/")
            script = (
                "import json; "
                "print(json.dumps({'type': 'tool_use', 'tool_name': 'Edit', "
                "'parameters': {'file_path': 'app.py'}}), flush=True); "
                "print('plain noise line', flush=True); "
                "print(json.dumps({'type': 'result', 'status': 'success', "
                "'stats': {'input_tokens': 300, 'output_tokens': 50, 'cost_usd': 0.01}}), flush=True)"
            )
            progress: list[str] = []
            ok, out, mode = executor.run_cli_executor(
                code,
                "edit app.py",
                {"executor": "cli", "executor_command": f'"{py}" -c "{script}"', "trust_checks": "host"},
                on_progress=progress.append,
            )
            self.assertTrue(ok)
            self.assertEqual(mode, "host")
            self.assertEqual(len(progress), 2)
            self.assertIn("Edit", progress[0])
            self.assertIn("app.py", progress[0])
            self.assertIn("result", progress[1])
            tel = executor.extract_executor_telemetry(out)
            self.assertEqual(tel["prompt_tokens"], 300)
            self.assertEqual(tel["completion_tokens"], 50)
            self.assertAlmostEqual(tel["cost_usd"], 0.01)


class ExecutorSteerParityTests(unittest.TestCase):
    def test_pre_run_and_mid_run_steer_consumption_with_bounded_followup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = _make_root_with_contribution(tmp_path, "contrib-steer")
            code = tmp_path / "code"
            code.mkdir()

            # Queue a pre-run steer before run_cli_executor starts.
            steer.queue_steer(root, "contrib-steer", "Use pathlib everywhere.")

            # Script records each prompt it receives; on pass 1 it queues a mid-run steer,
            # and on pass 2 it queues another steer to prove follow-up is bounded to 1 pass!
            worker = code / "fake_cli.py"
            worker.write_text(
                "\n".join([
                    "import json, pathlib, sys",
                    "prompt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')",
                    "log_path = pathlib.Path('prompts.log.jsonl')",
                    "existing = log_path.read_text(encoding='utf-8').splitlines() if log_path.is_file() else []",
                    "pass_num = len(existing) + 1",
                    "existing.append(json.dumps({'pass': pass_num, 'prompt': prompt}))",
                    "log_path.write_text('\\n'.join(existing) + '\\n', encoding='utf-8')",
                    "sys.path.insert(0, sys.argv[3])",
                    "from ctx import steer",
                    "if pass_num == 1:",
                    "    steer.queue_steer(pathlib.Path(sys.argv[2]), 'contrib-steer', 'Add type hints too.')",
                    "elif pass_num == 2:",
                    "    steer.queue_steer(pathlib.Path(sys.argv[2]), 'contrib-steer', 'Third steer should not loop.')",
                    "print(json.dumps({'type': 'result', 'subtype': 'success', 'total_cost_usd': 0.01, "
                    + "'usage': {'input_tokens': 100 * pass_num, 'output_tokens': 20 * pass_num}}))",
                ]) + "\n",
                encoding="utf-8",
            )
            repo_src = str(Path(__file__).resolve().parents[1]).replace("\\", "/")
            py = sys.executable.replace("\\", "/")
            cmd = f'"{py}" fake_cli.py {{prompt_file}} "{root.as_posix()}" "{repo_src}"'

            ok, out, mode = executor.run_cli_executor(
                code,
                "Initial spec instructions.",
                {"executor": "cli", "executor_command": cmd, "trust_checks": "host"},
                root=root,
                contribution="contrib-steer",
            )
            self.assertTrue(ok, out)
            self.assertEqual(mode, "host")

            runs = [
                json.loads(line)
                for line in (code / "prompts.log.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            # Exactly 2 passes: initial pass + 1 bounded follow-up pass.
            self.assertEqual(len(runs), 2)
            self.assertIn("Initial spec instructions.", runs[0]["prompt"])
            self.assertIn("[OPERATOR STEER — trusted human amendment]:\nUse pathlib everywhere.", runs[0]["prompt"])
            self.assertIn("[OPERATOR STEER — trusted human amendment]:\nAdd type hints too.", runs[1]["prompt"])

            # Telemetry aggregates across both passes (100+200 input, 20+40 output, $0.01+$0.01).
            tel = executor.extract_executor_telemetry(out)
            self.assertEqual(tel["prompt_tokens"], 300)
            self.assertEqual(tel["completion_tokens"], 60)
            self.assertAlmostEqual(tel["cost_usd"], 0.02)

            # Third steer remains unconsumed because follow-up is bounded to 1 pass.
            remaining = steer.list_steers(root, "contrib-steer", pending_only=True)
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["note"], "Third steer should not loop.")

    def test_failed_first_pass_skips_followup_and_cleans_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = _make_root_with_contribution(tmp_path, "contrib-fail")
            code = tmp_path / "code"
            code.mkdir()
            calls = 0

            def fake_run_checks(_c, _cmd, _meta, timeout=900):
                nonlocal calls
                calls += 1
                steer.queue_steer(root, "contrib-fail", "Late steer on failure")
                return False, "boom", "host"

            with mock.patch("ctx.safety.run_checks", side_effect=fake_run_checks):
                ok, out, mode = executor.run_cli_executor(
                    code,
                    "Do work.",
                    {"executor": "cli", "executor_command": "echo {prompt_file}", "trust_checks": "host"},
                    root=root,
                    contribution="contrib-fail",
                )
            self.assertFalse(ok)
            self.assertEqual(out, "boom")
            self.assertEqual(mode, "host")
            self.assertEqual(calls, 1)
            self.assertFalse((code / executor.PROMPT_FILENAME).exists())
            self.assertFalse((code / executor.MCP_CONFIG_FILENAME).exists())
            # Late steer was not consumed because pass 1 failed.
            self.assertEqual(len(steer.list_steers(root, "contrib-fail", pending_only=True)), 1)


if __name__ == "__main__":
    unittest.main()
