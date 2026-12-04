"""Auto-updating materialized Markdown wiki, Obsidian vault mirror, and opt-in enrich tests."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import unittest.mock as mock
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, commands, config, db, models, objects, onboard, ui, ui_routes, wiki_sync


class AutoWikiLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "ws"
        self.root.mkdir()
        db.init_db(self.root)

    def test_first_project_creates_wiki_automatically_and_relevant_pages_appear_on_demand(self) -> None:
        # 1. Creating a project for the first time automatically creates Home.md + Overview.md only
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "project", "add", "--title", "Nova App"])
        self.assertEqual(rc, 0)

        ws_home = self.root / "context" / "wiki" / "Home.md"
        space_dir = self.root / "context" / "wiki" / "nova-app"
        self.assertTrue(ws_home.is_file())
        self.assertTrue((space_dir / "Home.md").is_file())
        self.assertTrue((space_dir / "Overview.md").is_file())
        # Irrelevant pages are NOT created when empty
        for absent in ("Tasks.md", "Decisions.md", "Glossary.md", "Specs.md", "Documents.md", "History.md", "Architecture.md"):
            self.assertFalse((space_dir / absent).exists(), f"{absent} should not exist before relevant items exist")
        self.assertIn("[[nova-app/Home|Nova App]]", ws_home.read_text(encoding="utf-8"))

        # 2. Adding a task automatically creates Tasks.md with Obsidian checkbox + wikilink
        commands.cmd_task_add(self.root, "Ship auth flow", "project-nova-app", "to-do")
        tasks_md = space_dir / "Tasks.md"
        self.assertTrue(tasks_md.is_file())
        tasks_text = tasks_md.read_text(encoding="utf-8")
        self.assertIn("- [ ] [[ship-auth-flow|Ship auth flow]]", tasks_text)
        self.assertIn("[[nova-app/Tasks|Tasks]]", (space_dir / "Home.md").read_text(encoding="utf-8"))

        # Updating task status refreshes Tasks.md checkbox automatically
        commands.cmd_task_set(self.root, "task-ship-auth-flow", "done")
        self.assertIn("- [x] [[ship-auth-flow|Ship auth flow]]", tasks_md.read_text(encoding="utf-8"))

        # 3. Adding a Decision ADR document creates Decisions.md
        ui.create_object(self.root, {
            "type": "document",
            "title": "ADR-001: SQLite First",
            "project": "project-nova-app",
            "tags": ["decision"],
            "body": "Keep operational state in rebuildable SQLite.",
        })
        dec_md = space_dir / "Decisions.md"
        self.assertTrue(dec_md.is_file())
        self.assertIn("[[adr-001-sqlite-first|ADR-001: SQLite First]]", dec_md.read_text(encoding="utf-8"))

        # 4. Adding a Glossary document creates Glossary.md
        ui.create_object(self.root, {
            "type": "document",
            "title": "Nova Glossary",
            "project": "project-nova-app",
            "tags": ["glossary"],
            "body": "- **Workspace:** Local Markdown context root.",
        })
        self.assertTrue((space_dir / "Glossary.md").is_file())
        self.assertIn("Local Markdown context root", (space_dir / "Glossary.md").read_text(encoding="utf-8"))

        # 5. Deleting the only task automatically prunes Tasks.md
        task_path, _tm, _tb = objects.find(self.root, "task", "task-ship-auth-flow")
        objects.remove_object(self.root, task_path)
        self.assertFalse(tasks_md.exists())

    def test_onboard_and_linked_code_path_generate_architecture_map_automatically(self) -> None:
        code_dir = self.base / "demo-code"
        code_dir.mkdir()
        (code_dir / "app.py").write_text(
            "def start_server(port: int) -> int:\n    return port\n",
            encoding="utf-8",
        )
        res = onboard.onboard(
            self.root, "Demo Service", kind="own", code_path=str(code_dir),
            method="builtin", run_specify_init=False,
        )
        self.assertTrue(res["ok"])
        space_dir = self.root / "context" / "wiki" / "demo-service"
        self.assertTrue((space_dir / "Home.md").is_file())
        self.assertTrue((space_dir / "Overview.md").is_file())
        self.assertTrue((space_dir / "Documents.md").is_file())  # constitution doc
        arch_md = space_dir / "Architecture.md"
        self.assertTrue(arch_md.is_file())
        arch_text = arch_md.read_text(encoding="utf-8")
        self.assertIn("app.py", arch_text)
        self.assertIn("start_server", arch_text)

        # Adding a contribution/spec automatically creates Specs.md
        commands.cmd_contribution_add(self.root, "Add healthz endpoint", res["repo"], "issue", 7)
        specs_md = space_dir / "Specs.md"
        self.assertTrue(specs_md.is_file())
        self.assertIn("Add healthz endpoint", specs_md.read_text(encoding="utf-8"))

    def test_preserves_human_obsidian_notes_and_custom_sibling_pages_with_zero_churn(self) -> None:
        ui.create_object(self.root, {"type": "project", "title": "Atlas"})
        commands.cmd_task_add(self.root, "First task", "project-atlas", "to-do")

        space_dir = self.root / "context" / "wiki" / "atlas"
        tasks_md = space_dir / "Tasks.md"
        original = tasks_md.read_text(encoding="utf-8")
        meta, body = objects.frontmatter.parse(original)

        # User adds Obsidian notes above & below generated markers, plus a custom sibling page
        edited_body = "> [!tip] My personal Obsidian callout\n\n" + body + "\n## Personal scratchpad\nKeep this intact.\n"
        tasks_md.write_text(objects.frontmatter.dumps(meta, edited_body), encoding="utf-8")

        custom_page = space_dir / "Brainstorm.md"
        custom_page.write_text("# Brainstorm\n\nMy handwritten Obsidian note.\n", encoding="utf-8")

        # Trigger another write -> generated section updates, human notes survive intact!
        commands.cmd_task_add(self.root, "Second task", "project-atlas", "doing")
        updated = tasks_md.read_text(encoding="utf-8")
        self.assertIn("> [!tip] My personal Obsidian callout", updated)
        self.assertIn("## Personal scratchpad\nKeep this intact.", updated)
        self.assertIn("[[second-task|Second task]]", updated)

        # Custom sibling page is preserved untouched and linked from Home.md
        self.assertEqual(custom_page.read_text(encoding="utf-8"), "# Brainstorm\n\nMy handwritten Obsidian note.\n")
        self.assertIn("[[atlas/Brainstorm|Brainstorm]]", (space_dir / "Home.md").read_text(encoding="utf-8"))

        # Even if all tasks are deleted, Tasks.md is NOT pruned because it has user prose outside markers
        for tid in ("task-first-task", "task-second-task"):
            tp, _m, _b = objects.find(self.root, "task", tid)
            objects.remove_object(self.root, tp)
        self.assertTrue(tasks_md.is_file())
        self.assertIn("Keep this intact.", tasks_md.read_text(encoding="utf-8"))

        # Zero-churn: re-syncing unchanged workspace makes 0 writes
        noop = wiki_sync.sync_all(self.root)
        self.assertEqual(noop["created_count"], 0)
        self.assertEqual(noop["updated_count"], 0)

    def test_obsidian_vault_mirror_and_auto_sync_toggle_cli_and_api(self) -> None:
        vault = self.base / "MyObsidianVault"
        vault.mkdir()
        user_note = vault / "Daily Note.md"
        user_note.write_text("# Daily Note\nDo not touch.\n", encoding="utf-8")

        # Configure external Obsidian vault mirror via CLI `stead wiki auto`
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(self.root), "wiki", "auto",
                "--obsidian-vault", str(vault), "--json",
            ])
        self.assertEqual(rc, 0)
        st = json.loads(buf.getvalue())
        self.assertEqual(st["config"]["obsidian_vault"], str(vault.resolve()))
        self.assertTrue(st["config"]["auto_sync"])

        # Adding a project automatically writes context/wiki/ AND mirrors into <vault>/Stead Wiki/
        ui.create_object(self.root, {"type": "project", "title": "Beacon"})
        mirrored_home = vault / "Stead Wiki" / "beacon" / "Home.md"
        self.assertTrue(mirrored_home.is_file())
        self.assertIn("Beacon Wiki", mirrored_home.read_text(encoding="utf-8"))
        self.assertEqual(user_note.read_text(encoding="utf-8"), "# Daily Note\nDo not touch.\n")

        # Disabling auto-sync pauses automatic writes on new projects
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli.main(["--root", str(self.root), "wiki", "auto", "--disable"])
        self.assertEqual(rc2, 0)
        self.assertIn("disabled", buf2.getvalue())

        ui.create_object(self.root, {"type": "project", "title": "Paused Project"})
        self.assertFalse((self.root / "context" / "wiki" / "paused-project" / "Home.md").exists())

        # Explicit `stead wiki sync` builds it on demand
        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc3 = cli.main(["--root", str(self.root), "wiki", "sync", "--json"])
        self.assertEqual(rc3, 0)
        sync_data = json.loads(buf3.getvalue())
        self.assertGreaterEqual(sync_data["created_count"], 2)
        self.assertTrue((self.root / "context" / "wiki" / "paused-project" / "Home.md").is_file())
        self.assertTrue((vault / "Stead Wiki" / "paused-project" / "Home.md").is_file())

        # Deleting a project prunes its mirrored files cleanly without touching user vault notes
        pp, _pm, _pb = objects.find(self.root, "project", "project-paused-project")
        objects.remove_object(self.root, pp)
        wiki_sync.sync_all(self.root)
        self.assertFalse((vault / "Stead Wiki" / "paused-project" / "Home.md").exists())
        self.assertTrue(user_note.is_file())

    def test_opt_in_enrich_and_http_api_parity_and_shared_server_guards(self) -> None:
        ui.create_object(self.root, {"type": "project", "title": "Chronicle"})

        # GET /api/wiki/sync/status
        st_code, raw, _ct = ui_routes.dispatch_request(
            self.root, "GET", "/api/wiki/sync/status", {}, None, token_ok=True,
        )
        self.assertEqual(st_code, 200)
        status = json.loads(raw.decode("utf-8"))
        self.assertTrue(status["ok"])
        self.assertEqual(status["space_count"], 1)

        # POST /api/wiki/enrich with mocked draft model
        fake_narrative = "# Chronicle — Narrative\n\nChronicle coordinates [[chronicle|Chronicle]].\n"
        with mock.patch.object(models, "draft", return_value=fake_narrative):
            st_enr, raw_enr, _ct = ui_routes.dispatch_request(
                self.root, "POST", "/api/wiki/enrich", {}, {"project": "project-chronicle"}, token_ok=True,
            )
        self.assertEqual(st_enr, 200)
        enr = json.loads(raw_enr.decode("utf-8"))
        self.assertTrue(enr["ok"])
        self.assertEqual(enr["path"], "context/wiki/chronicle/Narrative.md")
        narrative_file = self.root / "context" / "wiki" / "chronicle" / "Narrative.md"
        self.assertTrue(narrative_file.is_file())
        self.assertIn("Chronicle coordinates", narrative_file.read_text(encoding="utf-8"))
        # Home.md now links Narrative.md
        home_text = (self.root / "context" / "wiki" / "chronicle" / "Home.md").read_text(encoding="utf-8")
        self.assertIn("[[chronicle/Narrative|", home_text)

        # CLI `stead wiki enrich --project project-chronicle --json` parity
        with mock.patch.object(models, "draft", return_value=fake_narrative):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "wiki", "enrich", "--project", "project-chronicle", "--json"])
            self.assertEqual(rc, 0)
            cli_enr = json.loads(buf.getvalue())
            self.assertEqual(cli_enr["status"], "unchanged")

        # Shared server blocks external obsidian_vault configuration and local enrich execution
        with mock.patch.object(ui, "shared_server", return_value=True):
            st_sh1, _r1, _c1 = ui_routes.dispatch_request(
                self.root, "POST", "/api/wiki/auto", {}, {"obsidian_vault": str(self.base)}, token_ok=True,
            )
            self.assertEqual(st_sh1, 403)
            st_sh2, _r2, _c2 = ui_routes.dispatch_request(
                self.root, "POST", "/api/wiki/enrich", {}, {"project": "project-chronicle"}, token_ok=True,
            )
            self.assertEqual(st_sh2, 403)

    def test_config_save_preserves_wiki_block(self) -> None:
        vault = self.base / "VaultKeep"
        vault.mkdir()
        config.save_wiki_config(self.root, auto_sync=False, obsidian_vault=str(vault), architecture_map=False)
        config.choose(self.root, "single")
        loaded = config.wiki_config(self.root)
        self.assertFalse(loaded["auto_sync"])
        self.assertFalse(loaded["architecture_map"])
        self.assertEqual(loaded["obsidian_vault"], str(vault.resolve()))

    def test_create_or_import_existing_external_wiki_with_tag_classification_and_conflict_guard(self) -> None:
        ext_wiki = self.base / "payments.wiki"
        (ext_wiki / "adr").mkdir(parents=True)
        (ext_wiki / "adr" / "001-ledger.md").write_text(
            "# ADR 001: Double-Entry Ledger\n\nAll balances derive from immutable journal rows.\n",
            encoding="utf-8",
        )
        (ext_wiki / "glossary.md").write_text(
            "# Payments Glossary\n\n- **Settlement:** Final funds transfer.\n",
            encoding="utf-8",
        )
        (ext_wiki / "runbook.md").write_text(
            "# On-Call Runbook\n\nCheck [[001-ledger]] before replaying jobs.\n",
            encoding="utf-8",
        )

        # 1. Create a brand-new project + import existing wiki in one CLI command
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "--root", str(self.root), "wiki", "create",
                "--title", "Payments", "--source", str(ext_wiki), "--json",
            ])
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertEqual(res["mode"], "import")
        self.assertEqual(res["created_project"], "project-payments")
        self.assertEqual(res["imported_count"], 3)

        space_dir = self.root / "context" / "wiki" / "payments"
        self.assertTrue((space_dir / "Home.md").is_file())
        self.assertTrue((space_dir / "Decisions.md").is_file())
        self.assertTrue((space_dir / "Glossary.md").is_file())
        self.assertTrue((space_dir / "Documents.md").is_file())
        self.assertIn("ADR 001: Double-Entry Ledger", (space_dir / "Decisions.md").read_text(encoding="utf-8"))
        self.assertIn("Final funds transfer", (space_dir / "Glossary.md").read_text(encoding="utf-8"))

        # 2. Re-importing unchanged source is a clean no-op (zero duplicates)
        again = wiki_sync.import_wiki(self.root, project_ref="project-payments", source=ext_wiki)
        self.assertEqual(again["imported_count"], 0)
        self.assertEqual(again["updated_count"], 0)
        self.assertEqual(again["unchanged_count"], 3)

        # 3. Local edit + upstream change triggers conflict protection unless overwrite=True
        runbook_doc = next(
            (p, m, b) for p, m, b in objects.iter_objects(self.root, "document")
            if m.get("source_path") == "runbook.md"
        )
        objects.write_object(
            self.root, "document", runbook_doc[0], runbook_doc[1],
            "# On-Call Runbook\n\nMy local Stead edits.\n",
        )
        (ext_wiki / "runbook.md").write_text(
            "# On-Call Runbook\n\nUpstream change v2.\n", encoding="utf-8",
        )
        protected = wiki_sync.import_wiki(self.root, project_ref="project-payments", source=ext_wiki)
        self.assertEqual(protected["conflict_count"], 1)
        self.assertIn("My local Stead edits", runbook_doc[0].read_text(encoding="utf-8"))

        forced = wiki_sync.import_wiki(
            self.root, project_ref="project-payments", source=ext_wiki, overwrite=True,
        )
        self.assertEqual(forced["conflict_count"], 0)
        self.assertEqual(forced["updated_count"], 1)
        self.assertIn("Upstream change v2", runbook_doc[0].read_text(encoding="utf-8"))

    def test_auto_import_repo_docs_on_onboard_and_first_code_path_link_and_api(self) -> None:
        # Existing repo that did not originate in Stead already has docs/ and wiki/
        repo_dir = self.base / "legacy-service"
        (repo_dir / "docs" / "decisions").mkdir(parents=True)
        (repo_dir / "wiki").mkdir(parents=True)
        (repo_dir / "docs" / "decisions" / "adr-002-queues.md").write_text(
            "# ADR-002: Queue Backpressure\n\nBound queue depth to 1000 items.\n",
            encoding="utf-8",
        )
        (repo_dir / "wiki" / "Home.md").write_text(
            "# Legacy Service Wiki\n\nExisting operational notes.\n",
            encoding="utf-8",
        )
        (repo_dir / "ARCHITECTURE.md").write_text(
            "# Architecture\n\nSingle worker pool.\n",
            encoding="utf-8",
        )

        # 1. Onboarding with --path automatically imports existing repo docs & builds wiki
        res = onboard.onboard(
            self.root, "Legacy Service", kind="own", code_path=str(repo_dir),
            method="builtin", run_specify_init=False,
        )
        self.assertEqual(res["imported_docs"], 3)
        space_dir = self.root / "context" / "wiki" / "legacy-service"
        self.assertTrue((space_dir / "Decisions.md").is_file())
        self.assertIn("ADR-002: Queue Backpressure", (space_dir / "Decisions.md").read_text(encoding="utf-8"))

        # 2. Onboarding with import_docs=False skips auto-import
        res_skip = onboard.onboard(
            self.root, "Legacy No Import", kind="own", code_path=str(repo_dir),
            method="builtin", run_specify_init=False, import_docs=False,
        )
        self.assertEqual(res_skip["imported_docs"], 0)
        self.assertFalse((self.root / "context" / "wiki" / "legacy-no-import" / "Decisions.md").exists())

        # 3. Linking code_path on an existing repo via ui.set_repo auto-imports existing docs
        commands.cmd_repo_add(self.root, "Linked Later", None, "own", "active")
        link_res = ui.set_repo(self.root, "repo-linked-later", {"code_path": str(repo_dir)})
        self.assertEqual(link_res.get("imported_docs"), 3)
        self.assertTrue((self.root / "context" / "wiki" / "linked-later" / "Decisions.md").is_file())

        # 4. HTTP API POST /api/wiki/create & /api/wiki/import + shared-server guard
        st_cr, raw_cr, _ct = ui_routes.dispatch_request(
            self.root, "POST", "/api/wiki/create", {},
            {"title": "Fresh API Wiki"}, token_ok=True,
        )
        self.assertEqual(st_cr, 200)
        self.assertEqual(json.loads(raw_cr.decode("utf-8"))["mode"], "create")
        self.assertTrue((self.root / "context" / "wiki" / "fresh-api-wiki" / "Home.md").is_file())

        st_imp, raw_imp, _ct = ui_routes.dispatch_request(
            self.root, "POST", "/api/wiki/import", {},
            {"project": "project-fresh-api-wiki", "source": str(repo_dir / "wiki")}, token_ok=True,
        )
        self.assertEqual(st_imp, 200)
        self.assertEqual(json.loads(raw_imp.decode("utf-8"))["imported_count"], 1)

        with mock.patch.object(ui, "shared_server", return_value=True):
            st_block, _r, _c = ui_routes.dispatch_request(
                self.root, "POST", "/api/wiki/import", {},
                {"project": "project-fresh-api-wiki", "source": str(repo_dir)}, token_ok=True,
            )
            self.assertEqual(st_block, 403)


if __name__ == "__main__":
    unittest.main()
