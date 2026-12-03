"""Tests for Phase 29B: fan-out spec split DAGs, stacked branch management, and devcontainer isolation."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ctx import (
    autonomy,
    commands,
    db,
    devcontainer,
    frontmatter,
    isolation,
    objects,
    spec_split,
    stack,
)


def _init_store(tmp: str) -> tuple[Path, Path]:
    root = Path(tmp) / "store"
    code = Path(tmp) / "code"
    for folder in (
        "projects", "tasks", "documents", "meetings",
        "repos", "contributions", "actors",
    ):
        (root / "context" / folder).mkdir(parents=True)
    (root / "inbox").mkdir()
    code.mkdir()
    db.init_db(root)
    return root, code


def _git(code: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=code,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return done.stdout.strip()


def _init_git_repo(code: Path) -> None:
    _git(code, "init", "-b", "main")
    _git(code, "config", "user.email", "test@example.com")
    _git(code, "config", "user.name", "Test User")
    (code / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(code, "add", "README.md")
    _git(code, "commit", "-m", "initial commit")


def _write_contrib(
    root: Path,
    cid: str,
    repo_id: str,
    title: str,
    body: str = "",
    *,
    state: str = "open",
    number: int = 0,
    depends_on: list[str] | None = None,
    base_slice: str = "",
    base_branch: str = "",
    pr_url: str = "",
    tags: list[str] | None = None,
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
    if base_slice:
        meta["base_slice"] = base_slice
    if base_branch:
        meta["base_branch"] = base_branch
    if pr_url:
        meta["pr_url"] = pr_url
    text = body or (
        f"Implement {title} cleanly with deterministic behavior, strict input validation, "
        "full unit test coverage, and zero regressions across existing callers.\n\n"
        "## Acceptance criteria\n"
        f"- [ ] Deliver {title} cleanly\n\n"
        "## Plan\n"
        "- Edit `ctx/app.py` and add unit tests.\n"
    )
    path.write_text(frontmatter.dumps(meta, text), encoding="utf-8")
    conn = db.connect(root)
    try:
        db.index_contribution(conn, root, path, meta, "2026-12-01", body=text)
        conn.commit()
    finally:
        conn.close()
    return path


class SpecSplitDagAndStackTests(unittest.TestCase):
    def test_infer_slice_dag_fan_out_and_fan_in_diamond(self) -> None:
        slices = [
            {
                "title": "Database schema",
                "description": "Add table schema for feature records.",
                "criteria": ["Create SQL schema"],
                "plan": "Update `ctx/schema.sql` with the new table definition.",
            },
            {
                "title": "API endpoints",
                "description": "Expose REST handlers over the new records.",
                "criteria": ["Add API handler"],
                "plan": "Implement handlers in `ctx/api.py` and unit tests in `tests/test_api.py`.",
            },
            {
                "title": "CLI command",
                "description": "Expose CLI subcommand for managing records.",
                "criteria": ["Add CLI command"],
                "plan": "Implement command in `ctx/cli_cmd.py` and unit tests in `tests/test_cli.py`.",
            },
            {
                "title": "Integration tests",
                "description": "Verify end-to-end flow across schema, API, and CLI.",
                "criteria": ["Pass full integration test"],
                "plan": "Add integration coverage in `tests/test_integration.py`.",
            },
        ]
        dag = spec_split.infer_slice_dag(slices)
        # Slice 0 (schema foundation) has no deps.
        # Slices 1 (API) & 2 (CLI) both depend ONLY on Slice 0 -> run in PARALLEL!
        # Slice 3 (integration tests) fans in from [1, 2] (0 pruned by transitive reduction).
        self.assertEqual(dag, [[], [0], [0], [1, 2]])

    def test_infer_slice_dag_shared_file_uses_most_recent_touch(self) -> None:
        slices = [
            {"title": "Core A", "plan": "Edit `ctx/core.py`."},
            {"title": "Core B", "plan": "Edit `ctx/core.py` and `ctx/helper.py`."},
            {"title": "Disjoint", "plan": "Edit `ctx/other.py`."},
            {"title": "Core C", "plan": "Edit `ctx/core.py`."},
        ]
        dag = spec_split.infer_slice_dag(slices)
        self.assertEqual(dag, [[], [0], [], [1]])

    def test_split_spec_dag_and_stack_deterministic_and_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, code_path=str(code))

            body = (
                "Deliver an end-to-end feature with a database schema foundation, "
                "independent API and CLI surfaces that can execute in parallel, and a "
                "final integration suite verifying every layer cleanly.\n\n"
                "## Acceptance criteria\n"
                "- [ ] Define SQL migration table schema columns\n"
                "- [ ] Add schema index constraints on records\n"
                "- [ ] Validate schema foreign key rules\n"
                "- [ ] Expose HTTP REST endpoint handler\n"
                "- [ ] Return JSON payload pagination metadata\n"
                "- [ ] Reject malformed HTTP request bodies\n"
                "- [ ] Add terminal CLI subcommand flag parsing\n"
                "- [ ] Print formatted terminal table output\n"
                "- [ ] Verify end-to-end integration workflow\n"
                "- [ ] Verify integration regression assertions\n\n"
                "## Plan\n"
                "1. Update `ctx/schema.sql` with migration table columns and index constraints.\n"
                "2. Implement HTTP REST endpoint handler and JSON payload logic in `ctx/api.py`.\n"
                "3. Implement terminal CLI subcommand flag parsing in `ctx/cli_cmd.py`.\n"
                "4. Add end-to-end integration workflow assertions in `tests/test_integration.py`.\n"
            )
            _write_contrib(root, "contribution-audit", rid, "Audit Feature", body)

            # Deterministic with dag=True, stack=True
            res = spec_split.split_spec_into_slices(
                root, "contribution-audit", max_slices=4, deterministic=True, dag=True, stack=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["dag"])
            self.assertTrue(res["stack"])
            self.assertEqual(len(res["slices"]), 4)
            s1, s2, s3, s4 = res["slices"]
            self.assertEqual(s1["depends_on"], [])
            self.assertEqual(s2["depends_on"], [s1["id"]])
            self.assertEqual(s3["depends_on"], [s1["id"]])
            self.assertEqual(s4["depends_on"], [s2["id"], s3["id"]])

            # Single-parent slices get base_slice; root and multi-parent fan-in do not
            _, m1, _ = objects.find(root, "contribution", s1["id"])
            _, m2, _ = objects.find(root, "contribution", s2["id"])
            _, m3, _ = objects.find(root, "contribution", s3["id"])
            _, m4, _ = objects.find(root, "contribution", s4["id"])
            self.assertNotIn("base_slice", m1)
            self.assertEqual(m2.get("base_slice"), s1["id"])
            self.assertEqual(m3.get("base_slice"), s1["id"])
            self.assertNotIn("base_slice", m4)

            # Model slices with explicit depends_on_indices (even when dag=False!)
            model_payload = json.dumps({
                "slices": [
                    {
                        "title": "Schema Foundation",
                        "description": (
                            "Define the persistent audit schema table and index constraints in SQL "
                            "with strict column definitions and safe idempotent migration logic so "
                            "existing database tables continue working with zero breaking changes "
                            "across every repository workflow."
                        ),
                        "criteria": ["Add audit database schema table"],
                        "plan": "Edit `ctx/schema.sql` to define audit tables.",
                        "depends_on_indices": [],
                    },
                    {
                        "title": "API Surface",
                        "description": (
                            "Implement JSON API endpoints for querying audit records with explicit "
                            "input validation and deterministic pagination metadata plus clear error "
                            "responses and thorough unit test coverage across every request boundary "
                            "in the service."
                        ),
                        "criteria": ["Expose audit API endpoint"],
                        "plan": "Edit `ctx/api.py` and `tests/test_api.py`.",
                        "depends_on_indices": [0],
                    },
                    {
                        "title": "CLI Surface",
                        "description": (
                            "Implement CLI subcommands for listing and filtering audit events with "
                            "both human-readable and JSON output modes plus clear exit codes and "
                            "full unit test coverage verifying every command flag cleanly."
                        ),
                        "criteria": ["Expose audit CLI command"],
                        "plan": "Edit `ctx/cli_cmd.py` and `tests/test_cli.py`.",
                        "depends_on_indices": [0],
                    },
                    {
                        "title": "Integration Wiring",
                        "description": (
                            "Verify complete end-to-end audit behavior across the full feature stack "
                            "using deterministic integration tests that exercise persistence and API "
                            "queries together with CLI invocations while ensuring zero regressions "
                            "across existing workflows."
                        ),
                        "criteria": ["Pass end-to-end audit integration tests"],
                        "plan": "Add `tests/test_audit_e2e.py`.",
                        "depends_on_indices": [1, 2],
                    },
                ]
            })
            res_m = spec_split.split_spec_into_slices(
                root,
                "contribution-audit",
                max_slices=4,
                deterministic=False,
                responder=lambda _p: model_payload,
                stack=True,
            )
            self.assertEqual(res_m["mode"], "model")
            self.assertTrue(res_m["dag"])
            ms1, ms2, ms3, ms4 = res_m["slices"]
            self.assertEqual(ms1["depends_on"], [])
            self.assertEqual(ms2["depends_on"], [ms1["id"]])
            self.assertEqual(ms3["depends_on"], [ms1["id"]])
            self.assertEqual(ms4["depends_on"], [ms2["id"], ms3["id"]])
            self.assertEqual(ms2.get("base_slice"), ms1["id"])
            self.assertEqual(ms3.get("base_slice"), ms1["id"])
            self.assertNotIn("base_slice", ms4)

            # Invalid cyclic/forward depends_on_indices rejected -> deterministic fallback
            bad_payload = json.dumps({
                "slices": [
                    {
                        "title": "Bad Slice 1",
                        "description": (
                            "This slice illegally references a future slice index which would "
                            "create a dependency cycle and must therefore be rejected by the "
                            "validator before any files are written to the store."
                        ),
                        "criteria": ["Criterion one"],
                        "plan": "Edit `ctx/a.py`.",
                        "depends_on_indices": [1],
                    },
                    {
                        "title": "Bad Slice 2",
                        "description": (
                            "Second slice referencing slice zero to complete a cycle that the "
                            "slice validator must detect and reject cleanly so deterministic "
                            "fallback guarantees a valid acyclic graph."
                        ),
                        "criteria": ["Criterion two"],
                        "plan": "Edit `ctx/b.py`.",
                        "depends_on_indices": [0],
                    },
                ]
            })
            res_bad = spec_split.split_spec_into_slices(
                root,
                "contribution-audit",
                max_slices=2,
                deterministic=False,
                responder=lambda _p: bad_payload,
            )
            self.assertEqual(res_bad["mode"], "deterministic")


class StackManagementTests(unittest.TestCase):
    def test_resolve_base_branch_and_stack_graph(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            _init_git_repo(code)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, code_path=str(code))

            commands.cmd_repo_add(root, "Other", kind="own", url="https://github.com/acme/other")
            other_rid = "repo-acme-other"

            _write_contrib(
                root, "contribution-s1", rid, "Slice 1",
                number=1, pr_url="https://github.com/acme/app/pull/101",
            )
            _write_contrib(
                root, "contribution-s2", rid, "Slice 2",
                number=2, depends_on=["contribution-s1"], base_slice="contribution-s1",
            )
            _write_contrib(
                root, "contribution-s3", rid, "Slice 3",
                number=3, depends_on=["contribution-s2"],
            )
            _write_contrib(
                root, "contribution-s4", rid, "Slice 4",
                number=4, depends_on=["contribution-s2", "contribution-s3"],
            )
            _write_contrib(
                root, "contribution-explicit", rid, "Explicit Base",
                number=5, depends_on=["contribution-s1"], base_branch="release/v2",
            )
            _write_contrib(
                root, "contribution-cross", other_rid, "Cross Repo Child",
                number=6, depends_on=["contribution-s1"],
            )

            _, m2, _ = objects.find(root, "contribution", "contribution-s2")
            _, m3, _ = objects.find(root, "contribution", "contribution-s3")
            _, m4, _ = objects.find(root, "contribution", "contribution-s4")
            _, m_exp, _ = objects.find(root, "contribution", "contribution-explicit")
            _, m_cross, _ = objects.find(root, "contribution", "contribution-cross")

            # Explicit base_branch always wins
            self.assertEqual(stack.resolve_base_branch(root, m_exp, "main"), "release/v2")

            # Parent branch does not exist locally yet -> falls back to default_branch
            self.assertEqual(stack.resolve_base_branch(root, m2, "main"), "main")

            # Create local parent branches for s1 and s2
            _git(code, "checkout", "-b", "stead/1-slice-1")
            (code / "s1.txt").write_text("one\n", encoding="utf-8")
            _git(code, "add", "s1.txt")
            _git(code, "commit", "-m", "slice 1")

            _git(code, "checkout", "-b", "stead/2-slice-2")
            (code / "s2.txt").write_text("two\n", encoding="utf-8")
            _git(code, "add", "s2.txt")
            _git(code, "commit", "-m", "slice 2")
            _git(code, "checkout", "main")

            # Now s2 stacks onto stead/1-slice-1 (via base_slice) and s3 onto stead/2-slice-2 (via single depends_on)
            self.assertEqual(stack.resolve_base_branch(root, m2, "main"), "stead/1-slice-1")
            self.assertEqual(stack.resolve_base_branch(root, m3, "main"), "stead/2-slice-2")

            # Multi-parent fan-in s4 falls back to default_branch
            self.assertEqual(stack.resolve_base_branch(root, m4, "main"), "main")

            # Cross-repo dependency falls back to default_branch
            self.assertEqual(stack.resolve_base_branch(root, m_cross, "main"), "main")

            # stack_graph computes ordered chain with branches, PR URLs, and stack readiness
            g = stack.stack_graph(root, rid)
            self.assertTrue(g["ok"])
            self.assertIsNone(g["cycle"])
            self.assertEqual(len(g["chains"]), 1)
            chain_ids = [item["id"] for item in g["chains"][0]]
            self.assertEqual(chain_ids[0], "contribution-s1")
            self.assertLess(chain_ids.index("contribution-s1"), chain_ids.index("contribution-s2"))
            self.assertLess(chain_ids.index("contribution-s2"), chain_ids.index("contribution-s3"))
            self.assertLess(chain_ids.index("contribution-s3"), chain_ids.index("contribution-s4"))
            self.assertEqual(g["nodes"]["contribution-s1"]["pr_url"], "https://github.com/acme/app/pull/101")
            self.assertTrue(g["nodes"]["contribution-s1"]["branch_exists"])
            self.assertEqual(g["nodes"]["contribution-s2"]["effective_base"], "stead/1-slice-1")
            self.assertFalse(g["nodes"]["contribution-s2"]["ready"])
            self.assertTrue(g["nodes"]["contribution-s2"]["stack_ready"])

            # Once s1 is merged, s2 falls back to default_branch
            p1, m1, b1 = objects.find(root, "contribution", "contribution-s1")
            m1["state"] = "merged"
            p1.write_text(frontmatter.dumps(m1, b1), encoding="utf-8")
            self.assertEqual(stack.resolve_base_branch(root, m2, "main"), "main")

    def test_render_stack_markdown(self) -> None:
        items = [
            {
                "id": "contribution-s1",
                "title": "Slice 1",
                "branch": "stead/1-slice-1",
                "state": "open",
                "pr_url": "https://github.com/acme/app/pull/10",
                "depends_on": [],
            },
            {
                "id": "contribution-s2",
                "title": "Slice 2",
                "branch": "stead/2-slice-2",
                "state": "open",
                "pr_url": "",
                "depends_on": ["contribution-s1"],
            },
            {
                "id": "contribution-s3",
                "title": "Slice 3 | Fan-in",
                "branch": "stead/3-slice-3",
                "state": "open",
                "pr_url": "",
                "depends_on": ["contribution-s1", "contribution-s2"],
            },
        ]
        md = stack.render_stack_markdown(items, "contribution-s2")
        self.assertIn("### PR Stack", md)
        self.assertIn("[#1 Slice 1](https://github.com/acme/app/pull/10)", md)
        self.assertIn("👉 **#2 Slice 2** (this PR) ← depends on #1 Slice 1", md)
        self.assertIn("#3 Slice 3 \\| Fan-in ← depends on #1 Slice 1, #2 Slice 2", md)
        self.assertEqual(stack.render_stack_markdown([], "contribution-s1"), "")

    def test_restack_branches_clean_cascading_rebase_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            _init_git_repo(code)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, code_path=str(code))

            _write_contrib(root, "contribution-s1", rid, "Slice 1", number=1)
            _write_contrib(
                root, "contribution-s2", rid, "Slice 2",
                number=2, depends_on=["contribution-s1"], base_slice="contribution-s1",
            )
            _write_contrib(
                root, "contribution-s3", rid, "Slice 3",
                number=3, depends_on=["contribution-s2"], base_slice="contribution-s2",
            )

            # Build 3-level stack: main -> s1 -> s2 -> s3
            _git(code, "checkout", "-b", "stead/1-slice-1")
            (code / "s1.txt").write_text("v1\n", encoding="utf-8")
            _git(code, "add", "s1.txt")
            _git(code, "commit", "-m", "s1 initial")

            _git(code, "checkout", "-b", "stead/2-slice-2")
            (code / "s2.txt").write_text("s2 content\n", encoding="utf-8")
            _git(code, "add", "s2.txt")
            _git(code, "commit", "-m", "s2 commit")

            _git(code, "checkout", "-b", "stead/3-slice-3")
            (code / "s3.txt").write_text("s3 content\n", encoding="utf-8")
            _git(code, "add", "s3.txt")
            _git(code, "commit", "-m", "s3 commit")

            # Advance s1 with a new commit so s2 and s3 are behind
            _git(code, "checkout", "stead/1-slice-1")
            (code / "s1.txt").write_text("v2\n", encoding="utf-8")
            _git(code, "add", "s1.txt")
            _git(code, "commit", "-m", "s1 update")
            s1_new_tip = _git(code, "rev-parse", "stead/1-slice-1")
            s2_before = _git(code, "rev-parse", "stead/2-slice-2")
            _git(code, "checkout", "main")

            # Dry run does not mutate branches
            dry = stack.restack_branches(root, rid, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual([r["branch"] for r in dry["rebased"]], ["stead/2-slice-2"])
            self.assertEqual(dry["rebased"][0]["status"], "would_rebase")
            self.assertEqual(_git(code, "rev-parse", "stead/2-slice-2"), s2_before)

            # Real restack cascades through s2 -> s3 and restores original branch (main)
            res = stack.restack_branches(root, rid, dry_run=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["conflicts"], [])
            self.assertEqual(
                [r["branch"] for r in res["rebased"]],
                ["stead/2-slice-2", "stead/3-slice-3"],
            )
            self.assertEqual(_git(code, "symbolic-ref", "--short", "HEAD"), "main")

            # Verify s3 now has s1 v2, s2, and s3 commits cleanly!
            self.assertEqual(_git(code, "show", "stead/3-slice-3:s1.txt"), "v2")
            self.assertEqual(_git(code, "show", "stead/3-slice-3:s2.txt"), "s2 content")
            self.assertEqual(_git(code, "show", "stead/3-slice-3:s3.txt"), "s3 content")
            self.assertEqual(
                _git(code, "merge-base", s1_new_tip, "stead/3-slice-3"),
                s1_new_tip,
            )

            # Running restack again is a no-op (all up_to_date)
            res2 = stack.restack_branches(root, rid)
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["rebased"], [])
            self.assertEqual(
                {u["branch"] for u in res2["up_to_date"]},
                {"stead/2-slice-2", "stead/3-slice-3"},
            )

            # Amend parent s1 (rewritten commit history) -> fork-point restacks s2 and s3 cleanly
            _git(code, "checkout", "stead/1-slice-1")
            (code / "s1.txt").write_text("v2-amended\n", encoding="utf-8")
            _git(code, "add", "s1.txt")
            _git(code, "commit", "--amend", "-m", "s1 update amended")
            _git(code, "checkout", "main")

            res3 = stack.restack_branches(root, rid)
            self.assertTrue(res3["ok"])
            self.assertEqual(
                [r["branch"] for r in res3["rebased"]],
                ["stead/2-slice-2", "stead/3-slice-3"],
            )
            self.assertEqual(_git(code, "show", "stead/3-slice-3:s1.txt"), "v2-amended")
            self.assertEqual(_git(code, "show", "stead/3-slice-3:s2.txt"), "s2 content")
            self.assertEqual(_git(code, "show", "stead/3-slice-3:s3.txt"), "s3 content")

    def test_restack_branches_conflict_aborts_cleanly_and_skips_descendants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, code = _init_store(tmp)
            _init_git_repo(code)
            commands.cmd_repo_add(root, "App", kind="own", url="https://github.com/acme/app")
            rid = "repo-acme-app"
            autonomy.set_repo(root, rid, code_path=str(code))

            _write_contrib(root, "contribution-s1", rid, "Slice 1", number=1)
            _write_contrib(
                root, "contribution-s2", rid, "Slice 2",
                number=2, depends_on=["contribution-s1"], base_slice="contribution-s1",
            )
            _write_contrib(
                root, "contribution-s3", rid, "Slice 3",
                number=3, depends_on=["contribution-s2"], base_slice="contribution-s2",
            )

            _git(code, "checkout", "-b", "stead/1-slice-1")
            (code / "shared.txt").write_text("base\n", encoding="utf-8")
            _git(code, "add", "shared.txt")
            _git(code, "commit", "-m", "s1 base")

            _git(code, "checkout", "-b", "stead/2-slice-2")
            (code / "shared.txt").write_text("child edit\n", encoding="utf-8")
            _git(code, "add", "shared.txt")
            _git(code, "commit", "-m", "s2 edits shared")

            _git(code, "checkout", "-b", "stead/3-slice-3")
            (code / "s3.txt").write_text("leaf\n", encoding="utf-8")
            _git(code, "add", "s3.txt")
            _git(code, "commit", "-m", "s3 leaf")

            # Conflicting edit on parent s1
            _git(code, "checkout", "stead/1-slice-1")
            (code / "shared.txt").write_text("parent conflicting edit\n", encoding="utf-8")
            _git(code, "add", "shared.txt")
            _git(code, "commit", "-m", "s1 conflicting edit")
            _git(code, "checkout", "main")

            res = stack.restack_branches(root, rid)
            self.assertFalse(res["ok"])
            self.assertEqual(len(res["conflicts"]), 1)
            c = res["conflicts"][0]
            self.assertEqual(c["branch"], "stead/2-slice-2")
            self.assertTrue(c["aborted"])
            self.assertIn("shared.txt", c["conflicts"])

            # Descendant s3 is skipped because parent conflicted
            self.assertEqual(len(res["skipped"]), 1)
            self.assertEqual(res["skipped"][0]["branch"], "stead/3-slice-3")
            self.assertIn("parent conflict", res["skipped"][0]["reason"])

            # Repo is completely clean: no rebase in progress, back on main
            self.assertFalse((code / ".git" / "rebase-merge").exists())
            self.assertFalse((code / ".git" / "rebase-apply").exists())
            self.assertEqual(_git(code, "status", "--porcelain"), "")
            self.assertEqual(_git(code, "symbolic-ref", "--short", "HEAD"), "main")

            # Verify stack git helper strictly forbids push
            with self.assertRaises(stack.StackError):
                stack._git_run(code, ["push", "--force", "origin", "stead/1-slice-1"])


class DevcontainerTests(unittest.TestCase):
    def test_strip_jsonc_comments_preserves_strings_and_strips_comments_and_trailing_commas(self) -> None:
        raw = """\ufeff{
            // Leading line comment
            "name": "Demo // not a comment",
            "url": "https://example.com/path/*also not comment*/",
            "escaped": "quote \\" and slash \\\\" // trailing comment after escaped backslash
            ,
            /* Multi-line
               block comment */
            "arr": [
                "a, ]", // comma inside string preserved
                "b", /* inline comment before trailing comma */
            ],
            "obj": {
                "x": 1,
            },
        }"""
        cleaned = devcontainer.strip_jsonc_comments(raw)
        parsed = json.loads(cleaned)
        self.assertEqual(parsed["name"], "Demo // not a comment")
        self.assertEqual(parsed["url"], "https://example.com/path/*also not comment*/")
        self.assertEqual(parsed["escaped"], 'quote " and slash \\')
        self.assertEqual(parsed["arr"], ["a, ]", "b"])
        self.assertEqual(parsed["obj"], {"x": 1})

    def test_load_devcontainer_config_image_and_dockerfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "repo1"
            (code / ".devcontainer").mkdir(parents=True)
            (code / ".devcontainer" / "devcontainer.json").write_text(
                """{
                    // Standard Python devcontainer
                    "name": "Python Dev",
                    "image": "mcr.microsoft.com/devcontainers/python:3.12",
                    "workspaceFolder": "/workspaces/demo",
                    "containerEnv": {
                        "APP_ENV": "test",
                        "PYTHONPATH": "${containerWorkspaceFolder}/src",
                    },
                    "remoteEnv": {
                        "APP_ENV": "remote-override",
                        "SECRET_SKIP": "${localEnv:OPENAI_API_KEY}",
                    },
                    "remoteUser": "vscode",
                }""",
                encoding="utf-8",
            )
            cfg = devcontainer.load_devcontainer_config(code)
            self.assertEqual(cfg["image"], "mcr.microsoft.com/devcontainers/python:3.12")
            self.assertEqual(cfg["workspace_folder"], "/workspaces/demo")
            self.assertEqual(cfg["remote_user"], "vscode")
            self.assertEqual(cfg["env"]["APP_ENV"], "remote-override")
            self.assertEqual(cfg["env"]["PYTHONPATH"], "/workspaces/demo/src")
            self.assertNotIn("SECRET_SKIP", cfg["env"])

            # Root .devcontainer.json with build.dockerfile
            code2 = Path(tmp) / "repo2"
            (code2 / ".devcontainer").mkdir(parents=True)
            (code2 / ".devcontainer" / "Dockerfile").write_text(
                "FROM python:3.12-slim\nRUN echo ok\n", encoding="utf-8",
            )
            (code2 / ".devcontainer.json").write_text(
                json.dumps({
                    "build": {
                        "dockerfile": ".devcontainer/Dockerfile",
                        "context": ".",
                        "args": {"PY_VER": "3.12"},
                    }
                }),
                encoding="utf-8",
            )
            cfg2 = devcontainer.load_devcontainer_config(code2)
            self.assertEqual(cfg2["image"], "")
            self.assertEqual(cfg2["dockerfile"], ".devcontainer/Dockerfile")
            self.assertEqual(cfg2["build_context"], ".")
            self.assertEqual(cfg2["workspace_folder"], "/src")
            tag1 = devcontainer.deterministic_image_tag(code2, cfg2)
            tag2 = devcontainer.deterministic_image_tag(code2, cfg2)
            self.assertTrue(tag1.startswith("stead-devcontainer-"))
            self.assertEqual(tag1, tag2)

    def test_load_devcontainer_config_refuses_unsafe_escalations(self) -> None:
        unsafe_configs = [
            ("privileged true", {"image": "python:3.12-slim", "privileged": True}),
            ("runArgs --privileged", {"image": "python:3.12-slim", "runArgs": ["--privileged"]}),
            ("runArgs --network host", {"image": "python:3.12-slim", "runArgs": ["--network", "host"]}),
            ("runArgs --net=host", {"image": "python:3.12-slim", "runArgs": ["--net=host"]}),
            ("runArgs --pid=host", {"image": "python:3.12-slim", "runArgs": ["--pid=host"]}),
            ("capAdd escalation", {"image": "python:3.12-slim", "capAdd": ["SYS_PTRACE"]}),
            ("runArgs --cap-add", {"image": "python:3.12-slim", "runArgs": ["--cap-add=SYS_ADMIN"]}),
            ("securityOpt unconfined", {"image": "python:3.12-slim", "securityOpt": ["seccomp=unconfined"]}),
            (
                "docker.sock bind mount",
                {
                    "image": "python:3.12-slim",
                    "mounts": ["source=/var/run/docker.sock,target=/var/run/docker.sock,type=bind"],
                },
            ),
            (
                "etc bind mount",
                {
                    "image": "python:3.12-slim",
                    "mounts": ["source=/etc/passwd,target=/tmp/passwd,type=bind"],
                },
            ),
            (
                "ssh bind mount",
                {
                    "image": "python:3.12-slim",
                    "mounts": ["source=~/.ssh,target=/home/vscode/.ssh,type=bind"],
                },
            ),
            (
                "runArgs -v root mount",
                {"image": "python:3.12-slim", "runArgs": ["-v", "/:/host"]},
            ),
            (
                "blocked LD_PRELOAD env",
                {"image": "python:3.12-slim", "containerEnv": {"LD_PRELOAD": "/tmp/evil.so"}},
            ),
            (
                "dangerous workspaceFolder",
                {"image": "python:3.12-slim", "workspaceFolder": "/etc"},
            ),
        ]
        for label, payload in unsafe_configs:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                code = Path(tmp) / "repo"
                (code / ".devcontainer").mkdir(parents=True)
                (code / ".devcontainer" / "devcontainer.json").write_text(
                    json.dumps(payload), encoding="utf-8",
                )
                with self.assertRaises(isolation.IsolationError):
                    devcontainer.load_devcontainer_config(code)

    def test_devcontainer_adapter_hardened_command_run_and_dockerfile_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / "repo"
            (code / ".devcontainer").mkdir(parents=True)
            (code / ".git").mkdir()
            (code / ".devcontainer" / "devcontainer.json").write_text(
                json.dumps({
                    "image": "python:3.12-slim",
                    "workspaceFolder": "/workspaces/app",
                    "containerEnv": {"PYTHONDONTWRITEBYTECODE": "1"},
                    "remoteUser": "vscode",
                }),
                encoding="utf-8",
            )

            adapter = devcontainer.DevcontainerIsolationAdapter()
            self.assertEqual(adapter.kind, "devcontainer")
            cfg = devcontainer.load_devcontainer_config(code)
            argv, temp_dirs = adapter.build_command(
                code,
                "pytest -q",
                cfg["image"],
                cfg,
                {"checks_cache_volumes": ["pip-cache:/root/.cache/pip"]},
                "stead-devc-test",
                is_posix=True,
                extra_env={"STEAD_WORKER_SLOT": "1"},
            )
            self.assertEqual(temp_dirs, [])
            self.assertEqual(argv[:4], ["docker", "run", "--rm", "--name"])
            self.assertIn("--network", argv)
            self.assertEqual(argv[argv.index("--network") + 1], "none")
            self.assertIn("--cap-drop", argv)
            self.assertEqual(argv[argv.index("--cap-drop") + 1], "ALL")
            self.assertIn("--read-only", argv)
            self.assertIn("no-new-privileges", argv)
            self.assertEqual(argv[argv.index("--user") + 1], "vscode")
            self.assertIn("PYTHONDONTWRITEBYTECODE=1", argv)
            self.assertIn("STEAD_WORKER_SLOT=1", argv)
            self.assertIn(f"{code}:/workspaces/app", argv)
            self.assertIn(f"{code / '.git'}:/workspaces/app/.git:ro", argv)
            self.assertIn("pip-cache:/root/.cache/pip", argv)
            self.assertEqual(argv[-4:], ["python:3.12-slim", "sh", "-lc", "pytest -q"])

            # Mocked run with image
            calls: list[list[str]] = []

            def fake_run(cmd, **_kw):
                calls.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, stdout="all tests passed\n", stderr="")

            with patch("ctx.devcontainer.subprocess.run", side_effect=fake_run):
                ok, out, mode = adapter.run(
                    code, "pytest -q", {}, timeout=60, env={"PATH": "/usr/bin"},
                )
            self.assertTrue(ok)
            self.assertEqual(out, "all tests passed")
            self.assertEqual(mode, "devcontainer")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][:3], ["docker", "run", "--rm"])

            # Dockerfile build path (no image specified)
            (code / ".devcontainer" / "Dockerfile").write_text(
                "FROM python:3.12-slim\n", encoding="utf-8",
            )
            (code / ".devcontainer" / "devcontainer.json").write_text(
                json.dumps({"build": {"dockerfile": "Dockerfile", "context": ".."}}),
                encoding="utf-8",
            )
            df_calls: list[list[str]] = []

            def fake_df_run(cmd, **_kw):
                df_calls.append(list(cmd))
                if cmd[:3] == ["docker", "image", "inspect"]:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not found")
                return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

            with patch("ctx.devcontainer.subprocess.run", side_effect=fake_df_run):
                ok2, out2, mode2 = adapter.run(
                    code, "python3 -m unittest", {}, timeout=60, env={"PATH": "/usr/bin"},
                )
            self.assertTrue(ok2)
            self.assertEqual(out2, "ok")
            self.assertEqual(mode2, "devcontainer")
            self.assertEqual(df_calls[0][:3], ["docker", "image", "inspect"])
            self.assertEqual(df_calls[1][:3], ["docker", "build", "-t"])
            built_tag = df_calls[1][3]
            self.assertTrue(built_tag.startswith("stead-devcontainer-"))
            self.assertIn(built_tag, df_calls[2])

            # Preflight surfaces unsafe config + missing docker binary
            (code / ".devcontainer" / "devcontainer.json").write_text(
                json.dumps({"image": "python:3.12-slim", "privileged": True}),
                encoding="utf-8",
            )
            with patch("ctx.devcontainer.shutil.which", return_value=None):
                issues = adapter.preflight({"code_path": str(code)})
            self.assertTrue(any("privileged" in msg for msg in issues))
            self.assertTrue(any("not found on PATH" in msg for msg in issues))


if __name__ == "__main__":
    unittest.main()
