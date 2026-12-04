"""Deterministic test-quality gate closing hollow-test and tautological-assert loopholes.

A new test that merely imports a newly created module or runs ``assert True``
fails on the base commit with ``ImportError`` and passes on the branch without
testing any behavior. This module inspects test files (Python via ``ast``, plus
JS/TS, Go, and Rust via structural heuristics) and unified diffs so both
``stead build`` and ``stead review`` reject hollow tests before trusting them.
"""

from __future__ import annotations

import ast
import importlib
import re
import textwrap
from pathlib import Path

from ctx import objects, repo_map, safety


class TestQualityError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


_SKIP_DECORATOR_PREFIXES = (
    "unittest.skip",
    "pytest.mark.skip",
    "skip",
    "skipIf",
    "skipUnless",
    "skipif",
)

_ASSERT_CALL_METHODS = frozenset({
    "raises",
    "warns",
    "fail",
    "assert_called",
    "assert_called_once",
    "assert_called_with",
    "assert_called_once_with",
    "assert_any_call",
    "assert_has_calls",
    "assert_not_called",
})

_JS_EXTENSIONS = frozenset({".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"})

_JS_TEST_BLOCK_RE = re.compile(r"\b(?:test|it)\s*\(")
_JS_ASSERT_RE = re.compile(
    r"(?:\bassert\b|\bexpect\s*\(|\.\s*rejects\b|\.\s*throws\b|\bshould\s*\.)"
)
_JS_TAUTOLOGY_RE = re.compile(
    r"(?:"
    r"expect\s*\(\s*(?:true|false|1|0|\"[^\"]*\"|'[^']*')\s*\)\s*\.\s*(?:toBe|toEqual|toStrictEqual)\s*\(\s*(?:true|false|1|0|\"[^\"]*\"|'[^']*')\s*\)"
    r"|assert\s*\.\s*(?:ok|assert)\s*\(\s*(?:true|1|\"[^\"]*\"|'[^']*')\s*(?:,|\))"
    r"|assert\s*\(\s*(?:true|1)\s*(?:,|\))"
    r"|assert\s*\.\s*(?:equal|strictEqual|deepEqual|deepStrictEqual)\s*\(\s*(?:true|false|\d+|\"[^\"]*\"|'[^']*')\s*,\s*(?:true|false|\d+|\"[^\"]*\"|'[^']*')\s*(?:,|\))"
    r")"
)

_GO_TEST_FN_RE = re.compile(r"\bfunc\s+(Test[A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{")
_GO_NON_TEST_FN_RE = re.compile(r"\bfunc\s+(?:Benchmark|Example|Fuzz)[A-Za-z0-9_]*\s*\(")
_GO_ASSERT_RE = re.compile(r"(?:\bassert\b|\brequire\s*\.)")

_RUST_TEST_ATTR_RE = re.compile(r"#\[(?:\w+::)*test\b[^\]]*\]")
_RUST_FN_RE = re.compile(r"(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_RUST_ASSERT_RE = re.compile(r"\b(?:debug_)?assert(?:_eq|_ne)?\s*!")
_RUST_TAUTOLOGY_RE = re.compile(
    r"(?:"
    r"\bassert!\s*\(\s*true\s*(?:,|\))"
    r"|\bassert_eq!\s*\(\s*(?:true|false|\d+|\"[^\"]*\")\s*,\s*(?:true|false|\d+|\"[^\"]*\")\s*(?:,|\))"
    r")"
)


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _is_skipped_test(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for dec in fn.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        name = _dotted_name(target)
        if not name:
            continue
        if any(name == p or name.startswith(p) or name.endswith("." + p) for p in _SKIP_DECORATOR_PREFIXES):
            return True
    return False


def _is_truthy_constant(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return isinstance(node.operand, ast.Constant) and not bool(node.operand.value)
    if isinstance(node, ast.BoolOp) and node.values:
        return all(_is_truthy_constant(v) for v in node.values)
    return False


def _is_tautological_assert(node: ast.Assert) -> bool:
    test = node.test
    if _is_truthy_constant(test):
        return True
    if isinstance(test, ast.Compare):
        return isinstance(test.left, ast.Constant) and all(
            isinstance(c, ast.Constant) for c in test.comparators
        )
    return False


def _is_tautological_assert_call(node: ast.Call, method_name: str) -> bool:
    short = method_name.rsplit(".", 1)[-1]
    if short == "assertTrue":
        arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "expr"), None)
        return arg is not None and _is_truthy_constant(arg)
    if short == "assertFalse":
        arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "expr"), None)
        return isinstance(arg, ast.Constant) and not bool(arg.value)
    if short in {"assertEqual", "assertNotEqual", "assertIs", "assertIsNot", "assertIn", "assertNotIn"}:
        if len(node.args) >= 2:
            return isinstance(node.args[0], ast.Constant) and isinstance(node.args[1], ast.Constant)
        kw_vals = [k.value for k in node.keywords if k.arg in {"first", "second", "member", "container"}]
        if len(kw_vals) >= 2:
            return isinstance(kw_vals[0], ast.Constant) and isinstance(kw_vals[1], ast.Constant)
    if short == "assertIsNone":
        arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "obj"), None)
        return isinstance(arg, ast.Constant) and arg.value is None
    return False


def _is_assertion_call(node: ast.Call) -> tuple[bool, bool]:
    """Return ``(is_assertion_call, is_tautological)`` for a Python ``ast.Call``."""
    dotted = _dotted_name(node.func)
    if not dotted:
        return False, False
    short = dotted.rsplit(".", 1)[-1]
    is_unittest_or_helper = (
        short.startswith("assert")
        or dotted in {"pytest.raises", "pytest.warns", "pytest.fail"}
        or short in _ASSERT_CALL_METHODS and ("pytest" in dotted or "mock" in dotted or short.startswith("assert_"))
    )
    if not is_unittest_or_helper:
        return False, False
    if _is_tautological_assert_call(node, dotted):
        return True, True
    return True, False


def _collect_python_functions(
    stmts: list[ast.stmt],
) -> tuple[list[ast.FunctionDef | ast.AsyncFunctionDef], dict[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Collect test_* functions/methods and non-test local helpers without descending into function bodies."""
    test_fns: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    helpers: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def _visit_block(body: list[ast.stmt]) -> None:
        for stmt in body:
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                if stmt.name.startswith("test"):
                    test_fns.append(stmt)
                else:
                    helpers.setdefault(stmt.name, stmt)
            elif isinstance(stmt, ast.ClassDef):
                _visit_block(stmt.body)
            elif isinstance(stmt, ast.If):
                _visit_block(stmt.body)
                _visit_block(stmt.orelse)
            elif isinstance(stmt, ast.Try | ast.TryStar):
                _visit_block(stmt.body)
                for h in stmt.handlers:
                    _visit_block(h.body)
                _visit_block(stmt.orelse)
                _visit_block(stmt.finalbody)
            elif isinstance(stmt, ast.With | ast.AsyncWith):
                _visit_block(stmt.body)

    _visit_block(stmts)
    return test_fns, helpers


def _analyze_python_fn(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    helpers: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    visited: set[int] | None = None,
) -> tuple[int, bool]:
    """Return ``(meaningful_assertions, saw_tautology)`` for a Python function body."""
    seen = set() if visited is None else visited
    fn_id = id(fn)
    if fn_id in seen:
        return 0, False
    seen.add(fn_id)

    meaningful = 0
    saw_tautology = False
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            if _is_tautological_assert(node):
                saw_tautology = True
            else:
                meaningful += 1
        elif isinstance(node, ast.Call):
            is_assert, is_taut = _is_assertion_call(node)
            if is_assert:
                if is_taut:
                    saw_tautology = True
                else:
                    meaningful += 1
            else:
                dotted = _dotted_name(node.func)
                short = dotted.rsplit(".", 1)[-1] if dotted else ""
                helper = helpers.get(short)
                if helper is not None:
                    h_meaningful, h_taut = _analyze_python_fn(helper, helpers, seen)
                    meaningful += h_meaningful
                    saw_tautology = saw_tautology or h_taut
    return meaningful, saw_tautology


def _check_python_tests(
    rel_path: str,
    text: str,
    *,
    require_test_functions: bool = True,
) -> list[dict]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    test_fns, helpers = _collect_python_functions(tree.body)
    if not test_fns:
        if require_test_functions:
            return [{
                "path": rel_path,
                "rule": "no-test-functions",
                "message": "test file defines no test_* functions or methods",
            }]
        return []

    findings: list[dict] = []
    for fn in test_fns:
        if _is_skipped_test(fn):
            continue
        meaningful, saw_tautology = _analyze_python_fn(fn, helpers)
        if saw_tautology:
            findings.append({
                "path": rel_path,
                "function": fn.name,
                "rule": "tautological-assert",
                "message": (
                    f"{fn.name} uses a tautological constant assertion "
                    "(always true regardless of the code under test)"
                ),
            })
        elif meaningful == 0:
            findings.append({
                "path": rel_path,
                "function": fn.name,
                "rule": "hollow-test",
                "message": (
                    f"{fn.name} contains no meaningful assertions "
                    "(an import or unasserted call can pass fail-before via ImportError "
                    "without testing behavior)"
                ),
            })
    return findings


def _extract_brace_block(text: str, open_brace_idx: int) -> str:
    """Return substring from ``open_brace_idx`` through its matching ``}``."""
    depth = 0
    i = open_brace_idx
    n = len(text)
    in_str = ""
    in_line_comment = False
    in_block_comment = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 1
        elif in_str:
            if ch == "\\" and in_str != "`":
                i += 1
            elif ch == in_str:
                in_str = ""
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                i += 1
            elif ch in ('"', "'", "`"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[open_brace_idx:i + 1]
        i += 1
    return text[open_brace_idx:]


_TS_LITERAL_TYPES = frozenset({
    "true",
    "false",
    "number",
    "string",
    "template_string",
    "null",
    "undefined",
})
_TS_JS_TEST_CALLS = frozenset({
    "test",
    "it",
    "test.only",
    "it.only",
    "test.concurrent",
    "it.concurrent",
    "Deno.test",
})
_TS_JS_SKIP_CALLS = frozenset({
    "test.skip",
    "it.skip",
    "test.todo",
    "it.todo",
})
_TS_GO_FAIL_METHODS = frozenset({"Error", "Errorf", "Fatal", "Fatalf", "Fail", "FailNow"})
_TS_RUST_ASSERT_MACROS = frozenset({
    "assert",
    "assert_eq",
    "assert_ne",
    "debug_assert",
    "debug_assert_eq",
    "debug_assert_ne",
})


def _parse_tree_sitter(rel_path: str, text: str):
    """Parse ``text`` via optional ``tree_sitter_language_pack``, returning ``(root, bytes)`` or ``(None, b'')``."""
    if not repo_map.tree_sitter_available():
        return None, b""
    ext = Path(rel_path).suffix.casefold()
    lang = repo_map.TREE_SITTER_LANGUAGES.get(ext)
    if not lang:
        return None, b""
    try:
        tslp = importlib.import_module("tree_sitter_language_pack")
        get_parser = getattr(tslp, "get_parser", None)
        if get_parser is None:
            return None, b""
        parser = get_parser(lang)
        if parser is None:
            return None, b""
        src = text.encode("utf-8", errors="replace")
        tree = parser.parse(src)
        root = getattr(tree, "root_node", None)
        if root is None or getattr(root, "has_error", False):
            return None, b""
        return root, src
    except Exception:
        return None, b""


def _ts_text(node, src: bytes) -> str:
    raw = getattr(node, "text", None)
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        return raw
    start = getattr(node, "start_byte", 0)
    end = getattr(node, "end_byte", 0)
    return src[start:end].decode("utf-8", errors="replace")


def _ts_walk(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        children = getattr(cur, "children", ())
        if children:
            stack.extend(reversed(children))


def _ts_call_args(call_node) -> list:
    args_node = call_node.child_by_field_name("arguments")
    if args_node is None:
        return []
    return [
        ch for ch in getattr(args_node, "children", ())
        if getattr(ch, "is_named", True) and ch.type not in {"(", ")", ","}
    ]


def _ts_is_js_literal(node) -> bool:
    if node is None:
        return False
    ntype = getattr(node, "type", "")
    if ntype in _TS_LITERAL_TYPES:
        return True
    if ntype == "parenthesized_expression":
        named = [c for c in getattr(node, "children", ()) if getattr(c, "is_named", True)]
        return len(named) == 1 and _ts_is_js_literal(named[0])
    return False


def _ts_analyze_js_scope(scope_node, src: bytes) -> tuple[int, bool]:
    meaningful = 0
    saw_tautology = False
    for node in _ts_walk(scope_node):
        if getattr(node, "type", "") != "call_expression":
            continue
        fn_node = node.child_by_field_name("function")
        if fn_node is None:
            continue
        fn_txt = re.sub(r"\s+", "", _ts_text(fn_node, src))
        args = _ts_call_args(node)

        # expect(x).toBe(y) / toEqual / toStrictEqual
        if fn_node.type == "member_expression":
            prop = fn_node.child_by_field_name("property")
            obj = fn_node.child_by_field_name("object")
            prop_txt = _ts_text(prop, src).strip() if prop is not None else ""
            if obj is not None and obj.type == "call_expression":
                inner_fn = obj.child_by_field_name("function")
                inner_txt = re.sub(r"\s+", "", _ts_text(inner_fn, src)) if inner_fn is not None else ""
                if inner_txt == "expect" and prop_txt in {"toBe", "toEqual", "toStrictEqual"}:
                    inner_args = _ts_call_args(obj)
                    if inner_args and args and _ts_is_js_literal(inner_args[0]) and _ts_is_js_literal(args[0]):
                        saw_tautology = True
                    else:
                        meaningful += 1
                    continue

        if fn_txt in {"assert", "assert.ok", "assert.assert"}:
            if args and _ts_is_js_literal(args[0]):
                val_txt = _ts_text(args[0], src).strip()
                if val_txt in {"true", "1"} or (
                    len(val_txt) >= 3 and val_txt[0] in {"'", '"'} and val_txt[0] == val_txt[-1]
                ):
                    saw_tautology = True
                    continue
            meaningful += 1
        elif fn_txt in {"assert.equal", "assert.strictEqual", "assert.deepEqual", "assert.deepStrictEqual"}:
            if len(args) >= 2 and _ts_is_js_literal(args[0]) and _ts_is_js_literal(args[1]):
                saw_tautology = True
            else:
                meaningful += 1
        elif fn_txt == "expect" or fn_txt.startswith("assert.") or ".throws" in fn_txt or ".rejects" in fn_txt or ".should." in fn_txt:
            meaningful += 1
    return meaningful, saw_tautology


def _check_js_tests_ast(rel_path: str, root, src: bytes) -> list[dict]:
    test_blocks: list[tuple[str, object]] = []
    skipped_blocks = 0
    for node in _ts_walk(root):
        if getattr(node, "type", "") != "call_expression":
            continue
        fn_node = node.child_by_field_name("function")
        if fn_node is None:
            continue
        fn_txt = re.sub(r"\s+", "", _ts_text(fn_node, src))
        if fn_txt in _TS_JS_SKIP_CALLS:
            skipped_blocks += 1
            continue
        if fn_txt in _TS_JS_TEST_CALLS:
            args = _ts_call_args(node)
            name = ""
            cb = None
            for arg in args:
                if not name and arg.type in {"string", "template_string"}:
                    name = _ts_text(arg, src).strip("\"'` ")
                elif arg.type in {"arrow_function", "function_expression", "function"}:
                    cb = arg
            test_blocks.append((name, cb if cb is not None else node))

    if not test_blocks:
        if skipped_blocks:
            return []
        meaningful, saw_tautology = _ts_analyze_js_scope(root, src)
        if saw_tautology:
            return [{
                "path": rel_path,
                "rule": "tautological-assert",
                "message": "JS/TS test uses a tautological constant assertion",
            }]
        if meaningful == 0:
            return [{
                "path": rel_path,
                "rule": "hollow-test",
                "message": "JS/TS test file contains no test blocks or assertions",
            }]
        return []

    findings: list[dict] = []
    for name, scope in test_blocks:
        meaningful, saw_tautology = _ts_analyze_js_scope(scope, src)
        if saw_tautology:
            item = {
                "path": rel_path,
                "rule": "tautological-assert",
                "message": "JS/TS test uses a tautological constant assertion",
            }
            if name:
                item["function"] = name
            findings.append(item)
        elif meaningful == 0:
            item = {
                "path": rel_path,
                "rule": "hollow-test",
                "message": "JS/TS test block(s) contain no assert/expect/rejects/throws calls",
            }
            if name:
                item["function"] = name
            findings.append(item)
    return findings


def _check_go_tests_ast(
    rel_path: str,
    root,
    src: bytes,
    *,
    require_test_functions: bool = True,
) -> list[dict]:
    test_fns: list[tuple[str, str, object]] = []
    has_non_test = False
    for node in _ts_walk(root):
        if getattr(node, "type", "") != "function_declaration":
            continue
        name_node = node.child_by_field_name("name")
        if name_node is None:
            continue
        fn_name = _ts_text(name_node, src).strip()
        if fn_name.startswith(("Benchmark", "Example", "Fuzz")):
            has_non_test = True
            continue
        if not fn_name.startswith("Test"):
            continue
        params_node = node.child_by_field_name("parameters")
        params_txt = _ts_text(params_node, src) if params_node is not None else ""
        t_param = "t"
        t_match = re.search(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+\*testing\.\w+", params_txt)
        if t_match:
            t_param = t_match.group(1)
        body = node.child_by_field_name("body")
        if body is not None:
            test_fns.append((fn_name, t_param, body))

    if not test_fns:
        if require_test_functions and not has_non_test:
            return [{
                "path": rel_path,
                "rule": "no-test-functions",
                "message": "Go test file defines no func Test* functions",
            }]
        return []

    findings: list[dict] = []
    for fn_name, t_param, body in test_fns:
        has_assert = False
        for node in _ts_walk(body):
            if getattr(node, "type", "") != "call_expression":
                continue
            fn_node = node.child_by_field_name("function")
            if fn_node is None:
                continue
            call_txt = re.sub(r"\s+", "", _ts_text(fn_node, src))
            if "." in call_txt:
                recv, method = call_txt.rsplit(".", 1)
                if recv == t_param and method in _TS_GO_FAIL_METHODS:
                    has_assert = True
                    break
                if recv.endswith("assert") or recv.endswith("require"):
                    has_assert = True
                    break
            elif call_txt == "assert":
                has_assert = True
                break
        if not has_assert:
            findings.append({
                "path": rel_path,
                "function": fn_name,
                "rule": "hollow-test",
                "message": (
                    f"{fn_name} contains no t.Error/t.Fatal/t.Fail/assert/require calls"
                ),
            })
    return findings


def _check_rust_tests_ast(
    rel_path: str,
    root,
    src: bytes,
    *,
    require_test_functions: bool = True,
) -> list[dict]:
    test_fns: list[tuple[str, object, bool]] = []
    for parent in _ts_walk(root):
        children = list(getattr(parent, "children", ()))
        if not children:
            continue
        pending_attrs: list[str] = []
        for ch in children:
            ctype = getattr(ch, "type", "")
            if ctype == "attribute_item":
                pending_attrs.append(_ts_text(ch, src))
            elif ctype == "function_item":
                attrs_joined = "\n".join(pending_attrs)
                pending_attrs = []
                if _RUST_TEST_ATTR_RE.search(attrs_joined):
                    name_node = ch.child_by_field_name("name")
                    fn_name = _ts_text(name_node, src).strip() if name_node is not None else ""
                    body = ch.child_by_field_name("body")
                    if fn_name and body is not None:
                        test_fns.append((fn_name, body, "should_panic" in attrs_joined))
            elif ctype not in {"line_comment", "block_comment"}:
                pending_attrs = []

    if not test_fns:
        if require_test_functions:
            return [{
                "path": rel_path,
                "rule": "no-test-functions",
                "message": "Rust test file defines no #[test] functions",
            }]
        return []

    findings: list[dict] = []
    for fn_name, body, should_panic in test_fns:
        if should_panic:
            continue
        has_assert = False
        saw_tautology = False
        for node in _ts_walk(body):
            if getattr(node, "type", "") != "macro_invocation":
                continue
            macro_node = node.child_by_field_name("macro")
            macro_name = _ts_text(macro_node, src).strip().rsplit("::", 1)[-1] if macro_node is not None else ""
            if macro_name in _TS_RUST_ASSERT_MACROS:
                macro_txt = _ts_text(node, src)
                if _RUST_TAUTOLOGY_RE.search(macro_txt):
                    saw_tautology = True
                else:
                    has_assert = True
        if saw_tautology:
            findings.append({
                "path": rel_path,
                "function": fn_name,
                "rule": "tautological-assert",
                "message": f"{fn_name} uses a tautological constant assertion",
            })
        elif not has_assert:
            findings.append({
                "path": rel_path,
                "function": fn_name,
                "rule": "hollow-test",
                "message": f"{fn_name} contains no assert!/assert_eq!/assert_ne!/#[should_panic]",
            })
    return findings


def _check_js_tests(rel_path: str, text: str) -> list[dict]:
    root, src = _parse_tree_sitter(rel_path, text)
    if root is not None:
        return _check_js_tests_ast(rel_path, root, src)
    has_blocks = bool(_JS_TEST_BLOCK_RE.search(text))
    if _JS_TAUTOLOGY_RE.search(text):
        return [{
            "path": rel_path,
            "rule": "tautological-assert",
            "message": "JS/TS test uses a tautological constant assertion",
        }]
    if not _JS_ASSERT_RE.search(text):
        if has_blocks:
            return [{
                "path": rel_path,
                "rule": "hollow-test",
                "message": "JS/TS test block(s) contain no assert/expect/rejects/throws calls",
            }]
        return [{
            "path": rel_path,
            "rule": "hollow-test",
            "message": "JS/TS test file contains no test blocks or assertions",
        }]
    return []


def _check_go_tests(rel_path: str, text: str, *, require_test_functions: bool = True) -> list[dict]:
    root, src = _parse_tree_sitter(rel_path, text)
    if root is not None:
        return _check_go_tests_ast(rel_path, root, src, require_test_functions=require_test_functions)
    matches = list(_GO_TEST_FN_RE.finditer(text))
    if not matches:
        if require_test_functions and not _GO_NON_TEST_FN_RE.search(text):
            return [{
                "path": rel_path,
                "rule": "no-test-functions",
                "message": "Go test file defines no func Test* functions",
            }]
        return []
    findings: list[dict] = []
    for m in matches:
        fn_name = m.group(1)
        params = m.group(2)
        t_param = "t"
        t_match = re.search(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+\*testing\.\w+", params)
        if t_match:
            t_param = t_match.group(1)
        body = _extract_brace_block(text, m.end() - 1)
        t_call_re = re.compile(
            rf"\b{re.escape(t_param)}\s*\.\s*(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\b"
        )
        if not t_call_re.search(body) and not _GO_ASSERT_RE.search(body):
            findings.append({
                "path": rel_path,
                "function": fn_name,
                "rule": "hollow-test",
                "message": (
                    f"{fn_name} contains no t.Error/t.Fatal/t.Fail/assert/require calls"
                ),
            })
    return findings


def _check_rust_tests(rel_path: str, text: str, *, require_test_functions: bool = True) -> list[dict]:
    root, src = _parse_tree_sitter(rel_path, text)
    if root is not None:
        return _check_rust_tests_ast(rel_path, root, src, require_test_functions=require_test_functions)
    attr_matches = list(_RUST_TEST_ATTR_RE.finditer(text))
    if not attr_matches:
        if require_test_functions:
            return [{
                "path": rel_path,
                "rule": "no-test-functions",
                "message": "Rust test file defines no #[test] functions",
            }]
        return []
    findings: list[dict] = []
    for m in attr_matches:
        after = text[m.end():]
        fn_m = _RUST_FN_RE.search(after)
        if not fn_m:
            continue
        between = after[:fn_m.start()]
        if "should_panic" in between:
            continue
        fn_name = fn_m.group(1)
        brace_idx = text.find("{", m.end() + fn_m.end())
        if brace_idx < 0:
            continue
        body = _extract_brace_block(text, brace_idx)
        if _RUST_TAUTOLOGY_RE.search(body):
            findings.append({
                "path": rel_path,
                "function": fn_name,
                "rule": "tautological-assert",
                "message": f"{fn_name} uses a tautological constant assertion",
            })
        elif not _RUST_ASSERT_RE.search(body):
            findings.append({
                "path": rel_path,
                "function": fn_name,
                "rule": "hollow-test",
                "message": f"{fn_name} contains no assert!/assert_eq!/assert_ne!/#[should_panic]",
            })
    return findings


def check_test_file(rel_path: str, text: str) -> list[dict]:
    """Inspect a test file's source text and return structured hollow/tautological findings."""
    norm = str(rel_path or "").replace("\\", "/")
    if not safety.is_test_path(norm):
        return []
    low = norm.casefold()
    content = str(text or "")
    if low.endswith(".py"):
        return _check_python_tests(norm, content, require_test_functions=True)
    if any(low.endswith(ext) for ext in _JS_EXTENSIONS):
        return _check_js_tests(norm, content)
    if low.endswith("_test.go"):
        return _check_go_tests(norm, content, require_test_functions=True)
    if low.endswith(".rs"):
        return _check_rust_tests(norm, content, require_test_functions=True)
    return []


def check_diff_tests(diff_text: str) -> list[dict]:
    """Inspect newly added test files and added test functions in a unified git diff."""
    if not (diff_text or "").strip():
        return []
    review_mod = importlib.import_module("ctx.review")
    _parse_diff_git_header = review_mod._parse_diff_git_header
    _unquote_git_path = review_mod._unquote_git_path

    sections: list[dict] = []
    current: dict | None = None

    for line in diff_text.splitlines():
        hdr = _parse_diff_git_header(line)
        if hdr is not None:
            if current is not None:
                sections.append(current)
            old_p, new_p = hdr
            current = {
                "old_path": old_p,
                "new_path": new_p,
                "is_new": False,
                "is_deleted": False,
                "hunks": [],
                "cur_hunk": None,
            }
            continue
        if current is None:
            continue
        if line.startswith("new file mode "):
            current["is_new"] = True
            continue
        if line.startswith("deleted file mode "):
            current["is_deleted"] = True
            continue
        if line.startswith("rename from "):
            current["old_path"] = _unquote_git_path(line[len("rename from "):])
            continue
        if line.startswith("rename to "):
            current["new_path"] = _unquote_git_path(line[len("rename to "):])
            continue
        if line.startswith("--- "):
            raw = _unquote_git_path(line[4:])
            if raw == "/dev/null":
                current["is_new"] = True
                current["old_path"] = "/dev/null"
            elif raw.startswith("a/"):
                current["old_path"] = raw[2:]
            continue
        if line.startswith("+++ "):
            raw = _unquote_git_path(line[4:])
            if raw == "/dev/null":
                current["is_deleted"] = True
                current["new_path"] = "/dev/null"
            elif raw.startswith("b/"):
                current["new_path"] = raw[2:]
            continue
        if line.startswith("@@"):
            hunk: list[str] = []
            current["hunks"].append(hunk)
            current["cur_hunk"] = hunk
            continue
        if current["cur_hunk"] is not None:
            current["cur_hunk"].append(line)

    if current is not None:
        sections.append(current)

    findings: list[dict] = []
    for sec in sections:
        if sec["is_deleted"] or sec["new_path"] == "/dev/null":
            continue
        rel = sec["new_path"] or sec["old_path"]
        if not rel or not safety.is_test_path(rel):
            continue
        added_blocks: list[str] = []
        for hunk_lines in sec["hunks"]:
            buf: list[str] = []
            for hline in hunk_lines:
                if hline.startswith("+") and not hline.startswith("+++"):
                    buf.append(hline[1:])
                elif buf:
                    added_blocks.append("\n".join(buf))
                    buf = []
            if buf:
                added_blocks.append("\n".join(buf))
        if not added_blocks:
            continue
        if sec["is_new"]:
            full_text = "\n".join(added_blocks)
            findings.extend(check_test_file(rel, full_text))
            continue

        low = rel.casefold()
        for block in added_blocks:
            if low.endswith(".py"):
                dedented = textwrap.dedent(block)
                findings.extend(
                    _check_python_tests(rel, dedented, require_test_functions=False)
                )
            elif any(low.endswith(ext) for ext in _JS_EXTENSIONS):
                if _JS_TAUTOLOGY_RE.search(block):
                    findings.append({
                        "path": rel,
                        "rule": "tautological-assert",
                        "message": "JS/TS test diff adds a tautological constant assertion",
                    })
                elif _JS_TEST_BLOCK_RE.search(block) and not _JS_ASSERT_RE.search(block):
                    findings.append({
                        "path": rel,
                        "rule": "hollow-test",
                        "message": "JS/TS test diff adds a test block with no assertions",
                    })
            elif low.endswith("_test.go"):
                findings.extend(_check_go_tests(rel, block, require_test_functions=False))
            elif low.endswith(".rs"):
                findings.extend(_check_rust_tests(rel, block, require_test_functions=False))
    return findings


def format_findings(findings: list[dict]) -> str:
    """Format findings into concise bullet lines."""
    return "\n".join(
        f"- {f['path']}"
        + (f"::{f['function']}" if f.get("function") else "")
        + f" [{f['rule']}]: {f['message']}"
        for f in findings
    )


def inspect_target(
    root: Path,
    *,
    path: str = "",
    contribution: str = "",
    allow_arbitrary_path: bool = True,
) -> dict:
    """Shared CLI/Cockpit helper inspecting a test file or a build branch diff."""
    raw_path = str(path or "").strip()
    raw_contrib = str(contribution or "").strip()
    if bool(raw_path) == bool(raw_contrib):
        raise TestQualityError("specify exactly one of path or contribution")

    if raw_path:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            if allow_arbitrary_path:
                cwd_cand = Path.cwd() / candidate
                root_cand = root / candidate
                candidate = cwd_cand if cwd_cand.is_file() else root_cand
            else:
                candidate = root / candidate
        if candidate.is_symlink():
            raise TestQualityError(f"refusing to read symbolic link: {raw_path}")
        resolved = candidate.resolve()
        if not allow_arbitrary_path:
            from ctx import slop
            anchors = slop._allowed_path_anchors(root)
            if not any(resolved.is_relative_to(anchor) for anchor in anchors):
                raise TestQualityError(
                    "path must stay inside the Stead workspace or a registered repo checkout"
                )
        if not resolved.is_file():
            raise TestQualityError(f"test file not found: {raw_path}")
        display_path = raw_path.replace("\\", "/")
        if not safety.is_test_path(display_path):
            display_path = resolved.as_posix()
        text = resolved.read_text(encoding="utf-8", errors="replace")
        findings = check_test_file(display_path, text)
        return {
            "ok": not findings,
            "mode": "file",
            "path": display_path,
            "findings": findings,
        }

    found = objects.find(root, "contribution", raw_contrib)
    if found is None:
        raise TestQualityError(f"contribution not found: {raw_contrib}")
    _cpath, spec, _cbody = found
    repo = objects.find(root, "repo", spec.get("repo") or "")
    if repo is None:
        raise TestQualityError(f"repo not found: {spec.get('repo')!r}")
    _rpath, repo_meta, _rbody = repo
    code = Path(repo_meta.get("code_path") or "")
    if not repo_meta.get("code_path") or not code.is_dir():
        raise TestQualityError("set the repo code_path to a local checkout first")
    default = (repo_meta.get("default_branch") or "main").strip()
    from ctx import factory
    from ctx.publish import PublishError, _run

    target = factory.branch_for(spec).strip()
    run = safety.safe_runner(_run)
    try:
        diff = run(["git", "diff", f"{default}...{target}"], code)
    except PublishError as exc:
        raise TestQualityError(f"could not read the diff: {exc}") from exc
    findings = check_diff_tests(diff)
    return {
        "ok": not findings,
        "mode": "diff",
        "contribution": str(spec.get("id") or raw_contrib),
        "branch": target,
        "allow_smoke_only_tests": safety.truthy(repo_meta.get("allow_smoke_only_tests")),
        "findings": findings,
    }
