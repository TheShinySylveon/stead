"""Tests for Phase 21B: spec split, depends_on readiness DAG, overlap scheduler & max_diff_lines."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ctx import (
    agent,
    autonomy,
    cli,
    commands,
    db,
    doctor,
    factory,
    frontmatter,
    graph,
    objects,
    plan_paths,
    spec,
    spec_split,
    ui,
    ui_routes,
    ui_snapshot,
)


def _init_store(tmp: str) -> tuple[Path, Path]:
    root = Path(tmp) / "store"
    code = Path(tmp) / "code"
    for folder in ("projects", "tasks", "documents", "meetings",
                   "repos", "contributions", "actors"):
        (root / "context" / folder).mkdir(parents=True)
    (root / "inbox").mkdir()
    code.mkdir()
    db.init_db(root)
    return root, code


def _init_git_repo(code: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=code, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=code, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=code, check=True, capture_output=True)
    (code / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=code, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=code, check=True, capture_output=True)


def _write_contrib(
    root: Path,
    cid: str,
    repo_id: str,
    title: str,
    body: str,
    *,
    state: str = "open",
    tags: list[str] | None = None,
    depends_on: list[str] | None = None,
    number: int = 0,
) -> Path:
    stem = cid.removeprefix("contribution-")
    path = root / "context" / "contributions" / f"{stem}.md"
    meta: dict = {
        "id": cid,
        "type": "contribution",
        "title": title,
        "created": "2026-12-01",
        "updated": "2026-12-01",
        "repo": repo_id,
        "kind": "issue",
        "number": number,
        "role": "author",
        "state": state,
        "ci": "none",
        "review": "none",
        "method": "builtin",
        "visibility": "public",
        "tags": tags or ["feature-spec"],
    }
    if depends_on:
        meta["depends_on"] = depends_on
    path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
    conn = db.connect(root)
    try:
        db.index_contribution(conn, root, path, meta, "2026-12-01", body=body)
        conn.commit()
    finally:
        conn.close()
    return path


def _valid_spec_body(summary: str, plan_files: list[str]) -> str:
    plan_lines = "\n".join(f"- Edit `{p}` and add tests." for p in plan_files)
    return (
        f"{summary} This change ensures deterministic behavior across CLI and cockpit "
        "handlers with explicit validation, clean helper boundaries, full unit test "
        "coverage, and zero regressions to existing callers in the repository.\n\n"
        "## Acceptance criteria\n"
        "- [ ] Behavior works cleanly with expected edge cases handled\n\n"
        f"## Plan\n{plan_lines}\n"
    )


class Phase21bDagAndDoctorTests(unittest.TestCase):
    def test_doctor_flags_missing_and_cyclic_depends_on_and_cli_refuses_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _code = _init_store(tmp)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"

            _write_contrib(root, "contribution-a", rid, "Spec A", _valid_spec_body("Implement A.", ["ctx/a.py"]))
            _write_contrib(
                root, "contribution-b", rid, "Spec B", _valid_spec_body("Implement B.", ["ctx/b.py"]),
                depends_on=["contribution-a"],
            )

            # Valid DAG -> no depends_on errors
            rep_ok = doctor.run(root)
            self.assertEqual(rep_ok["errors"], [])

            # CLI refuses setting a cycle A -> B -> A
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx_err:
                cli.main(["--root", str(root), "contribution", "set", "contribution-a", "--depends-on", "contribution-b"])
            self.assertIn("dependency cycle in depends_on", str(ctx_err.exception))

            # CLI refuses self-dependency A -> A
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx_self:
                cli.main(["--root", str(root), "contribution", "set", "contribution-a", "--depends-on", "contribution-a"])
            self.assertIn("dependency cycle in depends_on", str(ctx_self.exception))

            # Hand-edit cycle and missing dep -> doctor flags both as errors
            pa, ma, ba = objects.find(root, "contribution", "contribution-a")
            ma["depends_on"] = ["contribution-b", "contribution-missing"]
            pa.write_text(frontmatter.dumps(ma, ba), encoding="utf-8")

            rep_bad = doctor.run(root)
            msgs = [e["message"] for e in rep_bad["errors"]]
            self.assertTrue(any("depends_on points at missing contribution 'contribution-missing'" in m for m in msgs))
            self.assertTrue(any("dependency cycle in depends_on:" in m for m in msgs))

            # Self-dependency detected directly by plan_paths & doctor
            self.assertEqual(
                plan_paths.detect_dependency_cycle({"contribution-x": ["contribution-x"]}),
                ["contribution-x", "contribution-x"],
            )

            # Clear depends_on with "none"
            self.assertEqual(
                cli.main(["--root", str(root), "contribution", "set", "contribution-a", "--depends-on", "none"]),
                0,
            )
            _, ma_after, _ = objects.find(root, "contribution", "contribution-a")
            self.assertNotIn("depends_on", ma_after)

    def test_contribution_list_ready_and_graph_edges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _code = _init_store(tmp)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"

            _write_contrib(root, "contribution-s1", rid, "Slice 1", _valid_spec_body("First slice.", ["ctx/s1.py"]), state="open")
            _write_contrib(
                root, "contribution-s2", rid, "Slice 2", _valid_spec_body("Second slice.", ["ctx/s2.py"]),
                depends_on=["contribution-s1"], state="open",
            )

            # Graph indexes depends_on edge
            g = graph.traverse_relations(root, "contribution-s2", depth=1)
            edge_types = {(e["src"], e["rel_type"], e["dst"]) for e in g["edges"]}
            self.assertIn(("contribution-s2", "depends_on", "contribution-s1"), edge_types)

            # --ready excludes contribution-s2 while s1 is open
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    cli.main(["--root", str(root), "contribution", "list", "--ready", "--json"]),
                    0,
                )
            rows = json.loads(out.getvalue())
            self.assertEqual([r["id"] for r in rows], ["contribution-s1"])

            # Merge s1 -> s2 becomes ready
            self.assertEqual(
                cli.main(["--root", str(root), "contribution", "set", "contribution-s1", "--state", "merged"]),
                0,
            )
            with redirect_stdout(io.StringIO()) as out2:
                self.assertEqual(
                    cli.main(["--root", str(root), "contribution", "list", "--ready", "--json"]),
                    0,
                )
            rows2 = json.loads(out2.getvalue())
            self.assertEqual({r["id"] for r in rows2}, {"contribution-s1", "contribution-s2"})


class SpecSplitTests(unittest.TestCase):
    def test_spec_split_deterministic_creates_sequential_buildable_slices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            (code / "ctx").mkdir()
            (code / "ctx" / "alpha.py").write_text("# alpha\n", encoding="utf-8")
            (code / "ctx" / "beta.py").write_text("# beta\n", encoding="utf-8")
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, code_path=str(code))

            criteria = "\n".join(f"- [ ] Criterion {i}: implement step {i} cleanly" for i in range(1, 8))
            body = (
                "Decompose a large feature spec covering alpha parsing, beta indexing, "
                "and validation across modules with full test coverage and explicit edge-case "
                "handling so every slice remains focused and independently verifiable.\n\n"
                f"## Acceptance criteria\n{criteria}\n\n"
                "## Plan\n"
                "1. Update `ctx/alpha.py` for criteria 1-3.\n"
                "2. Update `ctx/beta.py` for criteria 4-7.\n"
            )
            _write_contrib(root, "contribution-big", rid, "Large Feature", body, tags=["feature-spec"])

            # Confirm parent fails readiness due to large-spec (7 criteria? Wait: _MAX_CRITERIA is 8, so test 9 or just 7!)
            # With 7 criteria -> k = min(4, max(2, ceil(7/3))) = 3 slices
            with redirect_stdout(io.StringIO()) as out:
                rc = cli.main([
                    "--root", str(root), "spec", "split",
                    "--contribution", "contribution-big", "--deterministic", "--json",
                ])
            self.assertEqual(rc, 0)
            res = json.loads(out.getvalue())
            self.assertTrue(res["ok"])
            self.assertEqual(res["parent"], "contribution-big")
            self.assertEqual(len(res["slices"]), 3)

            s1, s2, s3 = res["slices"]
            self.assertEqual(s1["depends_on"], [])
            self.assertEqual(s2["depends_on"], [s1["id"]])
            self.assertEqual(s3["depends_on"], [s2["id"]])

            for item in res["slices"]:
                _p, smeta, sbody = objects.find(root, "contribution", item["id"])
                self.assertEqual(smeta.get("parent_spec"), "contribution-big")
                self.assertIn("split-slice", smeta.get("tags") or [])
                self.assertNotIn("spec_sha", smeta)
                self.assertEqual(spec.readiness_problems(sbody), [])

            # Graph traverses parent_spec edge
            g = graph.traverse_relations(root, s1["id"], depth=1)
            self.assertIn(
                (s1["id"], "parent_spec", "contribution-big"),
                {(e["src"], e["rel_type"], e["dst"]) for e in g["edges"]},
            )

    def test_spec_split_requires_two_criteria_and_supports_model_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _code = _init_store(tmp)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"

            _write_contrib(
                root, "contribution-one", rid, "One Criterion",
                _valid_spec_body("Single criterion only.", ["ctx/one.py"]),
            )
            with self.assertRaises(ValueError):
                spec_split.split_spec_into_slices(root, "contribution-one", deterministic=True)

            body3 = (
                "Implement three distinct capabilities in the application store with clean "
                "validation, deterministic serialization, and complete test coverage across "
                "all subcommands and cockpit views.\n\n"
                "## Acceptance criteria\n"
                "- [ ] Add parser support in module A\n"
                "- [ ] Add serializer support in module B\n"
                "- [ ] Add CLI command flag in module C\n\n"
                "## Plan\n"
                "- Edit `ctx/a.py` and `ctx/b.py`.\n"
            )
            _write_contrib(root, "contribution-three", rid, "Three Criteria", body3)

            # Invalid model output falls back cleanly to deterministic slicer
            res_fb = spec_split.split_spec_into_slices(
                root, "contribution-three", deterministic=False, responder=lambda _p: "not valid json",
            )
            self.assertEqual(res_fb["mode"], "deterministic")
            self.assertEqual(len(res_fb["slices"]), 2)

            # Valid model output uses model slices
            model_json = json.dumps({
                "slices": [
                    {
                        "title": "Slice Alpha",
                        "description": (
                            "Implement parser support cleanly in module A with thorough input "
                            "validation, explicit boundary checks, deterministic error messages, "
                            "and full unit test coverage so callers never encounter silent corruption "
                            "or unexpected regressions across workflows."
                        ),
                        "criteria": ["Add parser support in module A"],
                        "plan": "Edit `ctx/a.py` and `tests/test_a.py`.",
                    },
                    {
                        "title": "Slice Beta",
                        "description": (
                            "Implement serializer support and CLI command flag wiring cleanly in "
                            "module B with deterministic JSON formatting, clear CLI output, and "
                            "full unit test coverage across both CLI and cockpit paths."
                        ),
                        "criteria": ["Add serializer support in module B", "Add CLI command flag in module C"],
                        "plan": "Edit `ctx/b.py` and `tests/test_b.py`.",
                    },
                ]
            })
            res_m = spec_split.split_spec_into_slices(
                root, "contribution-three", deterministic=False, responder=lambda _p: model_json,
            )
            self.assertEqual(res_m["mode"], "model")
            self.assertEqual(res_m["slices"][0]["title"], "Slice Alpha")
            self.assertEqual(res_m["slices"][1]["depends_on"], [res_m["slices"][0]["id"]])


class OverlapAndDependWatchTests(unittest.TestCase):
    def test_watch_skips_blocked_runs_disjoint_concurrently_and_serializes_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            autonomy.set_defaults(root, max_builds_per_day=10)
            commands.cmd_repo_add(root, "Mono", kind="own", url="https://github.com/acme/mono")
            rid = "repo-acme-mono"
            autonomy.set_repo(root, rid, trigger="watch", reach="shadow", code_path=str(code))

            # Disjoint specs in same repo
            _write_contrib(
                root, "contribution-d1", rid, "Disjoint 1",
                _valid_spec_body("Disjoint work in module A.", ["ctx/a.py", "tests/test_a.py"]),
            )
            _write_contrib(
                root, "contribution-d2", rid, "Disjoint 2",
                _valid_spec_body("Disjoint work in module B.", ["ctx/b.py", "tests/test_b.py"]),
            )
            # Blocked spec depending on d1 (which is still open, not merged)
            _write_contrib(
                root, "contribution-blocked", rid, "Blocked Spec",
                _valid_spec_body("Depends on d1.", ["ctx/c.py"]),
                depends_on=["contribution-d1"],
            )
            for cid in ("contribution-d1", "contribution-d2", "contribution-blocked"):
                spec.approve(root, cid)

            active_lock = threading.Lock()
            active = [0]
            max_concurrent = [0]

            def fake_build(_root, cid, **_kw):
                with active_lock:
                    active[0] += 1
                    max_concurrent[0] = max(max_concurrent[0], active[0])
                time.sleep(0.08)
                with active_lock:
                    active[0] -= 1
                return {"branch": f"stead/{cid}", "published": False, "merged": False}

            with patch("ctx.agent.build", side_effect=fake_build):
                res = factory.watch_specs(root, build=True, workers=2)

            self.assertEqual(res["overlap_serialized"], 0)
            self.assertEqual({r["id"] for r in res["ran"]}, {"contribution-d1", "contribution-d2"})
            self.assertEqual(max_concurrent[0], 2)
            self.assertTrue(any(
                s["id"] == "contribution-blocked" and "blocked by dependency: contribution-d1" in s["reason"]
                for s in res["skipped"]
            ))

        # Overlapping specs in same repo -> serialized (overlap_serialized == 1)
        with tempfile.TemporaryDirectory() as tmp2:
            root2, code2 = _init_store(tmp2)
            autonomy.set_defaults(root2, max_builds_per_day=10)
            commands.cmd_repo_add(root2, "Mono", kind="own", url="https://github.com/acme/mono")
            rid2 = "repo-acme-mono"
            autonomy.set_repo(root2, rid2, trigger="watch", reach="shadow", code_path=str(code2))

            _write_contrib(
                root2, "contribution-o1", rid2, "Overlap 1",
                _valid_spec_body("Update shared module first.", ["ctx/shared.py", "tests/test_o1.py"]),
            )
            _write_contrib(
                root2, "contribution-o2", rid2, "Overlap 2",
                _valid_spec_body("Update shared module second.", ["ctx/shared.py", "tests/test_o2.py"]),
            )
            spec.approve(root2, "contribution-o1")
            spec.approve(root2, "contribution-o2")

            lock2 = threading.Lock()
            active2 = [0]
            max_conc2 = [0]

            def fake_build_overlap(_root, cid, **_kw):
                with lock2:
                    active2[0] += 1
                    max_conc2[0] = max(max_conc2[0], active2[0])
                time.sleep(0.05)
                with lock2:
                    active2[0] -= 1
                return {"branch": f"stead/{cid}", "published": False, "merged": False}

            with patch("ctx.agent.build", side_effect=fake_build_overlap):
                res2 = factory.watch_specs(root2, build=True, workers=2)

            self.assertEqual(res2["overlap_serialized"], 1)
            self.assertEqual(max_conc2[0], 1)
            self.assertEqual(len(res2["ran"]), 2)


class MaxDiffLinesAndParityTests(unittest.TestCase):
    def test_max_diff_lines_gate_feedback_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            _init_git_repo(code)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, trigger="on-demand", reach="shadow", code_path=str(code))

            # Set max_diff_lines=5 and disable require_tests via CLI so diff cap gate runs directly
            self.assertEqual(
                cli.main([
                    "--root", str(root), "repo", "set", rid,
                    "--set", "max_diff_lines=5", "--set", "require_tests=false",
                ]),
                0,
            )
            _, rmeta, _ = objects.find(root, "repo", rid)
            self.assertEqual(rmeta.get("max_diff_lines"), "5")

            _write_contrib(
                root, "contribution-cap", rid, "Diff Cap Spec",
                _valid_spec_body("Test max_diff_lines enforcement.", ["app.py", "tests/test_cap.py"]),
            )
            spec.approve(root, "contribution-cap")

            big_content = "\n".join(f"x_{i} = {i}" for i in range(12)) + "\n"
            replies_fail = iter([
                json.dumps({"action": "plan", "summary": "Write app.py within cap"}),
                json.dumps({"action": "write", "path": "app.py", "content": big_content}),
                json.dumps({"action": "finish", "summary": "done"}),
                json.dumps({"action": "finish", "summary": "still done"}),
            ])
            with self.assertRaises(agent.BuildError) as ctx_err:
                agent.build(
                    root,
                    "contribution-cap",
                    responder=lambda *_a, **_kw: next(replies_fail),
                    repair_rounds=1,
                )
            self.assertEqual(ctx_err.exception.reason, "gate")
            self.assertIn("exceeds repo max_diff_lines (5)", str(ctx_err.exception))

            # Now model shrinks diff on repair round -> succeeds
            _write_contrib(
                root, "contribution-cap2", rid, "Diff Cap Spec 2",
                _valid_spec_body("Test max_diff_lines shrink repair.", ["app.py"]),
            )
            spec.approve(root, "contribution-cap2")
            small_content = "def greet():\n    return 'hello'\n"
            replies_pass = iter([
                json.dumps({"action": "plan", "summary": "Write app.py and shrink if needed"}),
                json.dumps({"action": "write", "path": "app.py", "content": big_content}),
                json.dumps({"action": "finish", "summary": "first try"}),
                json.dumps({"action": "write", "path": "app.py", "content": small_content}),
                json.dumps({"action": "finish", "summary": "shrunk"}),
            ])
            res = agent.build(
                root,
                "contribution-cap2",
                responder=lambda *_a, **_kw: next(replies_pass),
                repair_rounds=1,
            )
            self.assertTrue(res["ok"])
            self.assertLessEqual(res["diff_lines"], 5)

    def test_cli_cockpit_parity_for_split_depends_on_snapshot_and_max_diff_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, code_path=str(code))

            # Set max_diff_lines via /api/repo
            status, body_bytes, _ct = ui_routes.dispatch_request(
                root, "POST", "/api/repo", {}, {"id": rid, "max_diff_lines": "42"}, token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body_bytes)["ok"], True)
            _, rmeta, _ = objects.find(root, "repo", rid)
            self.assertEqual(rmeta.get("max_diff_lines"), "42")

            # Disable max_diff_lines with 0
            status0, _, _ = ui_routes.dispatch_request(
                root, "POST", "/api/repo", {}, {"id": rid, "max_diff_lines": "0"}, token_ok=True,
            )
            self.assertEqual(status0, 200)
            _, rmeta0, _ = objects.find(root, "repo", rid)
            self.assertNotIn("max_diff_lines", rmeta0)

            # /api/spec/split
            criteria = "\n".join(f"- [ ] Criterion {i}: implement part {i}" for i in range(1, 5))
            _write_contrib(
                root,
                "contribution-ui-big",
                rid,
                "UI Big Spec",
                (
                    "Split a spec from the cockpit API into sequential slices with clear "
                    "plans, test coverage, and zero regressions across modules.\n\n"
                    f"## Acceptance criteria\n{criteria}\n\n"
                    "## Plan\n- Edit `ctx/one.py` and `ctx/two.py`.\n"
                ),
            )
            st_split, raw_split, _ = ui_routes.dispatch_request(
                root, "POST", "/api/spec/split", {},
                {"contribution": "contribution-ui-big", "max_slices": 2, "deterministic": True},
                token_ok=True,
            )
            self.assertEqual(st_split, 200)
            split_res = json.loads(raw_split)
            self.assertEqual(len(split_res["slices"]), 2)
            s1_id = split_res["slices"][0]["id"]
            s2_id = split_res["slices"][1]["id"]

            # Snapshot exposes depends_on, unmet_dependencies, ready
            snap = ui_snapshot.snapshot(root)
            by_id = {c["id"]: c for c in snap["pipeline"]}
            self.assertTrue(by_id[s1_id]["ready"])
            self.assertEqual(by_id[s1_id]["unmet_dependencies"], [])
            self.assertFalse(by_id[s2_id]["ready"])
            self.assertEqual(by_id[s2_id]["unmet_dependencies"], [s1_id])
            self.assertEqual(by_id[s2_id]["depends_on"], [s1_id])

            # /api/contribution refuses cycle via same shared validator
            st_cyc, raw_cyc, _ = ui_routes.dispatch_request(
                root, "POST", "/api/contribution", {},
                {"id": s1_id, "depends_on": s2_id},
                token_ok=True,
            )
            self.assertEqual(st_cyc, 400)
            self.assertIn("dependency cycle", json.loads(raw_cyc)["error"])

            # /api/contribution clears depends_on with ""
            st_clr, _, _ = ui_routes.dispatch_request(
                root, "POST", "/api/contribution", {},
                {"id": s2_id, "depends_on": ""},
                token_ok=True,
            )
            self.assertEqual(st_clr, 200)
            snap2 = ui_snapshot.snapshot(root)
            by_id2 = {c["id"]: c for c in snap2["pipeline"]}
            self.assertTrue(by_id2[s2_id]["ready"])

            # Rendered cockpit HTML contains all new controls
            html = ui.render_page()
            self.assertIn('data-field="max_diff_lines"', html)
            self.assertIn("data-spec-split", html)
            self.assertIn('data-field="depends_on"', html)


if __name__ == "__main__":
    unittest.main()
