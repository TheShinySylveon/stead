"""Phase 14A tests: promoted prompt unity, real live agent replay, role bench contracts, async tasks & improve loop."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
import unittest.mock as mock
from pathlib import Path

from ctx import agent, agent_prompts, bench, db, events, frontmatter, models, pipeline_eval, spec, tasks, ui, writeback


def _init_git_repo(repo: Path, files: dict[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@stead.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Stead Test"], cwd=repo, check=True, capture_output=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _wait_task(runner: tasks.TaskRunner, task_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = runner.get(task_id)
        if row and row["status"] != "running":
            return row
        time.sleep(0.02)
    raise AssertionError(f"task {task_id} did not finish within {timeout}s")


class PromptUnityAndDiffLinesTests(unittest.TestCase):
    def test_build_loads_promoted_prompt_and_records_diff_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "stead"
            repo = base / "repo"
            for folder in ("projects", "tasks", "documents", "meetings",
                           "repos", "contributions", "actors"):
                (root / "context" / folder).mkdir(parents=True)
            (root / "inbox").mkdir()
            pdir = root / "factories" / "feature-builder" / "prompts"
            pdir.mkdir(parents=True)
            (root / "factories" / "feature-builder" / "FACTORY.md").write_text("# Feature Builder\n", encoding="utf-8")
            (pdir / "v1.md").write_text("OLD_PROMPT_MARKER\n", encoding="utf-8")
            (pdir / "v2.md").write_text("PROMOTED_V2_MARKER: Keep diffs surgical.\n", encoding="utf-8")
            db.init_db(root)

            _init_git_repo(repo, {
                "app.py": "def val():\n    return 1\n",
                "test_app.py": "import unittest\nfrom app import val\nclass T(unittest.TestCase):\n    def test_v(self):\n        self.assertEqual(val(), 1)\n",
            })
            (root / "context" / "repos" / "demo.md").write_text(
                frontmatter.dumps({
                    "id": "repo-demo", "type": "repo", "title": "Demo", "kind": "own",
                    "status": "active", "reach": "observe", "trust_checks": "host",
                    "require_tests": "false", "code_path": repo.as_posix(),
                    "checks": "python -m unittest test_app.py",
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, ""),
                encoding="utf-8",
            )
            (root / "context" / "contributions" / "c1.md").write_text(
                frontmatter.dumps({
                    "id": "c1", "type": "contribution", "title": "Add helper",
                    "repo": "repo-demo", "kind": "issue", "number": 1, "state": "open",
                    "visibility": "public", "tags": ["feature-spec"],
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, (
                    "Add a small `helper()` function to `app.py` that returns integer 2 so callers "
                    "can read the secondary value without altering existing `val()` behavior or breaking "
                    "any existing unit tests in the repository.\n\n"
                    "## Acceptance criteria\n- [ ] `helper()` returns 2\n\n"
                    "## Plan\n- Update `app.py` to define `helper()` returning 2.\n"
                )),
                encoding="utf-8",
            )
            spec.approve(root, "c1")

            seen_prompts: list[str] = []
            replies = [
                json.dumps({"action": "plan", "summary": "Add helper() to app.py"}),
                json.dumps({"action": "edit", "path": "app.py", "old": "    return 1\n", "new": "    return 1\n\ndef helper():\n    return 2\n"}),
                json.dumps({"action": "check"}),
                json.dumps({"action": "finish", "summary": "Added helper()"}),
            ]

            def fake_responder(prompt_text: str) -> str:
                seen_prompts.append(prompt_text)
                return replies.pop(0)

            res = agent.build(root, "c1", responder=fake_responder, max_steps=8)
            self.assertEqual(res["prompt_version"], "v2")
            self.assertGreater(res["diff_lines"], 0)
            self.assertTrue(any("PROMOTED_V2_MARKER" in p for p in seen_prompts))
            self.assertFalse(any("OLD_PROMPT_MARKER" in p for p in seen_prompts))

            # Verify build-record frontmatter persisted diff_lines & prompt_version
            rec_docs = [
                meta for _p, meta, _b in (
                    (p, *frontmatter.parse(p.read_text(encoding="utf-8")))
                    for p in (root / "context" / "documents").glob("build-*.md")
                )
            ]
            self.assertEqual(len(rec_docs), 1)
            self.assertEqual(int(rec_docs[0]["diff_lines"]), res["diff_lines"])
            self.assertEqual(rec_docs[0]["prompt_version"], "v2")


class LivePipelineEvalTests(unittest.TestCase):
    def test_noop_fails_in_single_shot_and_negative_fixture_stays_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            passing_baseline_case = {
                "id": "noop-check",
                "title": "Should not pass on no-op",
                "spec": "Add a comment to app.py.",
                "files": {"app.py": "x = 1\n"},
                "checks": "python -c \"import app; assert app.x == 1\"",
                "max_diff_lines": 10,
                "expected_checks": True,
            }
            # Returning identical file content -> 0 diff lines -> MUST FAIL!
            res = pipeline_eval.replay_case_live(
                root, passing_baseline_case,
                responder=lambda _p: json.dumps({"files": {"app.py": "x = 1\n"}}),
            )
            self.assertFalse(res["passed"])
            self.assertIn("no-op", res["check_excerpt"])

            neg_case = {
                "id": "neg-case",
                "title": "Broken check detected",
                "files": {"calc.py": "def add(a,b): return a+b\n", "test_calc.py": "import calc\nassert calc.add(1,2)==3\n"},
                "candidate_files": {"calc.py": "def add(a,b): return a-b\n"},
                "checks": "python test_calc.py",
                "expected_checks": False,
            }
            neg_res = pipeline_eval.replay_case_live(root, neg_case)
            self.assertTrue(neg_res["passed"])
            self.assertEqual(neg_res["source"], "fixture-negative")

    def test_replay_case_agent_runs_real_build_on_non_python_fixture(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        fixture_path = repo_root / "factories" / "feature-builder" / "evals" / "pipeline" / "pipeline-js-slug-helper.json"
        case = json.loads(fixture_path.read_text(encoding="utf-8"))

        replies = [
            json.dumps({"action": "plan", "summary": "Implement slugify in src/slug.js"}),
            json.dumps({
                "action": "write",
                "path": "src/slug.js",
                "content": (
                    "export function slugify(text) {\n"
                    "  return String(text || '')\n"
                    "    .toLowerCase()\n"
                    "    .replace(/[^a-z0-9]+/g, '-')\n"
                    "    .replace(/^-+|-+$/g, '');\n"
                    "}\n"
                ),
            }),
            json.dumps({"action": "check"}),
            json.dumps({"action": "finish", "summary": "Implemented slugify"}),
        ]
        res = pipeline_eval.replay_case_agent(
            repo_root, case, responder=lambda _p: replies.pop(0), max_steps=8,
        )
        self.assertTrue(res["passed"], res)
        self.assertEqual(res["source"], "live-agent")
        self.assertGreater(res["diff_lines"], 0)
        self.assertEqual(res["prompt_version"], "v2")


class RoleBenchAndAsyncTaskTests(unittest.TestCase):
    def test_role_specific_bench_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Review role contracts
            rev_replies = [
                json.dumps({"verdict": "approve", "reason": "Matches spec", "criteria": [{"criterion": "add", "status": "met", "evidence": "a+b"}]}),
                json.dumps({"verdict": "reject", "reason": "Off-by-one for age=18", "criteria": [{"criterion": "is_adult", "status": "unmet", "evidence": "> 18"}]}),
            ]
            r_rev = bench.bench_model(root, role="review", suite="role", responder=lambda _p: rev_replies.pop(0))
            self.assertTrue(r_rev["ready"], r_rev)
            self.assertEqual([c["id"] for c in r_rev["checks"]], ["reviewer_json", "reviewer_catch_bug"])

            # Draft role contracts
            draft_replies = [
                "# Add --version\n\n## Acceptance criteria\n- [ ] `cli.py` prints version\n\n## Plan\n- Update `cli.py`\n",
                json.dumps({"action": "read", "path": "ctx/cli.py"}),
            ]
            r_draft = bench.bench_model(root, role="draft", suite="role", responder=lambda _p: draft_replies.pop(0))
            self.assertTrue(r_draft["ready"], r_draft)
            self.assertEqual([c["id"] for c in r_draft["checks"]], ["drafter_spec_contract", "drafter_research_action"])

            # Judge role contracts
            judge_replies = [
                "verdict: pass\nreason: includes 0.2.0",
                "verdict: fail\nreason: missing Rollback section",
            ]
            r_judge = bench.bench_model(root, role="judge", suite="role", responder=lambda _p: judge_replies.pop(0))
            self.assertTrue(r_judge["ready"], r_judge)

            # Build full suite = core (3) + multi_turn_edit_check (1) = 4
            build_replies = [
                json.dumps({"action": "read", "path": "app.py"}),
                json.dumps({"action": "edit", "path": "greet.py", "old": '    prefix = "Hello"', "new": '    prefix = "Hi"'}),
                json.dumps({"action": "patch", "path": "calc.py", "diff": "@@ -1,3 +1,3 @@\n def add(a, b):\n-    total = a + b\n+    total = a + b + 1\n     return total\n"}),
                json.dumps({"action": "edit", "path": "math_util.py", "old": "    return n + 1", "new": "    return n * 2"}),
            ]
            r_build = bench.bench_model(root, role="build", suite="all", responder=lambda _p: build_replies.pop(0))
            self.assertTrue(r_build["ready"], r_build)
            self.assertEqual(r_build["total"], 4)

    def test_async_dispatch_for_bench_replay_and_judge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "factories" / "feature-builder" / "evals" / "pipeline").mkdir(parents=True)
            (root / "factories" / "feature-builder" / "FACTORY.md").write_text("# FB\n", encoding="utf-8")
            db.init_db(root)
            runner = tasks.TaskRunner(root)

            fake_bench = {"ok": True, "ready": True, "passed": 3, "total": 3, "role": "build", "checks": []}
            with mock.patch("ctx.bench.bench_model", return_value=fake_bench):
                status, body, _ = ui.dispatch(
                    root, "POST", "/api/model/bench", {},
                    {"role": "build", "suite": "all", "async": True},
                    token_ok=True, tasks=runner,
                )
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertTrue(data["async"])
                done = _wait_task(runner, data["task"])
                self.assertEqual(done["status"], "done")
                self.assertTrue(done["result"]["ready"])

            fake_replay = {"factory": "feature-builder", "total": 1, "passed": 1, "cases": []}
            with mock.patch("ctx.pipeline_eval.run_pipeline_evals", return_value=fake_replay):
                status, body, _ = ui.dispatch(
                    root, "POST", "/api/eval/replay", {},
                    {"factory": "feature-builder", "live": True, "async": True},
                    token_ok=True, tasks=runner,
                )
                self.assertEqual(status, 200)
                data = json.loads(body)
                done = _wait_task(runner, data["task"])
                self.assertEqual(done["status"], "done")
                self.assertEqual(done["result"]["passed"], 1)

            fake_judge = {"ok": True, "verdict": "pass", "reason": "good"}
            with mock.patch("ctx.ui.judge_eval", return_value=fake_judge):
                status, body, _ = ui.dispatch(
                    root, "POST", "/api/eval/judge", {},
                    {"factory": "feature-builder", "case": "c1", "version": "v2", "runs": 1, "async": True},
                    token_ok=True, tasks=runner,
                )
                self.assertEqual(status, 200)
                data = json.loads(body)
                done = _wait_task(runner, data["task"])
                self.assertEqual(done["status"], "done")
                self.assertEqual(done["result"]["verdict"], "pass")


class ImprovePipelineAndEventsTests(unittest.TestCase):
    def test_improve_writes_pipeline_fixture_and_logs_accept_reject_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "factories" / "feature-builder" / "prompts").mkdir(parents=True)
            (root / "factories" / "feature-builder" / "evals" / "pipeline").mkdir(parents=True)
            (root / "factories" / "feature-builder" / "FACTORY.md").write_text("# FB\n", encoding="utf-8")
            (root / "factories" / "feature-builder" / "prompts" / "v1.md").write_text("v1\n", encoding="utf-8")
            (root / "inbox").mkdir()
            db.init_db(root)

            fixture_json = json.dumps({
                "spec": "Return 7 from seven()",
                "checks": "python -c \"import m; assert m.seven() == 7\"",
                "files": {"m.py": "def seven(): return 0\n"},
                "candidate_files": {"m.py": "def seven(): return 7\n"},
            })
            prop = writeback.propose_improvement(
                root, "pipeline-eval", "Add seven fixture",
                "Regression test for seven()", fixture_json,
            )
            acc = writeback.accept_improvement(root, Path(prop["path"]).name)
            self.assertIn("evals/pipeline/pipeline-", acc["path"])
            self.assertTrue((root / acc["path"]).is_file())

            prop2 = writeback.propose_improvement(
                root, "prompt", "Experimental v2", "Try shorter prompt", "v2 text\n"
            )
            acc2 = writeback.accept_improvement(root, Path(prop2["path"]).name)
            # Accepting a new prompt must NOT silently promote it over existing production v1!
            prod_ver, _ = agent_prompts.load_production_prompt(root, "feature-builder")
            self.assertEqual(prod_ver, "v1")
            self.assertTrue(acc2["path"].endswith("v2.md"))

            prop3 = writeback.propose_improvement(root, "code", "Skip me", "Not needed", "noop")
            writeback.reject_improvement(root, Path(prop3["path"]).name, reason="out of scope")

            evs = events.read_events(root)
            kinds = [e["kind"] for e in evs]
            self.assertIn("improvement_accepted", kinds)
            self.assertIn("improvement_rejected", kinds)


if __name__ == "__main__":
    unittest.main()
