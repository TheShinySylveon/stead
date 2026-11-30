"""Tests for Phase 4: pluggable forge adapter (#238) and parallel factory watch --workers."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ctx import autonomy, commands, db, factory, forge, frontmatter, objects, spec, ui


class ForgeAdapterTests(unittest.TestCase):
    def test_adapter_selection_github_gitlab_and_local(self) -> None:
        self.assertEqual(forge.adapter_for_repo({}).kind, "github")
        self.assertEqual(forge.adapter_for_repo({"url": "https://gitlab.com/acme/app"}).kind, "gitlab")
        self.assertEqual(forge.adapter_for_repo({"forge": "local"}).kind, "local")
        with self.assertRaises(forge.ForgeError):
            forge.adapter_for_repo({"forge": "unknown-forge"})

    def test_gitlab_adapter_builds_glab_commands(self) -> None:
        calls: list[list[str]] = []

        def fake_run(argv, _cwd):
            calls.append(argv)
            if argv[:3] == ["glab", "mr", "create"]:
                return "https://gitlab.com/acme/app/-/merge_requests/12\n"
            return ""

        adapter = forge.GitLabCliAdapter()
        url = adapter.create_pr(
            Path("."), base="main", head="stead/1-feat",
            title="Add feature", body="Closes #1", draft=True, runner=fake_run,
        )
        self.assertIn("merge_requests/12", url)
        self.assertEqual(calls[0][:3], ["glab", "mr", "create"])
        self.assertIn("--draft", calls[0])

    def test_local_adapter_refuses_remote_writes(self) -> None:
        adapter = forge.LocalGitAdapter()
        with self.assertRaises(forge.ForgeError):
            adapter.create_pr(Path("."), base="main", head="stead/1", title="T", body="B", draft=False, runner=None)


class ParallelWatchTests(unittest.TestCase):
    def test_watch_specs_runs_distinct_repos_with_workers_and_respects_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "store"
            c1 = Path(tmp) / "code1"
            c2 = Path(tmp) / "code2"
            root.mkdir()
            c1.mkdir()
            c2.mkdir()
            db.init_db(root)
            autonomy.set_defaults(root, max_builds_per_day=5)
            for idx, (name, cdir) in enumerate([("repo1", c1), ("repo2", c2)], 1):
                commands.cmd_repo_add(root, name, kind="own", url=f"https://github.com/acme/{name}")
                rid = f"repo-acme-{name}"
                autonomy.set_repo(root, rid, trigger="watch", reach="shadow", code_path=str(cdir))
                commands.cmd_contribution_add(
                    root, f"Feature {idx}", rid, kind="issue", number=idx, role="author", state="open"
                )
                cid = f"contribution-acme-{name}-issue-{idx}"
                cpath, cmeta, _cbody = objects.find(root, "contribution", cid)
                cmeta["tags"] = ["feature-spec"]
                body = (
                    f"Implement feature {idx} for repository {name} so that callers receive "
                    "deterministic JSON output with clear error handling, full test coverage, "
                    "and zero regressions across existing commands and cockpit views.\n\n"
                    "## Acceptance criteria\n- [ ] works cleanly and passes tests\n\n"
                    "## Plan\n1. Edit app.py and add a unit test\n"
                )
                cpath.write_text(frontmatter.dumps(cmeta, body), encoding="utf-8")
                spec.approve(root, cid)

            built_ids: list[str] = []

            def fake_build(_root, cid, **_kw):
                built_ids.append(cid)
                return {"branch": f"stead/{cid}", "published": False, "merged": False}

            with patch("ctx.agent.build", side_effect=fake_build):
                res = factory.watch_specs(root, build=True, workers=2)
            self.assertEqual(res["workers"], 2)
            self.assertEqual(len(res["ran"]), 2)
            self.assertEqual(len(built_ids), 2)

        html = ui.render_page()
        self.assertIn('id="watch-workers"', html)
        self.assertIn('data-field="forge"', html)


if __name__ == "__main__":
    unittest.main()
