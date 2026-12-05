"""End-to-end workflow tests over live CockpitServer, SQLite, Git, and MCP HTTP."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import threading
import unittest
import unittest.mock as mock
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from ctx import cli, config, db, frontmatter, objects, spec, ui_server


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _init_git_checkout(
    code_dir: Path,
    *,
    remote_url: str = "https://github.com/acme/demo-app.git",
    branch: str = "main",
    extra_files: dict[str, str] | None = None,
) -> None:
    code_dir.mkdir(parents=True, exist_ok=True)
    _git(code_dir, "init", "-b", branch)
    _git(code_dir, "config", "user.email", "qa@example.com")
    _git(code_dir, "config", "user.name", "QA Tester")
    _git(code_dir, "remote", "add", "origin", remote_url)
    (code_dir / "app.py").write_text(
        "def greet(name: str = 'world') -> str:\n    return f'hello {name}'\n",
        encoding="utf-8",
    )
    for rel, content in (extra_files or {}).items():
        target = code_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git(code_dir, "add", "-A")
    _git(code_dir, "commit", "-m", "init")


class _LiveCockpitBase(unittest.TestCase):
    TOKEN = "e2e-csrf-token"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.cfg_dir = self.base / "user_cfg"
        self.root = self.base / "workspace"
        self.root.mkdir()
        db.init_db(self.root)

        self._cfg_patch = mock.patch.object(config, "user_config_dir", return_value=self.cfg_dir)
        self._cfg_patch.start()
        self.addCleanup(self._cfg_patch.stop)

        self.server = ui_server.CockpitServer(self.root, ("127.0.0.1", 0), self.TOKEN)
        self.port = self.server.server_address[1]
        self._srv_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._srv_thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self) -> None:
        self.server.tasks.wait_all(timeout=5.0)
        self.server.shutdown()
        self.server.server_close()
        self._srv_thread.join(timeout=5.0)

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, payload: dict, *, headers: dict[str, str] | None = None) -> dict:
        hdrs = {"Content-Type": "application/json", "X-Ctx-Token": self.TOKEN}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            headers=hdrs,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _upload_restore(self, archive_path: Path, *, force: bool = True) -> dict:
        boundary = "----SteadE2ERestoreBoundary"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="archive"; filename="{archive_path.name}"\r\n'
            "Content-Type: application/zip\r\n\r\n"
        ).encode() + archive_path.read_bytes() + (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="force"\r\n\r\n{"true" if force else "false"}\r\n'
            f"--{boundary}--\r\n"
        ).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/restore/upload",
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "X-Ctx-Token": self.TOKEN,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))


class EndToEndWorkflowTests(_LiveCockpitBase):
    def test_e2e_welcome_repo_wiki_human_note_backup_and_upload_restore(self) -> None:
        """Welcome -> link repo w/ docs -> auto-wiki import -> human-note preservation -> backup -> upload restore."""
        code_dir = self.base / "repo-src"
        _init_git_checkout(
            code_dir,
            remote_url="https://github.com/acme/atlas.git",
            branch="main",
            extra_files={
                "ARCHITECTURE.md": "# Atlas Architecture\n\nModular event pipeline.\n",
                "docs/adr-001.md": "# ADR 001: SQLite Storage\n\nWe use local SQLite WAL.\n",
            },
        )

        # 1. Welcome creates project + repo + auto-wiki
        wel = self._post("/api/welcome", {"title": "Atlas", "deployment": "single", "save_default": False})
        self.assertTrue(wel["ok"])
        repo_id = wel["repo"]
        project_id = wel["project"]

        # 2. Link local git checkout -> detects remote/branch & imports repo docs into wiki
        linked = self._post("/api/repo", {"id": repo_id, "code_path": str(code_dir)})
        self.assertTrue(linked["ok"])
        self.assertEqual(linked["detected_url"], "https://github.com/acme/atlas")
        self.assertEqual(linked["detected_branch"], "main")
        self.assertGreaterEqual(linked.get("imported_docs", 0), 1)

        # 3. Human note written outside stead:wiki markers survives subsequent auto-wiki sync
        home_wiki = self.root / "context" / "wiki" / "atlas" / "Home.md"
        self.assertTrue(home_wiki.is_file())
        human_marker = "Human-authored roadmap reminder: ship v1 cleanly."
        home_wiki.write_text(
            home_wiki.read_text(encoding="utf-8") + f"\n\n## Team notes\n\n{human_marker}\n",
            encoding="utf-8",
        )

        # Adding a task via Cockpit refreshes wiki automatically without clobbering human notes
        self._post("/api/task", {"title": "Verify backup roundtrip", "project": project_id, "status": "to-do"})
        self.assertIn(human_marker, home_wiki.read_text(encoding="utf-8"))
        tasks_wiki = self.root / "context" / "wiki" / "atlas" / "Tasks.md"
        self.assertTrue(tasks_wiki.is_file())
        self.assertIn("Verify backup roundtrip", tasks_wiki.read_text(encoding="utf-8"))

        # 4. Create verified backup via Cockpit and restore via multipart upload into a fresh workspace
        bkp = self._post("/api/backup", {})
        self.assertTrue(bkp["ok"])
        archive = Path(bkp["path"])
        self.assertTrue(archive.is_file())

        fresh_ws = self.base / "restored-ws"
        fresh_ws.mkdir()
        db.init_db(fresh_ws)
        self.server.switch_root(fresh_ws)

        restored = self._upload_restore(archive, force=True)
        self.assertTrue(restored["ok"])
        self.assertGreaterEqual(restored["restored_files"], 1)

        snap = self._get("/api/snapshot")
        self.assertTrue(any(p["title"] == "Atlas" for p in snap["projects"]))
        self.assertTrue(any(t["title"] == "Verify backup roundtrip" for t in snap["tasks"]))
        restored_home = fresh_ws / "context" / "wiki" / "atlas" / "Home.md"
        self.assertIn(human_marker, restored_home.read_text(encoding="utf-8"))

    def test_e2e_capture_kind_triage_fts5_bundle_and_knowledge_graph(self) -> None:
        """Typed capture (CLI + Cockpit) -> triage -> live FTS5 search -> context bundle -> Knowledge Graph."""
        wel = self._post("/api/welcome", {"title": "Beacon", "deployment": "single", "save_default": False})
        project_id = wel["project"]
        repo_id = wel["repo"]

        # Capture decision via Cockpit and glossary via CLI
        cap_gui = self._post("/api/capture", {
            "title": "Adopt Token Bucket Limiter",
            "body": "Use monotonic timestamps for burst smoothing.",
            "kind": "decision",
        })
        self.assertEqual(cap_gui["kind"], "decision")
        with redirect_stdout(io.StringIO()):
            rc = cli.main([
                "--root", str(self.root), "capture",
                "Burst window defines maximum consecutive tokens.",
                "--title", "Burst Window", "--kind", "glossary",
            ])
        self.assertEqual(rc, 0)

        snap = self._get("/api/snapshot")
        inbox_by_title = {item["title"]: item for item in snap["inbox"]}
        self.assertEqual(inbox_by_title["Adopt Token Bucket Limiter"]["kind"], "decision")
        self.assertEqual(inbox_by_title["Burst Window"]["kind"], "glossary")

        # Triage decision note into a linked project document
        triaged = self._post("/api/inbox/triage", {
            "name": cap_gui["name"],
            "type": "document",
            "project": project_id,
            "title": "ADR: Token Bucket Limiter",
        })
        self.assertTrue(triaged["ok"])
        doc_id = triaged["id"]

        # Live FTS5 search finds the triaged document immediately (no manual re-init)
        hits = self._get("/api/search?q=" + urllib.parse.quote("monotonic timestamps"))
        self.assertTrue(any(h.get("id") == doc_id for h in hits))

        # Add a spec linked to the repo and inspect budgeted context bundle
        with redirect_stdout(io.StringIO()):
            rc_c = cli.main([
                "--root", str(self.root), "contribution", "add",
                "--title", "Implement token bucket", "--repo", repo_id,
                "--kind", "issue", "--number", "7", "--profile", "micro",
            ])
        self.assertEqual(rc_c, 0)
        cid = f"contribution-{repo_id.removeprefix('repo-')}-issue-7"
        bundle = self._get(
            f"/api/context/bundle?contribution={urllib.parse.quote(cid)}&budget=12000&include_private=true"
        )
        self.assertTrue(bundle["ok"])
        self.assertIn("Implement token bucket", bundle["markdown"])
        self.assertGreaterEqual(bundle["used_chars"], 50)

        # Knowledge Graph returns incoming/outgoing relation linking project <-> document
        graph_res = self._get(f"/api/context/graph?id={urllib.parse.quote(project_id)}&depth=1")
        node_ids = {n["id"] for n in graph_res.get("nodes") or []}
        self.assertIn(project_id, node_ids)
        self.assertIn(doc_id, node_ids)

    def test_e2e_supervised_build_sse_steer_receipt_diff_and_review_note(self) -> None:
        """Approved micro spec -> live HTTP build + SSE stream -> steering receipt -> branch diff -> inline note."""
        code_dir = self.base / "build-repo"
        _init_git_checkout(code_dir, remote_url="https://github.com/acme/greeter.git")

        wel = self._post("/api/welcome", {"title": "Greeter", "deployment": "single", "save_default": False})
        repo_id = wel["repo"]
        self._post("/api/repo", {
            "id": repo_id,
            "code_path": str(code_dir),
            "factory_reach": "draft-pr",
            "require_tests": False,
        })

        # Author and approve micro spec
        with redirect_stdout(io.StringIO()):
            cli.main([
                "--root", str(self.root), "contribution", "add",
                "--title", "Fallback empty name", "--repo", repo_id,
                "--kind", "issue", "--number", "12", "--method", "builtin", "--profile", "micro",
            ])
        cid = f"contribution-{repo_id.removeprefix('repo-')}-issue-12"
        found = objects.find(self.root, "contribution", cid)
        assert found is not None
        cpath, cmeta, _ = found
        cmeta["tags"] = ["feature-spec"]
        body = (
            "Handle blank names in greet() by falling back to 'world' without raising.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] `greet('')` returns `'hello world'`.\n\n"
            "## Plan\n\n"
            "Update `greet()` in `app.py` to default blank names to `'world'`.\n"
        )
        cpath.write_text(frontmatter.dumps(cmeta, body), encoding="utf-8")
        spec.approve(self.root, cid)

        # Queue a mid-build steering note via HTTP
        steered = self._post("/api/build/steer", {
            "contribution": cid,
            "note": "Strip whitespace before checking empty name",
        })
        self.assertEqual(steered["pending_count"], 1)

        # Trigger live background build over HTTP with deterministic mocked model responses
        script = [
            {"action": "plan", "summary": "Strip blank name in greet()"},
            {
                "action": "write",
                "path": "app.py",
                "content": (
                    "def greet(name: str = 'world') -> str:\n"
                    "    clean = (name or '').strip() or 'world'\n"
                    "    return f'hello {clean}'\n"
                ),
            },
            {"action": "finish", "summary": "Handled empty and whitespace names in greet()"},
        ]
        seen_prompts: list[str] = []

        def fake_complete(prompt_text, *_a, **_kw):
            seen_prompts.append(str(prompt_text))
            return json.dumps(script.pop(0))

        fake_model = {
            "provider": "ollama",
            "name": "test-model",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "",
            "key_env": "STEAD_MODEL_API_KEY",
            "call_timeout": 30,
            "profile": "",
        }
        with mock.patch("ctx.models.resolve", return_value=fake_model), \
             mock.patch("ctx.models.complete", side_effect=fake_complete):
            started = self._post("/api/build", {"contribution": cid})
            task_id = started["task"]
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/api/task/stream?id={urllib.parse.quote(task_id)}",
                timeout=15,
            ) as resp:
                raw_sse = resp.read().decode("utf-8")
            self.server.tasks.wait_all(timeout=5.0)

        self.assertIn("event: done", raw_sse)
        self.assertTrue(any("Strip whitespace before checking empty name" in p for p in seen_prompts))

        # Verify Steering read receipt in both Cockpit snapshot and CLI `--status --json`
        snap = self._get("/api/snapshot")
        pipe = next(c for c in snap["pipeline"] if c["act_id"] == cid)
        self.assertEqual(pipe["steer_status"]["pending_count"], 0)
        self.assertEqual(pipe["steer_status"]["consumed_count"], 1)
        self.assertGreaterEqual(pipe["steer_status"]["latest"]["consumed_step"], 1)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--root", str(self.root), "steer", "--contribution", cid, "--status", "--json"])
        self.assertEqual(rc, 0)
        cli_status = json.loads(buf.getvalue())
        self.assertEqual(cli_status["consumed_count"], 1)

        # Inspect branch diff and attach a local pre-PR inline review note
        diff_res = self._get(f"/api/build/diff?contribution={urllib.parse.quote(cid)}")
        self.assertIn("app.py", diff_res["diff"])
        self._post("/api/review-note/add", {
            "contribution": cid,
            "path": "app.py",
            "line": 2,
            "body": "Looks clean and handles None safely.",
        })
        diff_with_notes = self._get(f"/api/build/diff?contribution={urllib.parse.quote(cid)}")
        self.assertTrue(
            any("handles None safely" in n["body"] for n in diff_with_notes.get("local_notes") or [])
        )

    def test_e2e_live_multi_workspace_switching_isolation(self) -> None:
        """Live switch A -> B (fresh clone w/o state.db) -> A with zero cross-workspace leakage."""
        self._post("/api/welcome", {"title": "Alpha Space", "deployment": "single", "save_default": False})
        self._post("/api/task", {"title": "Alpha-only task", "project": "project-alpha-space", "status": "to-do"})

        ws_b = self.base / "workspace-b"
        ws_b.mkdir()
        db.init_db(ws_b)
        with redirect_stdout(io.StringIO()):
            cli.main(["--root", str(ws_b), "project", "add", "--title", "Beta Space"])
        # Simulate a git-cloned workspace whose rebuildable state.db hasn't been created yet
        (ws_b / "state.db").unlink()

        switched_b = self._post("/api/workspace/open", {"path": str(ws_b), "save_default": False})
        self.assertTrue(switched_b["ok"])
        snap_b = self._get("/api/snapshot")
        self.assertTrue(any(p["title"] == "Beta Space" for p in snap_b["projects"]))
        self.assertFalse(any(p["title"] == "Alpha Space" for p in snap_b["projects"]))
        self.assertFalse(any(t["title"] == "Alpha-only task" for t in snap_b["tasks"]))

        # Switch back to workspace A
        switched_a = self._post("/api/workspace/open", {"path": str(self.root), "save_default": False})
        self.assertTrue(switched_a["ok"])
        snap_a = self._get("/api/snapshot")
        self.assertTrue(any(p["title"] == "Alpha Space" for p in snap_a["projects"]))
        self.assertTrue(any(t["title"] == "Alpha-only task" for t in snap_a["tasks"]))
        self.assertFalse(any(p["title"] == "Beta Space" for p in snap_a["projects"]))
        self.assertIn(str(ws_b.resolve()), snap_a["workspace"]["recent_roots"])

    def test_e2e_cockpit_writes_visible_over_streamable_http_mcp_2_0(self) -> None:
        """Cockpit writes are immediately queryable via Streamable HTTP MCP 2.0 (POST /mcp)."""
        wel = self._post("/api/welcome", {"title": "Orion", "deployment": "single", "save_default": False})
        self._post("/api/task", {
            "title": "Wire telemetry exporter",
            "project": wel["project"],
            "status": "doing",
        })

        def _mcp_call(req_id: int, method: str, params: dict | None = None) -> dict:
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            return self._post(
                "/mcp",
                payload,
                headers={"Accept": "application/json", "MCP-Protocol-Version": "2026-07-28"},
            )

        init_res = _mcp_call(1, "initialize", {"protocolVersion": "2026-07-28", "clientInfo": {"name": "e2e"}})
        self.assertEqual(init_res["result"]["protocolVersion"], "2026-07-28")

        tools_res = _mcp_call(2, "tools/list")
        tool_names = {t["name"] for t in tools_res["result"]["tools"]}
        self.assertIn("context_search", tool_names)
        self.assertIn("slop_check", tool_names)

        search_res = _mcp_call(3, "tools/call", {"name": "context_search", "arguments": {"query": "telemetry exporter"}})
        content_text = "\n".join(c.get("text", "") for c in search_res["result"]["content"])
        self.assertIn("Wire telemetry exporter", content_text)

        res_list = _mcp_call(4, "resources/list")
        uris = [r["uri"] for r in res_list["result"]["resources"]]
        self.assertTrue(any(u.startswith("stead://") for u in uris))


if __name__ == "__main__":
    unittest.main()
