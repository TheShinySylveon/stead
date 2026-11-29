"""JSON view for `stead task list` and cockpit export parity.

Covers the acceptance criteria for the JSON export feature:
- CLI `--json` writes one JSON array with `id`, `title`, `project`, `status`.
- Empty selection writes `[]`.
- Project/status filters and `--sort` work with JSON.
- Without `--json`, table output is unchanged.
- The cockpit `/api/tasks/export` endpoint returns the same unfiltered data
  as the CLI default JSON view.
"""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

from ctx import cli, db, ui
from tests.test_ctx import CtxTestCase


def _cli_json(root, **kwargs):
    """Run cmd_task_list with json=True and return the parsed array."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        cli.cmd_task_list(root, json=True, **kwargs)
    return json.loads(buf.getvalue())


def _cli_table(root, **kwargs):
    """Run cmd_task_list without json and return the raw text."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        cli.cmd_task_list(root, **kwargs)
    return buf.getvalue()


class TestTaskListJson(CtxTestCase):
    def setUp(self) -> None:
        super().setUp()
        db.init_db(self.root)
        cli.cmd_task_add(self.root, "apple", "project-demo", status="done")
        cli.cmd_task_add(self.root, "apple", "project-demo", status="blocked")
        cli.cmd_task_add(self.root, "banana", "project-demo")

    def test_json_shape_and_fields(self) -> None:
        rows = _cli_json(self.root)
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(set(row.keys()), {"id", "title", "project", "status"})
        # Default order is by id.
        self.assertEqual([r["id"] for r in rows],
                         ["task-apple", "task-apple-2", "task-banana"])
        self.assertEqual(rows[0]["status"], "done")
        self.assertEqual(rows[1]["status"], "blocked")
        self.assertEqual(rows[2]["status"], "to-do")
        self.assertEqual(rows[0]["project"], "project-demo")
        self.assertEqual(rows[0]["title"], "apple")

    def test_empty_selection_writes_empty_array(self) -> None:
        rows = _cli_json(self.root, status="wat")
        self.assertEqual(rows, [])

    def test_filter_by_status(self) -> None:
        rows = _cli_json(self.root, status="blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "task-apple-2")
        self.assertEqual(rows[0]["status"], "blocked")

    def test_filter_by_project(self) -> None:
        rows = _cli_json(self.root, project="project-demo")
        self.assertEqual(len(rows), 3)
        rows_none = _cli_json(self.root, project="project-ghost")
        self.assertEqual(rows_none, [])

    def test_sort_works_with_json(self) -> None:
        rows = _cli_json(self.root, sort=True)
        # Sort by title then status: apple/blocked, apple/done, banana/to-do.
        self.assertEqual([(r["title"], r["status"]) for r in rows],
                         [("apple", "blocked"), ("apple", "done"), ("banana", "to-do")])

    def test_default_table_output_unchanged(self) -> None:
        text = _cli_table(self.root)
        lines = [ln for ln in text.splitlines() if ln.strip()]
        # Three task rows plus the count footer.
        self.assertEqual(len(lines), 4)
        self.assertIn("task-apple", lines[0])
        self.assertIn("done", lines[0])
        self.assertIn("apple", lines[0])
        self.assertIn("(3 tasks)", text)
        # The table must not be JSON.
        self.assertNotIn("\"id\"", text)

    def test_empty_table_output_unchanged(self) -> None:
        text = _cli_table(self.root, status="wat")
        self.assertEqual(text.strip(), "no tasks match")


class TestCockpitExportParity(CtxTestCase):
    def setUp(self) -> None:
        super().setUp()
        db.init_db(self.root)
        cli.cmd_task_add(self.root, "apple", "project-demo", status="done")
        cli.cmd_task_add(self.root, "apple", "project-demo", status="blocked")
        cli.cmd_task_add(self.root, "banana", "project-demo")

    def test_export_endpoint_matches_cli_default_json(self) -> None:
        cli_rows = _cli_json(self.root)
        status, body, ctype = ui.dispatch(
            self.root, "GET", "/api/tasks/export", {}, None,
            token_ok=True, port=None, session_actor="", tasks=None)
        self.assertEqual(status, 200)
        self.assertIn("application/json", ctype)
        ui_rows = json.loads(body.decode("utf-8"))
        self.assertEqual(ui_rows, cli_rows)

    def test_export_and_cli_use_the_same_query(self) -> None:
        from unittest.mock import patch

        rows = [{"id": "task-sentinel", "title": "Sentinel",
                 "project": "project-demo", "status": "done"}]
        with patch("ctx.task_query.task_list_rows", return_value=rows) as query:
            self.assertEqual(_cli_json(self.root), rows)
            status, body, _ = ui.dispatch(
                self.root, "GET", "/api/tasks/export", {}, None,
                token_ok=True, port=None, session_actor="", tasks=None)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), rows)
        self.assertEqual(query.call_count, 2)

    def test_export_is_unfiltered(self) -> None:
        status, body, _ = ui.dispatch(
            self.root, "GET", "/api/tasks/export", {}, None,
            token_ok=True, port=None, session_actor="", tasks=None)
        rows = json.loads(body.decode("utf-8"))
        self.assertEqual(len(rows), 3)
        # All three tasks are present regardless of any search filter.
        self.assertEqual({r["id"] for r in rows},
                         {"task-apple", "task-apple-2", "task-banana"})

    def test_export_read_only(self) -> None:
        # The endpoint must not write any Stead objects or call a model.
        # Verify the task files are untouched after the request.
        tasks_dir = self.root / "context/tasks"
        before = {p.name: p.read_bytes() for p in tasks_dir.iterdir()}
        ui.dispatch(self.root, "GET", "/api/tasks/export", {}, None,
                    token_ok=True, port=None, session_actor="", tasks=None)
        after = {p.name: p.read_bytes() for p in tasks_dir.iterdir()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    import unittest
    unittest.main()
