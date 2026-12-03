"""Tests for Phase 29A: multi-language repo map, non-Python symbol drift, AST test quality, and stdio LSP."""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from ctx import db, drift, factory, frontmatter, lsp, repo_map, test_quality


class _FakeTSNode:
    """Minimal tree-sitter Node stand-in for offline AST path unit tests."""

    def __init__(
        self,
        ntype: str,
        text: str = "",
        *,
        line: int = 1,
        children: list[_FakeTSNode] | None = None,
        fields: dict[str, _FakeTSNode] | None = None,
        is_named: bool = True,
        has_error: bool = False,
    ) -> None:
        self.type = ntype
        self.text = text.encode("utf-8")
        self.start_point = (max(0, line - 1), 0)
        self.start_byte = 0
        self.end_byte = len(self.text)
        self.children = list(children or [])
        self._fields = dict(fields or {})
        self.is_named = is_named
        self.has_error = has_error

    def child_by_field_name(self, name: str):
        return self._fields.get(name)


def _init_store(root: Path) -> None:
    for folder in ("projects", "tasks", "documents", "meetings", "repos", "contributions", "actors"):
        (root / "context" / folder).mkdir(parents=True, exist_ok=True)
    (root / "inbox").mkdir(exist_ok=True)
    factory.seed_builtin_factories(root)
    db.init_db(root)


class RepoMapExtractionTests(unittest.TestCase):
    def test_python_symbol_extraction(self) -> None:
        src = (
            "from pkg.core import Engine\n\n"
            "class Service(Engine):\n"
            "    def start(self, port: int = 8080) -> bool:\n"
            "        return True\n\n"
            "    async def stop(self) -> None:\n"
            "        pass\n\n"
            "def build_service(name: str) -> Service:\n"
            "    return Service()\n"
        )
        syms = repo_map.extract_file_symbols(Path("app/service.py"), src)
        by_name = {s["name"]: s for s in syms}
        self.assertEqual(by_name["Service"]["kind"], "class")
        self.assertEqual(by_name["Service"]["line"], 3)
        self.assertIn("class Service(Engine):", by_name["Service"]["signature"])

        self.assertEqual(by_name["start"]["kind"], "method")
        self.assertEqual(by_name["start"]["line"], 4)
        self.assertIn("def start(self, port: int", by_name["start"]["signature"])
        self.assertIn("-> bool:", by_name["start"]["signature"])

        self.assertEqual(by_name["stop"]["kind"], "method")
        self.assertIn("async def stop(self) -> None:", by_name["stop"]["signature"])

        self.assertEqual(by_name["build_service"]["kind"], "function")
        self.assertEqual(by_name["build_service"]["line"], 10)

        refs = repo_map.extract_file_references(Path("app/service.py"), src)
        self.assertIn("Engine", refs)

    def test_typescript_and_js_symbol_extraction(self) -> None:
        ts_src = (
            "// class CommentedOut {}\n"
            "/* interface IgnoredIface {} */\n"
            "export interface UserRecord {\n"
            "  id: string;\n"
            "}\n"
            "export type Role = 'admin' | 'member';\n"
            "export class UserStore {\n"
            "  async fetchUser(id: string): Promise<UserRecord> {\n"
            "    return { id };\n"
            "  }\n"
            "}\n"
            "export const formatRole = (r: Role): string => r;\n"
            "export function bootStore(): UserStore {\n"
            "  return new UserStore();\n"
            "}\n"
        )
        syms = repo_map.extract_file_symbols(Path("src/store.ts"), ts_src)
        by_name = {s["name"]: s for s in syms}
        self.assertNotIn("CommentedOut", by_name)
        self.assertNotIn("IgnoredIface", by_name)
        self.assertEqual(by_name["UserRecord"]["kind"], "interface")
        self.assertEqual(by_name["Role"]["kind"], "type")
        self.assertEqual(by_name["UserStore"]["kind"], "class")
        self.assertEqual(by_name["fetchUser"]["kind"], "method")
        self.assertEqual(by_name["formatRole"]["kind"], "function")
        self.assertEqual(by_name["bootStore"]["kind"], "function")

    def test_go_and_rust_and_other_languages_extraction(self) -> None:
        go_src = (
            "package server\n\n"
            "type Handler interface {\n"
            "    Serve(req string) error\n"
            "}\n\n"
            "type Router struct {\n"
            "    Prefix string\n"
            "}\n\n"
            "type RouteID string\n\n"
            "func (r *Router) Dispatch(path string) error {\n"
            "    return nil\n"
            "}\n\n"
            "func NewRouter(prefix string) *Router {\n"
            "    return &Router{Prefix: prefix}\n"
            "}\n"
        )
        go_syms = {s["name"]: s for s in repo_map.extract_file_symbols(Path("pkg/router.go"), go_src)}
        self.assertEqual(go_syms["Handler"]["kind"], "interface")
        self.assertEqual(go_syms["Router"]["kind"], "struct")
        self.assertEqual(go_syms["RouteID"]["kind"], "type")
        self.assertEqual(go_syms["Dispatch"]["kind"], "method")
        self.assertEqual(go_syms["NewRouter"]["kind"], "function")

        rs_src = (
            "pub trait Storage {\n"
            "    fn load(&self, key: &str) -> Option<String>;\n"
            "}\n\n"
            "pub struct MemStore {\n"
            "    pub count: usize,\n"
            "}\n\n"
            "pub enum StoreError {\n"
            "    NotFound,\n"
            "}\n\n"
            "impl MemStore {\n"
            "    pub fn insert(&mut self, key: String) {}\n"
            "}\n\n"
            "pub fn create_store() -> MemStore {\n"
            "    MemStore { count: 0 }\n"
            "}\n"
        )
        rs_syms = {s["name"]: s for s in repo_map.extract_file_symbols(Path("src/store.rs"), rs_src)}
        self.assertEqual(rs_syms["Storage"]["kind"], "interface")
        self.assertEqual(rs_syms["load"]["kind"], "method")
        self.assertEqual(rs_syms["MemStore"]["kind"], "struct")
        self.assertEqual(rs_syms["StoreError"]["kind"], "type")
        self.assertEqual(rs_syms["insert"]["kind"], "method")
        self.assertEqual(rs_syms["create_store"]["kind"], "function")

        java_src = "public class Billing {\n    public int total(int a) { return a; }\n}\n"
        java_syms = {s["name"]: s for s in repo_map.extract_file_symbols(Path("Billing.java"), java_src)}
        self.assertEqual(java_syms["Billing"]["kind"], "class")
        self.assertEqual(java_syms["total"]["kind"], "method")

        kt_src = "interface Cache {\n    fun get(k: String): String?\n}\nfun bootCache(): Unit {}\n"
        kt_syms = {s["name"]: s for s in repo_map.extract_file_symbols(Path("Cache.kt"), kt_src)}
        self.assertEqual(kt_syms["Cache"]["kind"], "interface")
        self.assertEqual(kt_syms["get"]["kind"], "method")
        self.assertEqual(kt_syms["bootCache"]["kind"], "function")

        c_src = "struct Packet {\n    int len;\n};\nint parse_packet(struct Packet *p) {\n    return p->len;\n}\n"
        c_syms = {s["name"]: s for s in repo_map.extract_file_symbols(Path("net.c"), c_src)}
        self.assertEqual(c_syms["Packet"]["kind"], "struct")
        self.assertEqual(c_syms["parse_packet"]["kind"], "function")

    def test_tree_sitter_backend_is_used_when_available(self) -> None:
        ts_name = _FakeTSNode("type_identifier", "Widget", line=1)
        ts_iface = _FakeTSNode(
            "interface_declaration",
            "export interface Widget {",
            line=1,
            children=[ts_name],
            fields={"name": ts_name},
        )
        fn_name = _FakeTSNode("identifier", "renderWidget", line=4)
        fn_node = _FakeTSNode(
            "function_declaration",
            "export function renderWidget(w: Widget) {",
            line=4,
            children=[fn_name, _FakeTSNode("type_identifier", "Widget", line=4)],
            fields={"name": fn_name},
        )
        root = _FakeTSNode("program", "", children=[ts_iface, fn_node])

        class _FakeParser:
            def parse(self, _src: bytes):
                return types.SimpleNamespace(root_node=root)

        fake_ts = types.ModuleType("tree_sitter")
        fake_tslp = types.ModuleType("tree_sitter_language_pack")
        fake_tslp.get_parser = lambda _lang: _FakeParser()

        with mock.patch.dict(sys.modules, {"tree_sitter": fake_ts, "tree_sitter_language_pack": fake_tslp}):
            self.assertTrue(repo_map.tree_sitter_available())
            syms = repo_map.extract_file_symbols(Path("ui/widget.ts"), "export interface Widget {}\n")
            self.assertEqual([s["name"] for s in syms], ["Widget", "renderWidget"])
            self.assertEqual([s["kind"] for s in syms], ["interface", "function"])


class RepoMapQueryAndRankingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.code = Path(self._tmp.name) / "repo"
        self.code.mkdir()

        # Core module referenced by multiple other modules
        (self.code / "core").mkdir()
        (self.code / "core" / "engine.py").write_text(
            "class CoreEngine:\n"
            "    def execute(self, job: str) -> str:\n"
            "        return job\n\n"
            "def create_engine() -> CoreEngine:\n"
            "    return CoreEngine()\n",
            encoding="utf-8",
        )
        # Consumer modules referencing CoreEngine / create_engine
        (self.code / "api").mkdir()
        (self.code / "api" / "routes.py").write_text(
            "from core.engine import CoreEngine, create_engine\n\n"
            "def handle_request() -> str:\n"
            "    eng = create_engine()\n"
            "    return eng.execute('req')\n",
            encoding="utf-8",
        )
        (self.code / "workers").mkdir()
        (self.code / "workers" / "runner.py").write_text(
            "from core.engine import CoreEngine, create_engine\n\n"
            "class WorkerPool:\n"
            "    def run_all(self, eng: CoreEngine) -> str:\n"
            "        return create_engine().execute('batch')\n",
            encoding="utf-8",
        )
        # Unrelated leaf module in TS
        (self.code / "web").mkdir()
        (self.code / "web" / "theme.ts").write_text(
            "export interface ThemeConfig {\n"
            "  dark: boolean;\n"
            "}\n"
            "export function applyTheme(cfg: ThemeConfig): boolean {\n"
            "  return cfg.dark;\n"
            "}\n",
            encoding="utf-8",
        )
        # Ignored directories and secret files
        (self.code / "node_modules" / "dep").mkdir(parents=True)
        (self.code / "node_modules" / "dep" / "index.js").write_text(
            "export function hiddenDep() { return 1; }\n",
            encoding="utf-8",
        )
        (self.code / ".git").mkdir()
        (self.code / ".git" / "hook.py").write_text("def git_internal(): pass\n", encoding="utf-8")
        (self.code / ".env").write_text("SECRET_KEY=supersecret\n", encoding="utf-8")

    def test_file_outline_and_containment_and_secret_refusal(self) -> None:
        outline = repo_map.file_outline(self.code, "core/engine.py")
        self.assertIn("core/engine.py", outline)
        self.assertIn("L1: [class] class CoreEngine:", outline)
        self.assertIn("L2: [method] def execute(self, job: str) -> str:", outline)
        self.assertIn("L5: [function] def create_engine() -> CoreEngine:", outline)

        with self.assertRaises(ValueError):
            repo_map.file_outline(self.code, "../outside.py")
        with self.assertRaises(ValueError):
            repo_map.file_outline(self.code, "/etc/passwd")
        with self.assertRaises(ValueError):
            repo_map.file_outline(self.code, ".env")
        with self.assertRaises(ValueError):
            repo_map.file_outline(self.code, "node_modules/dep/index.js")
        with self.assertRaises(ValueError):
            repo_map.file_outline(self.code, ".git/hook.py")

    def test_find_symbol_exact_prefix_case_insensitive_and_ignores(self) -> None:
        exact = repo_map.find_symbol(self.code, "CoreEngine")
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["path"], "core/engine.py")
        self.assertEqual(exact[0]["kind"], "class")
        self.assertEqual(exact[0]["line"], 1)

        # Case-insensitive & prefix fallback across languages
        ci_prefix = repo_map.find_symbol(self.code, "applyt")
        self.assertEqual(len(ci_prefix), 1)
        self.assertEqual(ci_prefix[0]["name"], "applyTheme")
        self.assertEqual(ci_prefix[0]["path"], "web/theme.ts")

        # Ignored dirs are never searched
        self.assertEqual(repo_map.find_symbol(self.code, "hiddenDep"), [])
        self.assertEqual(repo_map.find_symbol(self.code, "git_internal"), [])

        # Limit is respected
        limited = repo_map.find_symbol(self.code, "c", limit=1)
        self.assertEqual(len(limited), 1)

    def test_build_repo_map_ranks_by_reference_graph_focus_query_and_budget(self) -> None:
        base = repo_map.build_repo_map(self.code, max_chars=3500)
        self.assertEqual(base["files_scanned"], 4)
        self.assertIn(base["engine"], {"stdlib", "tree-sitter"})
        self.assertLessEqual(len(base["markdown"]), 3500)
        paths = [item["path"] for item in base["items"]]
        # CoreEngine is referenced by both api/routes.py and workers/runner.py -> ranks #1
        self.assertEqual(paths[0], "core/engine.py")
        self.assertGreaterEqual(base["items"][0]["in_degree"], 2)

        # Focus path boost pushes web/theme.ts to #1
        focused = repo_map.build_repo_map(self.code, focus_paths=["web/theme.ts"], max_chars=3500)
        self.assertEqual(focused["items"][0]["path"], "web/theme.ts")

        # Query term boost promotes matching symbol file
        queried = repo_map.build_repo_map(self.code, query_terms=["applyTheme"], max_chars=3500)
        self.assertEqual(queried["items"][0]["path"], "web/theme.ts")

        # Tight budget strictly caps markdown length
        tight = repo_map.build_repo_map(self.code, max_chars=220)
        self.assertLessEqual(len(tight["markdown"]), 220)
        self.assertTrue(tight["markdown"].startswith("## Repository Map"))

        tiny = repo_map.build_repo_map(self.code, max_chars=30)
        self.assertLessEqual(len(tiny["markdown"]), 30)


class NonPythonDriftTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        _init_store(self.root)
        self.code = self.root / "checkout"
        (self.code / "src").mkdir(parents=True)
        (self.code / "pkg").mkdir(parents=True)

        (self.code / "src" / "app.ts").write_text(
            "export interface AuthState { ok: boolean; }\n"
            "export class AuthClient {\n"
            "  login(): boolean { return true; }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.code / "src" / "view.tsx").write_text(
            "export function DashboardView() { return null; }\n",
            encoding="utf-8",
        )
        (self.code / "src" / "util.mjs").write_text(
            "export function formatBytes(n) { return String(n); }\n",
            encoding="utf-8",
        )
        (self.code / "pkg" / "server.go").write_text(
            "package pkg\ntype Server struct{}\nfunc (s *Server) Start() error { return nil }\n",
            encoding="utf-8",
        )
        (self.code / "src" / "engine.rs").write_text(
            "pub struct Runner;\nimpl Runner {\n    pub fn execute(&self) {}\n}\n",
            encoding="utf-8",
        )
        (self.root / "context/repos/poly.md").write_text(
            frontmatter.dumps(
                {
                    "id": "repo-poly",
                    "type": "repo",
                    "title": "Polyglot",
                    "kind": "own",
                    "status": "active",
                    "code_path": str(self.code),
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Polyglot repo.\n",
            ),
            encoding="utf-8",
        )

    def test_valid_non_python_symbol_citations_pass(self) -> None:
        (self.root / "context/documents/arch.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-arch",
                    "type": "document",
                    "title": "Architecture",
                    "repo": "repo-poly",
                    "status": "active",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                (
                    "Uses `src/app.ts:AuthClient`, `src/app.ts:AuthState`, `src/view.tsx:DashboardView`, "
                    "`src/util.mjs:formatBytes`, `pkg/server.go:Server`, `pkg/server.go:Start`, "
                    "`src/engine.rs:Runner`, and `src/engine.rs:execute`.\n"
                ),
            ),
            encoding="utf-8",
        )
        self.assertEqual(drift.check_drift(self.root), [])

    def test_missing_non_python_symbol_citations_flag_dead_symbol(self) -> None:
        (self.root / "context/documents/stale-poly.md").write_text(
            frontmatter.dumps(
                {
                    "id": "document-stale-poly",
                    "type": "document",
                    "title": "Stale Poly",
                    "repo": "repo-poly",
                    "status": "active",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                (
                    "Old refs: `src/app.ts:GhostClient`, `src/view.tsx:DeletedWidget`, "
                    "`pkg/server.go:OldServe`, `src/engine.rs:MissingEngine`.\n"
                ),
            ),
            encoding="utf-8",
        )
        findings = drift.check_drift(self.root)
        self.assertEqual(len(findings), 4)
        self.assertTrue(all(f["kind"] == "dead-symbol" for f in findings))
        messages = "\n".join(f["message"] for f in findings)
        for sym in ("GhostClient", "DeletedWidget", "OldServe", "MissingEngine"):
            self.assertIn(sym, messages)


class TestQualityTreeSitterAstTests(unittest.TestCase):
    def test_js_go_rust_ast_inspection_when_tree_sitter_mocked(self) -> None:
        # Build a JS AST with one hollow test block and one tautological test block
        hollow_cb = _FakeTSNode("arrow_function", "() => { run(); }", children=[])
        hollow_args = _FakeTSNode(
            "arguments",
            "('hollow', () => { run(); })",
            children=[_FakeTSNode("string", "'hollow'"), hollow_cb],
        )
        hollow_call = _FakeTSNode(
            "call_expression",
            "test('hollow', () => { run(); })",
            children=[_FakeTSNode("identifier", "test"), hollow_args],
            fields={"function": _FakeTSNode("identifier", "test"), "arguments": hollow_args},
        )

        # Tautological expect(true).toBe(true)
        exp_args = _FakeTSNode("arguments", "(true)", children=[_FakeTSNode("true", "true")])
        exp_call = _FakeTSNode(
            "call_expression",
            "expect(true)",
            children=[_FakeTSNode("identifier", "expect"), exp_args],
            fields={"function": _FakeTSNode("identifier", "expect"), "arguments": exp_args},
        )
        member_fn = _FakeTSNode(
            "member_expression",
            "expect(true).toBe",
            children=[exp_call, _FakeTSNode("property_identifier", "toBe")],
            fields={"object": exp_call, "property": _FakeTSNode("property_identifier", "toBe")},
        )
        tobe_args = _FakeTSNode("arguments", "(true)", children=[_FakeTSNode("true", "true")])
        tobe_call = _FakeTSNode(
            "call_expression",
            "expect(true).toBe(true)",
            children=[member_fn, tobe_args],
            fields={"function": member_fn, "arguments": tobe_args},
        )
        taut_cb = _FakeTSNode("arrow_function", "() => { expect(true).toBe(true); }", children=[tobe_call])
        taut_args = _FakeTSNode(
            "arguments",
            "('taut', () => { expect(true).toBe(true); })",
            children=[_FakeTSNode("string", "'taut'"), taut_cb],
        )
        taut_call = _FakeTSNode(
            "call_expression",
            "test('taut', () => { expect(true).toBe(true); })",
            children=[_FakeTSNode("identifier", "test"), taut_args],
            fields={"function": _FakeTSNode("identifier", "test"), "arguments": taut_args},
        )
        js_root = _FakeTSNode("program", "", children=[hollow_call, taut_call])

        # Go AST with hollow TestEmpty
        go_fn = _FakeTSNode(
            "function_declaration",
            "func TestEmpty(t *testing.T) {}",
            fields={
                "name": _FakeTSNode("identifier", "TestEmpty"),
                "parameters": _FakeTSNode("parameter_list", "(t *testing.T)"),
                "body": _FakeTSNode("block", "{}"),
            },
        )
        go_root = _FakeTSNode("source_file", "", children=[go_fn])

        # Rust AST with #[test] fn bad_rs() { assert!(true); }
        rs_macro = _FakeTSNode(
            "macro_invocation",
            "assert!(true)",
            fields={"macro": _FakeTSNode("identifier", "assert")},
        )
        rs_fn = _FakeTSNode(
            "function_item",
            "fn bad_rs() { assert!(true); }",
            fields={
                "name": _FakeTSNode("identifier", "bad_rs"),
                "body": _FakeTSNode("block", "{ assert!(true); }", children=[rs_macro]),
            },
        )
        rs_root = _FakeTSNode(
            "source_file",
            "",
            children=[_FakeTSNode("attribute_item", "#[test]"), rs_fn],
        )

        roots = {"typescript": js_root, "go": go_root, "rust": rs_root}

        class _FakeParser:
            def __init__(self, lang: str) -> None:
                self._lang = lang

            def parse(self, _src: bytes):
                return types.SimpleNamespace(root_node=roots[self._lang])

        fake_ts = types.ModuleType("tree_sitter")
        fake_tslp = types.ModuleType("tree_sitter_language_pack")
        fake_tslp.get_parser = lambda lang: _FakeParser(lang)

        with mock.patch.dict(sys.modules, {"tree_sitter": fake_ts, "tree_sitter_language_pack": fake_tslp}):
            js_hits = test_quality.check_test_file("src/a.spec.ts", "test('hollow', () => {});")
            self.assertEqual([h["rule"] for h in js_hits], ["hollow-test", "tautological-assert"])

            go_hits = test_quality.check_test_file("pkg/a_test.go", "func TestEmpty(t *testing.T) {}")
            self.assertEqual([h["rule"] for h in go_hits], ["hollow-test"])
            self.assertEqual(go_hits[0]["function"], "TestEmpty")

            rs_hits = test_quality.check_test_file("tests/a_test.rs", "#[test]\nfn bad_rs() { assert!(true); }")
            self.assertEqual([h["rule"] for h in rs_hits], ["tautological-assert"])
            self.assertEqual(rs_hits[0]["function"], "bad_rs")


class LspClientTests(unittest.TestCase):
    def test_content_length_framing_roundtrip_and_multibyte_and_partial(self) -> None:
        m1 = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"note": "café 🚀"}}
        m2 = {"jsonrpc": "2.0", "method": "initialized", "params": {}}
        raw1 = lsp.encode_lsp_message(m1)
        raw2 = lsp.encode_lsp_message(m2)
        self.assertTrue(raw1.startswith(b"Content-Length: "))
        self.assertIn(b"\r\n\r\n", raw1)

        decoded = lsp.decode_lsp_messages(raw1 + raw2)
        self.assertEqual(decoded, [m1, m2])

        # Extra Content-Type header + truncated trailing frame handled safely
        extra = (
            b"Content-Length: 27\r\n"
            b"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n"
            b'{"jsonrpc":"2.0","id":99}\r\n'
        )
        # Re-encode accurately with Content-Type header
        body = b'{"jsonrpc":"2.0","id":99}'
        extra = (
            f"Content-Length: {len(body)}\r\n"
            "Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n"
        ).encode("ascii") + body + b"Content-Length: 500\r\n\r\n{\"partial\": true"
        self.assertEqual(lsp.decode_lsp_messages(extra), [{"jsonrpc": "2.0", "id": 99}])

    def test_collect_diagnostics_unavailable_when_binary_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            (code / "app.py").write_text("x: int = 'bad'\n", encoding="utf-8")
            with mock.patch("ctx.lsp.shutil.which", return_value=None):
                res = lsp.collect_diagnostics(code, ["app.py"])
            self.assertFalse(res["available"])
            self.assertEqual(res["server"], "pyright-langserver")
            self.assertEqual(res["diagnostics"], [])

    def test_collect_diagnostics_full_protocol_via_mock_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp)
            (code / "src").mkdir()
            ts_file = code / "src" / "main.ts"
            ts_file.write_text("const count: number = 'oops';\n", encoding="utf-8")
            (code / ".env").write_text("SECRET=1\n", encoding="utf-8")

            seen_cmds: list[list[str]] = []
            seen_methods: list[str] = []

            def fake_runner(cmd: list[str], stdin_bytes: bytes, cwd: Path, timeout: float) -> bytes:
                seen_cmds.append(cmd)
                self.assertEqual(cwd, code.resolve())
                self.assertGreater(timeout, 0)
                incoming = lsp.decode_lsp_messages(stdin_bytes)
                seen_methods.extend(str(m.get("method") or "") for m in incoming)

                did_open = [m for m in incoming if m.get("method") == "textDocument/didOpen"]
                self.assertEqual(len(did_open), 1)
                doc_uri = did_open[0]["params"]["textDocument"]["uri"]
                self.assertEqual(did_open[0]["params"]["textDocument"]["languageId"], "typescript")

                responses = [
                    {"jsonrpc": "2.0", "id": 1, "result": {"capabilities": {}}},
                    {
                        "jsonrpc": "2.0",
                        "method": "textDocument/publishDiagnostics",
                        "params": {
                            "uri": doc_uri,
                            "diagnostics": [
                                {
                                    "range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 11}},
                                    "severity": 1,
                                    "message": "Type 'string' is not assignable to type 'number'.",
                                },
                                {
                                    "range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 11}},
                                    "severity": 2,
                                    "message": "'count' is declared but its value is never read.",
                                },
                            ],
                        },
                    },
                    {"jsonrpc": "2.0", "id": 2, "result": None},
                ]
                return b"".join(lsp.encode_lsp_message(r) for r in responses)

            res = lsp.collect_diagnostics(
                code,
                ["src/main.ts", ".env", "../escape.ts"],
                runner=fake_runner,
                timeout=5.0,
            )
            self.assertTrue(res["available"])
            self.assertEqual(res["server"], "typescript-language-server")
            self.assertEqual(seen_cmds, [lsp.LSP_SERVERS[".ts"]])
            self.assertEqual(
                seen_methods,
                ["initialize", "initialized", "textDocument/didOpen", "shutdown", "exit"],
            )
            self.assertEqual(len(res["diagnostics"]), 2)
            self.assertEqual(
                res["diagnostics"][0],
                {
                    "path": "src/main.ts",
                    "line": 1,
                    "severity": "error",
                    "message": "Type 'string' is not assignable to type 'number'.",
                },
            )
            self.assertEqual(res["diagnostics"][1]["severity"], "warning")


if __name__ == "__main__":
    unittest.main()
