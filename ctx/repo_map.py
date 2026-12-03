"""Multi-language symbol extraction, file outlines, symbol search, and ranked repo maps.

Zero required dependencies: uses Python's stdlib ``ast`` for ``.py`` and
deterministic structural/regex extractors for TypeScript/JavaScript, Go, Rust,
Java, Kotlin, and C/C++. When optional ``tree_sitter`` and
``tree_sitter_language_pack`` (``stead[code]``) are installed, automatically
upgrades to tree-sitter AST traversal across all supported languages.
"""

from __future__ import annotations

import ast
import importlib
import os
import re
from pathlib import Path

from ctx import safety

IGNORE_DIRS: frozenset[str] = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".stead",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    "dist",
    "build",
    "target",
})

MAX_FILE_BYTES = 512 * 1024

TREE_SITTER_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
}

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(TREE_SITTER_LANGUAGES.keys())
SYMBOL_KINDS: frozenset[str] = frozenset({
    "class",
    "function",
    "method",
    "interface",
    "struct",
    "type",
})

_IDENT_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{1,})\b")

_COMMON_KEYWORDS: frozenset[str] = frozenset({
    # Python
    "False", "None", "True", "and", "as", "assert", "async", "await", "break",
    "class", "continue", "def", "del", "elif", "else", "except", "finally",
    "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
    "not", "or", "pass", "raise", "return", "try", "while", "with", "yield",
    "self", "cls", "super", "len", "str", "int", "float", "bool", "dict",
    "list", "set", "tuple", "bytes", "object", "type", "print", "range",
    "isinstance", "issubclass", "hasattr", "getattr", "setattr", "enumerate",
    "sorted", "reversed", "zip", "map", "filter", "any", "all", "min", "max",
    "sum", "open", "Exception", "ValueError", "TypeError", "KeyError",
    "OSError", "RuntimeError", "AttributeError", "IndexError",
    # JS / TS
    "const", "let", "var", "function", "export", "default", "interface",
    "implements", "extends", "public", "private", "protected", "readonly",
    "static", "abstract", "override", "new", "this", "typeof", "instanceof",
    "void", "null", "undefined", "true", "false", "switch", "case", "catch",
    "throw", "do", "enum", "declare", "namespace", "module", "require",
    "number", "string", "boolean", "unknown", "never", "Promise", "Array",
    "Record", "Partial", "Required", "Omit", "Pick", "Readonly", "Map", "Set",
    "Error", "console",
    # Go
    "package", "func", "struct", "chan", "defer", "fallthrough", "go", "goto",
    "iota", "make", "nil", "select", "byte", "rune", "error", "int8", "int16",
    "int32", "int64", "uint", "uint8", "uint16", "uint32", "uint64", "float32",
    "float64", "uintptr", "fmt", "err",
    # Rust
    "fn", "pub", "mod", "use", "crate", "impl", "trait", "where", "mut", "ref",
    "match", "loop", "move", "unsafe", "extern", "dyn", "Self", "Some", "Ok",
    "Err", "Option", "Result", "Vec", "String", "Box", "Arc", "Rc", "usize",
    "isize", "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "f32", "f64",
    "char",
    # Java / Kotlin / C / C++
    "final", "synchronized", "volatile", "transient", "native", "throws",
    "long", "short", "double", "sizeof", "typedef", "union",
    "signed", "unsigned", "inline", "virtual", "template", "typename",
    "nullptr", "auto", "constexpr", "noexcept", "val", "fun", "data", "sealed",
    "companion", "typealias", "include", "define", "ifdef", "ifndef", "endif",
})

_CONTROL_NAMES: frozenset[str] = frozenset({
    "if", "else", "for", "while", "switch", "case", "catch", "try", "finally",
    "return", "throw", "new", "delete", "typeof", "void", "await", "yield",
    "super", "do", "with", "sizeof", "alignof", "decltype", "static_assert",
    "import", "export", "from", "default", "break", "continue", "goto",
})

# --- Regex patterns for stdlib fallback ------------------------------------

_JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)\b"
)
_JS_INTERFACE_RE = re.compile(
    r"^\s*(?:export\s+)?(?:declare\s+)?interface\s+([A-Za-z_$][A-Za-z0-9_$]*)\b"
)
_JS_TYPE_RE = re.compile(
    r"^\s*(?:export\s+)?(?:declare\s+)?(?:type|(?:const\s+)?enum)\s+([A-Za-z_$][A-Za-z0-9_$]*)\b"
)
_JS_FN_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:<[^>]*>)?\s*\("
)
_JS_CONST_FN_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
    r"(?:\s*:[^=]+)?\s*=\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|[A-Za-z_$][A-Za-z0-9_$]*\s*=>)"
)
_JS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|abstract|override|async|get|set)\s+)*"
    r"\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:<[^>]*>)?\s*\([^)]*\)\s*(?::\s*[^{;]+)?(?:\{|;|\s*$)"
)

_GO_METHOD_RE = re.compile(
    r"^\s*func\s*\([^)]+\)\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\])?\s*\("
)
_GO_FN_RE = re.compile(
    r"^\s*func\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\])?\s*\("
)
_GO_STRUCT_RE = re.compile(
    r"^\s*type\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s*\[[^\]]*\])?\s+struct\b"
)
_GO_INTERFACE_RE = re.compile(
    r"^\s*type\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s*\[[^\]]*\])?\s+interface\b"
)
_GO_TYPE_RE = re.compile(
    r"^\s*type\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?!\()(\S+)"
)

_RS_STRUCT_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_RS_TRAIT_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?trait\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_RS_IMPL_RE = re.compile(
    r"^\s*(?:unsafe\s+)?impl\b"
)
_RS_TYPE_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:enum|type)\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_RS_FN_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:default\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?"
    r"(?:extern\s+\"[^\"]*\"\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)

_JAVA_CLASS_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|abstract|final|static|sealed|non-sealed)\s+)*"
    r"(class|interface|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_JAVA_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|abstract|synchronized|native|default)\s+)+"
    r"(?:<[^>]+>\s+)?(?:[A-Za-z_][A-Za-z0-9_<>\[\]., ?]*\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*(?:throws\s+[^{;]+)?(?:\{|;)"
)

_KT_TYPE_DECL_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|sealed|data|inner|enum|value|annotation|final)\s+)*"
    r"(class|interface|object)\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_KT_TYPEALIAS_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal)\s+)?typealias\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_KT_FUN_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|override|final|suspend|inline|infix|operator|tailrec|external)\s+)*"
    r"fun\s+(?:<[^>]+>\s+)?(?:[A-Za-z_][A-Za-z0-9_<>?]*\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\("
)

_C_CLASS_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?class\s+([A-Za-z_][A-Za-z0-9_]*)\b[^;]*$"
)
_C_STRUCT_RE = re.compile(
    r"^\s*(?:typedef\s+)?struct\s+([A-Za-z_][A-Za-z0-9_]*)\b(?:\s*\{|\s*$)"
)
_C_TYPEDEF_STRUCT_END_RE = re.compile(r"^\s*\}\s*([A-Za-z_][A-Za-z0-9_]*)\s*;")
_C_ENUM_RE = re.compile(
    r"^\s*(?:typedef\s+)?enum(?:\s+class)?\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
_C_USING_RE = re.compile(
    r"^\s*using\s+([A-Za-z_][A-Za-z0-9_]*)\s*="
)
_C_FN_RE = re.compile(
    r"^\s*(?:(?:static|inline|extern|virtual|constexpr|const|unsigned|signed|struct|enum|typename)\s+)*"
    r"[A-Za-z_][A-Za-z0-9_:<>\s*&]+?\s+"
    r"(?:([A-Za-z_][A-Za-z0-9_]*)::)?([A-Za-z_~][A-Za-z0-9_]*)\s*\([^;]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:\{|;)\s*$"
)


def tree_sitter_available() -> bool:
    """Return True when optional ``tree_sitter`` and ``tree_sitter_language_pack`` are importable."""
    try:
        importlib.import_module("tree_sitter")
        importlib.import_module("tree_sitter_language_pack")
        return True
    except Exception:
        return False


def _clean_sig(line: str, limit: int = 120) -> str:
    sig = re.sub(r"\s+", " ", (line or "").strip())
    sig = sig.rstrip("{").rstrip().rstrip(";").rstrip()
    if len(sig) > limit:
        return sig[: max(1, limit - 1)].rstrip() + "…"
    return sig


def _strip_comments_preserve_lines(text: str) -> str:
    """Strip C-style ``//`` and ``/* ... */`` comments while preserving line numbers."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = ""
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            out.append(ch)
            if ch == "\\" and in_str != "`" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == in_str:
                in_str = ""
            i += 1
            continue
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    break
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_strings_and_comments(text: str) -> str:
    """Strip C-style comments and string literals for clean identifier scanning."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = ""
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            if ch == "\\" and in_str != "`" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = ""
            elif ch == "\n":
                out.append("\n")
            i += 1
            continue
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    break
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            out.append(" ")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_regex_references(text: str) -> set[str]:
    cleaned = _strip_strings_and_comments(text)
    return {
        m.group(1)
        for m in _IDENT_RE.finditer(cleaned)
        if m.group(1) not in _COMMON_KEYWORDS
    }


def _extract_python_stdlib(text: str) -> tuple[list[dict], set[str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [], set()

    defs: list[dict] = []

    def _fn_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
        try:
            args_s = ast.unparse(node.args)
        except Exception:
            args_s = "..."
        ret_s = ""
        if node.returns is not None:
            try:
                ret_s = f" -> {ast.unparse(node.returns)}"
            except Exception:
                ret_s = ""
        return _clean_sig(f"{prefix}{node.name}({args_s}){ret_s}:")

    def _class_sig(node: ast.ClassDef) -> str:
        if node.bases:
            bases: list[str] = []
            for base in node.bases:
                try:
                    bases.append(ast.unparse(base))
                except Exception:
                    continue
            if bases:
                return _clean_sig(f"class {node.name}({', '.join(bases)}):")
        return _clean_sig(f"class {node.name}:")

    def _visit_body(stmts: list[ast.stmt], *, in_class: bool) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                defs.append({
                    "kind": "class",
                    "name": stmt.name,
                    "line": stmt.lineno,
                    "signature": _class_sig(stmt),
                })
                _visit_body(stmt.body, in_class=True)
            elif isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                defs.append({
                    "kind": "method" if in_class else "function",
                    "name": stmt.name,
                    "line": stmt.lineno,
                    "signature": _fn_sig(stmt),
                })
            elif hasattr(ast, "TypeAlias") and isinstance(stmt, ast.TypeAlias):
                name = stmt.name.id if isinstance(stmt.name, ast.Name) else str(stmt.name)
                try:
                    val_s = ast.unparse(stmt.value)
                except Exception:
                    val_s = "..."
                defs.append({
                    "kind": "type",
                    "name": name,
                    "line": stmt.lineno,
                    "signature": _clean_sig(f"type {name} = {val_s}"),
                })

    _visit_body(tree.body, in_class=False)

    refs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for part in alias.name.split("."):
                    if len(part) >= 2 and part not in _COMMON_KEYWORDS:
                        refs.add(part)
                if alias.asname and len(alias.asname) >= 2 and alias.asname not in _COMMON_KEYWORDS:
                    refs.add(alias.asname)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                for part in node.module.split("."):
                    if len(part) >= 2 and part not in _COMMON_KEYWORDS:
                        refs.add(part)
            for alias in node.names:
                if alias.name != "*" and len(alias.name) >= 2 and alias.name not in _COMMON_KEYWORDS:
                    refs.add(alias.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if len(node.id) >= 2 and node.id not in _COMMON_KEYWORDS:
                refs.add(node.id)
        elif isinstance(node, ast.Attribute):
            if len(node.attr) >= 2 and node.attr not in _COMMON_KEYWORDS:
                refs.add(node.attr)

    return defs, refs


def _extract_js_ts_stdlib(text: str) -> tuple[list[dict], set[str]]:
    stripped = _strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    defs: list[dict] = []
    depth = 0
    scopes: list[tuple[str, int]] = []  # (scope_kind, body_depth)
    pending_scope: str | None = None

    for lineno, line in enumerate(stripped.splitlines(), 1):
        sig_src = raw_lines[lineno - 1] if lineno - 1 < len(raw_lines) else line
        active_scope = scopes[-1] if scopes else None
        in_member_scope = active_scope is not None and depth == active_scope[1]

        m = _JS_CLASS_RE.match(line)
        if m:
            defs.append({"kind": "class", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            pending_scope = "class"
        else:
            m = _JS_INTERFACE_RE.match(line)
            if m:
                defs.append({"kind": "interface", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                pending_scope = "interface"
            else:
                m = _JS_TYPE_RE.match(line)
                if m:
                    defs.append({"kind": "type", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                else:
                    m = _JS_FN_RE.match(line)
                    if m:
                        defs.append({"kind": "function", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                    else:
                        m = _JS_CONST_FN_RE.match(line)
                        if m:
                            defs.append({"kind": "function", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                        elif in_member_scope:
                            mm = _JS_METHOD_RE.match(line)
                            if mm and mm.group(1) not in _CONTROL_NAMES:
                                defs.append({
                                    "kind": "method",
                                    "name": mm.group(1),
                                    "line": lineno,
                                    "signature": _clean_sig(sig_src),
                                })

        opens = line.count("{")
        closes = line.count("}")
        if pending_scope and opens > 0:
            scopes.append((pending_scope, depth + 1))
            pending_scope = None
        depth = max(0, depth + opens - closes)
        while scopes and depth < scopes[-1][1]:
            scopes.pop()

    return defs, _extract_regex_references(text)


def _extract_go_stdlib(text: str) -> tuple[list[dict], set[str]]:
    stripped = _strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    defs: list[dict] = []

    for lineno, line in enumerate(stripped.splitlines(), 1):
        sig_src = raw_lines[lineno - 1] if lineno - 1 < len(raw_lines) else line
        m = _GO_METHOD_RE.match(line)
        if m:
            defs.append({"kind": "method", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            continue
        m = _GO_FN_RE.match(line)
        if m:
            defs.append({"kind": "function", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            continue
        m = _GO_STRUCT_RE.match(line)
        if m:
            defs.append({"kind": "struct", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            continue
        m = _GO_INTERFACE_RE.match(line)
        if m:
            defs.append({"kind": "interface", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            continue
        m = _GO_TYPE_RE.match(line)
        if m:
            defs.append({"kind": "type", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})

    return defs, _extract_regex_references(text)


def _extract_rust_stdlib(text: str) -> tuple[list[dict], set[str]]:
    stripped = _strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    defs: list[dict] = []
    depth = 0
    scopes: list[tuple[str, int]] = []
    pending_scope: str | None = None

    for lineno, line in enumerate(stripped.splitlines(), 1):
        sig_src = raw_lines[lineno - 1] if lineno - 1 < len(raw_lines) else line
        in_impl_or_trait = any(kind in {"impl", "trait"} and depth == sdepth for kind, sdepth in scopes)

        m = _RS_STRUCT_RE.match(line)
        if m:
            defs.append({"kind": "struct", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
        else:
            m = _RS_TRAIT_RE.match(line)
            if m:
                defs.append({"kind": "interface", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                pending_scope = "trait"
            elif _RS_IMPL_RE.match(line):
                pending_scope = "impl"
            else:
                m = _RS_TYPE_RE.match(line)
                if m:
                    defs.append({"kind": "type", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                else:
                    m = _RS_FN_RE.match(line)
                    if m:
                        defs.append({
                            "kind": "method" if in_impl_or_trait else "function",
                            "name": m.group(1),
                            "line": lineno,
                            "signature": _clean_sig(sig_src),
                        })

        opens = line.count("{")
        closes = line.count("}")
        if pending_scope and opens > 0:
            scopes.append((pending_scope, depth + 1))
            pending_scope = None
        depth = max(0, depth + opens - closes)
        while scopes and depth < scopes[-1][1]:
            scopes.pop()

    return defs, _extract_regex_references(text)


def _extract_java_stdlib(text: str) -> tuple[list[dict], set[str]]:
    stripped = _strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    defs: list[dict] = []
    depth = 0
    scopes: list[int] = []
    pending_scope = False

    for lineno, line in enumerate(stripped.splitlines(), 1):
        sig_src = raw_lines[lineno - 1] if lineno - 1 < len(raw_lines) else line
        in_type = bool(scopes and depth == scopes[-1])

        m = _JAVA_CLASS_RE.match(line)
        if m:
            kw, name = m.group(1), m.group(2)
            kind = {"class": "class", "interface": "interface", "enum": "type", "record": "struct"}[kw]
            defs.append({"kind": kind, "name": name, "line": lineno, "signature": _clean_sig(sig_src)})
            pending_scope = True
        elif in_type:
            mm = _JAVA_METHOD_RE.match(line)
            if mm and mm.group(1) not in _CONTROL_NAMES:
                defs.append({"kind": "method", "name": mm.group(1), "line": lineno, "signature": _clean_sig(sig_src)})

        opens = line.count("{")
        closes = line.count("}")
        if pending_scope and opens > 0:
            scopes.append(depth + 1)
            pending_scope = False
        depth = max(0, depth + opens - closes)
        while scopes and depth < scopes[-1]:
            scopes.pop()

    return defs, _extract_regex_references(text)


def _extract_kotlin_stdlib(text: str) -> tuple[list[dict], set[str]]:
    stripped = _strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    defs: list[dict] = []
    depth = 0
    scopes: list[int] = []
    pending_scope = False

    for lineno, line in enumerate(stripped.splitlines(), 1):
        sig_src = raw_lines[lineno - 1] if lineno - 1 < len(raw_lines) else line
        in_type = bool(scopes and depth == scopes[-1])

        m = _KT_TYPE_DECL_RE.match(line)
        if m:
            kw, name = m.group(1), m.group(2)
            kind = "interface" if kw == "interface" else "class"
            defs.append({"kind": kind, "name": name, "line": lineno, "signature": _clean_sig(sig_src)})
            pending_scope = True
        else:
            m = _KT_TYPEALIAS_RE.match(line)
            if m:
                defs.append({"kind": "type", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            else:
                m = _KT_FUN_RE.match(line)
                if m:
                    defs.append({
                        "kind": "method" if in_type else "function",
                        "name": m.group(1),
                        "line": lineno,
                        "signature": _clean_sig(sig_src),
                    })

        opens = line.count("{")
        closes = line.count("}")
        if pending_scope and opens > 0:
            scopes.append(depth + 1)
            pending_scope = False
        depth = max(0, depth + opens - closes)
        while scopes and depth < scopes[-1]:
            scopes.pop()

    return defs, _extract_regex_references(text)


def _extract_c_cpp_stdlib(text: str) -> tuple[list[dict], set[str]]:
    stripped = _strip_comments_preserve_lines(text)
    raw_lines = text.splitlines()
    defs: list[dict] = []
    depth = 0
    scopes: list[int] = []
    pending_scope = False
    typedef_struct_start: int | None = None

    for lineno, line in enumerate(stripped.splitlines(), 1):
        sig_src = raw_lines[lineno - 1] if lineno - 1 < len(raw_lines) else line
        in_type = bool(scopes and depth == scopes[-1])

        if re.match(r"^\s*typedef\s+struct\s*\{", line):
            typedef_struct_start = lineno
        elif typedef_struct_start is not None:
            tm = _C_TYPEDEF_STRUCT_END_RE.match(line)
            if tm:
                defs.append({
                    "kind": "struct",
                    "name": tm.group(1),
                    "line": typedef_struct_start,
                    "signature": f"typedef struct {tm.group(1)}",
                })
                typedef_struct_start = None
        m = _C_CLASS_RE.match(line)
        if m:
            defs.append({"kind": "class", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
            pending_scope = True
        else:
            m = _C_STRUCT_RE.match(line)
            if m:
                defs.append({"kind": "struct", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                pending_scope = True
            else:
                m = _C_ENUM_RE.match(line)
                if m:
                    defs.append({"kind": "type", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                else:
                    m = _C_USING_RE.match(line)
                    if m:
                        defs.append({"kind": "type", "name": m.group(1), "line": lineno, "signature": _clean_sig(sig_src)})
                    elif depth == 0 or in_type:
                        fm = _C_FN_RE.match(line)
                        if fm and fm.group(2) not in _CONTROL_NAMES:
                            is_method = bool(fm.group(1)) or in_type
                            defs.append({
                                "kind": "method" if is_method else "function",
                                "name": fm.group(2),
                                "line": lineno,
                                "signature": _clean_sig(sig_src),
                            })

        opens = line.count("{")
        closes = line.count("}")
        if pending_scope and opens > 0:
            scopes.append(depth + 1)
            pending_scope = False
        depth = max(0, depth + opens - closes)
        while scopes and depth < scopes[-1]:
            scopes.pop()

    return defs, _extract_regex_references(text)


# --- Tree-sitter AST extractor (optional stead[code] backend) --------------

def _ts_node_text(node, src: bytes) -> str:
    raw = getattr(node, "text", None)
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        return raw
    start = getattr(node, "start_byte", 0)
    end = getattr(node, "end_byte", 0)
    return src[start:end].decode("utf-8", errors="replace")


def _ts_node_sig(node, src: bytes) -> str:
    txt = _ts_node_text(node, src)
    first_line = txt.splitlines()[0] if txt else ""
    return _clean_sig(first_line)


def _ts_child_name(node, src: bytes, fields: tuple[str, ...] = ("name", "declarator")) -> str:
    for field in fields:
        child = node.child_by_field_name(field)
        if child is not None:
            if child.type in {
                "identifier",
                "type_identifier",
                "property_identifier",
                "field_identifier",
                "simple_identifier",
            }:
                return _ts_node_text(child, src).strip()
            # Unwrap C/C++ declarators (function_declarator -> identifier/qualified_identifier)
            nested = _ts_find_first_ident(child, src)
            if nested:
                return nested
    for ch in getattr(node, "children", ()):
        if ch.type in {
            "identifier",
            "type_identifier",
            "property_identifier",
            "field_identifier",
            "simple_identifier",
        }:
            return _ts_node_text(ch, src).strip()
    return ""


def _ts_find_first_ident(node, src: bytes) -> str:
    if node.type in {
        "identifier",
        "type_identifier",
        "property_identifier",
        "field_identifier",
        "simple_identifier",
    }:
        return _ts_node_text(node, src).strip()
    decl = node.child_by_field_name("declarator") if hasattr(node, "child_by_field_name") else None
    if decl is not None:
        found = _ts_find_first_ident(decl, src)
        if found:
            return found
    name_node = node.child_by_field_name("name") if hasattr(node, "child_by_field_name") else None
    if name_node is not None:
        found = _ts_find_first_ident(name_node, src)
        if found:
            return found
    for ch in getattr(node, "children", ()):
        found = _ts_find_first_ident(ch, src)
        if found:
            return found
    return ""


def _extract_with_tree_sitter(lang: str, text: str) -> tuple[list[dict], set[str]] | None:
    try:
        tslp = importlib.import_module("tree_sitter_language_pack")
        get_parser = getattr(tslp, "get_parser", None)
        if get_parser is None:
            return None
        parser = get_parser(lang)
        if parser is None:
            return None
        src = text.encode("utf-8", errors="replace")
        tree = parser.parse(src)
        root = getattr(tree, "root_node", None)
        if root is None:
            return None
    except Exception:
        return None

    defs: list[dict] = []
    refs: set[str] = set()

    def _add(kind: str, name: str, node) -> None:
        clean = name.strip()
        if not clean or clean in _CONTROL_NAMES:
            return
        line = int(getattr(node, "start_point", (0, 0))[0]) + 1
        defs.append({
            "kind": kind,
            "name": clean,
            "line": line,
            "signature": _ts_node_sig(node, src),
        })

    def _walk(node, *, in_container: bool = False) -> None:
        ntype = getattr(node, "type", "")

        if ntype in {
            "identifier",
            "type_identifier",
            "property_identifier",
            "field_identifier",
            "simple_identifier",
        }:
            tok = _ts_node_text(node, src).strip()
            if len(tok) >= 2 and tok not in _COMMON_KEYWORDS:
                refs.add(tok)

        next_container = in_container

        if lang == "python":
            if ntype == "class_definition":
                _add("class", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "function_definition":
                _add("method" if in_container else "function", _ts_child_name(node, src, ("name",)), node)
                # Still walk children to gather references, but don't extract nested defs as methods
                for ch in getattr(node, "children", ()):
                    _collect_ts_refs(ch, src, refs)
                return
            elif ntype == "type_alias_statement":
                _add("type", _ts_child_name(node, src, ("name",)), node)
        elif lang in {"typescript", "tsx", "javascript"}:
            if ntype in {"class_declaration", "abstract_class_declaration"}:
                _add("class", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "interface_declaration":
                _add("interface", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype in {"type_alias_declaration", "enum_declaration"}:
                _add("type", _ts_child_name(node, src, ("name",)), node)
            elif ntype in {"function_declaration", "generator_function_declaration"}:
                _add("function", _ts_child_name(node, src, ("name",)), node)
            elif ntype in {"method_definition", "method_signature"}:
                _add("method", _ts_child_name(node, src, ("name",)), node)
            elif ntype == "variable_declarator":
                val = node.child_by_field_name("value")
                if val is not None and val.type in {"arrow_function", "function_expression", "function"}:
                    _add("function", _ts_child_name(node, src, ("name",)), node)
        elif lang == "go":
            if ntype == "function_declaration":
                _add("function", _ts_child_name(node, src, ("name",)), node)
            elif ntype == "method_declaration":
                _add("method", _ts_child_name(node, src, ("name",)), node)
            elif ntype == "type_spec":
                tchild = node.child_by_field_name("type")
                ttype = getattr(tchild, "type", "") if tchild is not None else ""
                if ttype == "struct_type":
                    kind = "struct"
                elif ttype == "interface_type":
                    kind = "interface"
                else:
                    kind = "type"
                _add(kind, _ts_child_name(node, src, ("name",)), node)
        elif lang == "rust":
            if ntype == "struct_item":
                _add("struct", _ts_child_name(node, src, ("name",)), node)
            elif ntype == "trait_item":
                _add("interface", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "impl_item":
                next_container = True
            elif ntype in {"enum_item", "type_item"}:
                _add("type", _ts_child_name(node, src, ("name",)), node)
            elif ntype in {"function_item", "function_signature_item"}:
                _add("method" if in_container else "function", _ts_child_name(node, src, ("name",)), node)
        elif lang == "java":
            if ntype == "class_declaration":
                _add("class", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "interface_declaration":
                _add("interface", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "record_declaration":
                _add("struct", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "enum_declaration":
                _add("type", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype in {"method_declaration", "constructor_declaration"}:
                _add("method", _ts_child_name(node, src, ("name",)), node)
        elif lang == "kotlin":
            if ntype in {"class_declaration", "object_declaration"}:
                head = _ts_node_sig(node, src)
                kind = "interface" if re.search(r"\binterface\b", head) else "class"
                _add(kind, _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "type_alias":
                _add("type", _ts_child_name(node, src, ("name",)), node)
            elif ntype == "function_declaration":
                _add("method" if in_container else "function", _ts_child_name(node, src, ("name",)), node)
        elif lang in {"c", "cpp"}:
            if ntype == "class_specifier":
                _add("class", _ts_child_name(node, src, ("name",)), node)
                next_container = True
            elif ntype == "struct_specifier":
                name = _ts_child_name(node, src, ("name",))
                if name:
                    _add("struct", name, node)
                    next_container = True
            elif ntype in {"enum_specifier", "alias_declaration", "type_definition"}:
                name = _ts_child_name(node, src, ("name", "declarator"))
                if name:
                    _add("type", name, node)
            elif ntype == "function_definition":
                decl = node.child_by_field_name("declarator")
                decl_txt = _ts_node_text(decl, src) if decl is not None else ""
                kind = "method" if (in_container or "::" in decl_txt) else "function"
                _add(kind, _ts_child_name(node, src, ("declarator", "name")), node)

        for ch in getattr(node, "children", ()):
            _walk(ch, in_container=next_container)

    _walk(root, in_container=False)
    return defs, refs


def _collect_ts_refs(node, src: bytes, refs: set[str]) -> None:
    ntype = getattr(node, "type", "")
    if ntype in {
        "identifier",
        "type_identifier",
        "property_identifier",
        "field_identifier",
        "simple_identifier",
    }:
        tok = _ts_node_text(node, src).strip()
        if len(tok) >= 2 and tok not in _COMMON_KEYWORDS:
            refs.add(tok)
    for ch in getattr(node, "children", ()):
        _collect_ts_refs(ch, src, refs)


def _extract_file_data(path: Path, text: str | None = None) -> tuple[list[dict], set[str]]:
    file_path = Path(path)
    ext = file_path.suffix.casefold()
    if ext not in SUPPORTED_EXTENSIONS:
        return [], set()

    if text is None:
        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return [], set()
    else:
        content = text

    if not content.strip():
        return [], set()

    if tree_sitter_available():
        lang = TREE_SITTER_LANGUAGES[ext]
        ts_res = _extract_with_tree_sitter(lang, content)
        if ts_res is not None:
            return ts_res

    if ext == ".py":
        return _extract_python_stdlib(content)
    if ext in {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}:
        return _extract_js_ts_stdlib(content)
    if ext == ".go":
        return _extract_go_stdlib(content)
    if ext == ".rs":
        return _extract_rust_stdlib(content)
    if ext == ".java":
        return _extract_java_stdlib(content)
    if ext in {".kt", ".kts"}:
        return _extract_kotlin_stdlib(content)
    if ext in {".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"}:
        return _extract_c_cpp_stdlib(content)
    return [], set()


def extract_file_symbols(path: Path, text: str | None = None) -> list[dict]:
    """Extract symbol definitions from ``path`` (or ``text``).

    Each returned item has keys ``kind`` (``class|function|method|interface|struct|type``),
    ``name``, ``line`` (1-indexed), and ``signature``.
    """
    defs, _refs = _extract_file_data(path, text=text)
    return defs


def extract_file_references(path: Path, text: str | None = None) -> set[str]:
    """Extract referenced and imported identifier names from ``path`` (or ``text``)."""
    _defs, refs = _extract_file_data(path, text=text)
    return refs


# --- Containment & Repo Traversal ------------------------------------------

def _is_ignored_rel(rel: Path) -> bool:
    parts = rel.parts
    for idx, part in enumerate(parts):
        if part in IGNORE_DIRS:
            return True
        # Ignore dot-directories (e.g. .git, .github, .venv)
        if idx < len(parts) - 1 and part.startswith("."):
            return True
    return False


def _resolve_contained_file(code_dir: Path, rel_path: str) -> tuple[Path, str]:
    raw = str(rel_path or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"path must be relative to repository root: {rel_path!r}")
    parts = Path(raw).parts
    if any(p == ".." for p in parts):
        raise ValueError(f"path escapes repository root: {rel_path!r}")
    if _is_ignored_rel(Path(raw)):
        raise ValueError(f"refusing ignored directory path: {rel_path!r}")
    if safety.secret_by(raw):
        raise ValueError(f"refusing secret path: {rel_path!r}")

    code_root = Path(code_dir).resolve()
    target = (code_root / raw).resolve()
    if not target.is_relative_to(code_root):
        raise ValueError(f"path escapes repository root: {rel_path!r}")
    resolved_rel = target.relative_to(code_root).as_posix()
    if _is_ignored_rel(Path(resolved_rel)):
        raise ValueError(f"refusing ignored directory path: {rel_path!r}")
    if safety.secret_by(resolved_rel):
        raise ValueError(f"refusing secret path: {rel_path!r}")
    if not target.is_file():
        raise ValueError(f"file not found: {rel_path!r}")
    return target, resolved_rel


def _iter_source_files(code_dir: Path) -> list[tuple[str, Path]]:
    code_root = Path(code_dir).resolve()
    if not code_root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(code_root, topdown=True, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in IGNORE_DIRS and not d.startswith(".")
        )
        cur = Path(dirpath)
        for fname in sorted(filenames):
            fpath = cur / fname
            if fpath.suffix.casefold() not in SUPPORTED_EXTENSIONS:
                continue
            try:
                rel = fpath.relative_to(code_root).as_posix()
                resolved = fpath.resolve()
                if not resolved.is_relative_to(code_root):
                    continue
                resolved_rel = resolved.relative_to(code_root).as_posix()
                if safety.secret_by(rel) or safety.secret_by(resolved_rel):
                    continue
                if resolved.stat().st_size > MAX_FILE_BYTES:
                    continue
            except (OSError, ValueError):
                continue
            found.append((rel, resolved))
    found.sort(key=lambda item: item[0])
    return found


def file_outline(code_dir: Path, rel_path: str) -> str:
    """Return a compact line-numbered symbol outline for one file inside ``code_dir``.

    Enforces path containment inside ``code_dir``, ignores ``.git`` / ``node_modules``
    and other excluded directories, and refuses secret paths via ``ctx.safety.secret_by``.
    """
    target, resolved_rel = _resolve_contained_file(code_dir, rel_path)
    symbols = extract_file_symbols(target)
    if not symbols:
        return f"{resolved_rel}\n  (no symbols)"
    lines = [resolved_rel]
    for sym in symbols:
        lines.append(f"  L{sym['line']}: [{sym['kind']}] {sym['signature']}")
    return "\n".join(lines)


def find_symbol(code_dir: Path, symbol: str, *, limit: int = 20) -> list[dict]:
    """Search repository source files for symbol definitions matching ``symbol``.

    Uses exact match first, then case-insensitive exact, prefix, and
    case-insensitive prefix fallback.
    """
    query = (symbol or "").strip()
    if not query or limit <= 0:
        return []
    q_low = query.casefold()

    matches: list[tuple[int, str, int, str, dict]] = []
    for rel, fpath in _iter_source_files(code_dir):
        for sym in extract_file_symbols(fpath):
            name = str(sym["name"])
            n_low = name.casefold()
            if name == query:
                tier = 0
            elif n_low == q_low:
                tier = 1
            elif name.startswith(query):
                tier = 2
            elif n_low.startswith(q_low):
                tier = 3
            else:
                continue
            entry = {
                "path": rel,
                "kind": sym["kind"],
                "name": name,
                "line": int(sym["line"]),
                "signature": sym["signature"],
            }
            matches.append((tier, rel, entry["line"], name, entry))

    matches.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
    return [row[4] for row in matches[:limit]]


def _normalize_rel(p: str) -> str:
    s = str(p or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")


def build_repo_map(
    code_dir: Path,
    *,
    focus_paths: list[str] | None = None,
    query_terms: list[str] | None = None,
    max_chars: int = 3500,
) -> dict:
    """Build a PageRank-lite ranked repository symbol map bounded by ``max_chars``.

    Returns ``{"files_scanned": int, "engine": "tree-sitter" | "stdlib",
    "items": [...], "markdown": str}``.
    """
    engine = "tree-sitter" if tree_sitter_available() else "stdlib"
    files = _iter_source_files(code_dir)
    files_scanned = len(files)
    if not files or max_chars <= 0:
        return {
            "files_scanned": files_scanned,
            "engine": engine,
            "items": [],
            "markdown": "",
        }

    file_defs: dict[str, list[dict]] = {}
    file_refs: dict[str, set[str]] = {}
    sym_definers: dict[str, set[str]] = {}

    for rel, fpath in files:
        defs, refs = _extract_file_data(fpath)
        file_defs[rel] = defs
        file_refs[rel] = refs
        for sym in defs:
            sym_definers.setdefault(sym["name"], set()).add(rel)

    # Directed cross-file reference graph: edge u -> v when file u references a symbol defined in v
    rels = [rel for rel, _ in files]
    out_edges: dict[str, dict[str, float]] = {rel: {} for rel in rels}
    in_neighbors: dict[str, set[str]] = {rel: set() for rel in rels}

    for u in rels:
        for ident in file_refs[u]:
            definers = sym_definers.get(ident)
            if not definers:
                continue
            weight = 1.0 / len(definers)
            for v in definers:
                if v == u:
                    continue
                out_edges[u][v] = out_edges[u].get(v, 0.0) + weight
                in_neighbors[v].add(u)

    # Personalization / boosts from focus_paths and query_terms
    focus_set = {_normalize_rel(p) for p in (focus_paths or []) if _normalize_rel(p)}
    focus_dirs = {
        Path(p).parent.as_posix() for p in focus_set if "/" in p
    }
    terms = [t.strip().casefold() for t in (query_terms or []) if str(t or "").strip()]

    personal: dict[str, float] = {}
    direct_boost: dict[str, float] = {}
    for rel in rels:
        p_weight = 1.0
        d_boost = 0.0
        if rel in focus_set:
            p_weight += 6.0
            d_boost += 2.0
        elif Path(rel).parent.as_posix() in focus_dirs:
            p_weight += 1.5
            d_boost += 0.35

        rel_low = rel.casefold()
        def_names_low = [str(s["name"]).casefold() for s in file_defs[rel]]
        for term in terms:
            if term in rel_low:
                p_weight += 2.0
                d_boost += 0.6
            if any(name == term for name in def_names_low):
                p_weight += 3.0
                d_boost += 1.0
            elif any(term in name for name in def_names_low):
                p_weight += 1.5
                d_boost += 0.4

        if file_defs[rel]:
            p_weight += 0.25
        personal[rel] = p_weight
        direct_boost[rel] = d_boost

    p_sum = sum(personal.values()) or 1.0
    p_norm = {rel: val / p_sum for rel, val in personal.items()}

    # PageRank-lite power iteration
    n_files = len(rels)
    rank: dict[str, float] = {rel: 1.0 / n_files for rel in rels}
    damping = 0.85
    out_totals = {u: sum(edges.values()) for u, edges in out_edges.items()}

    for _ in range(15):
        dangling = sum(rank[u] for u in rels if out_totals[u] == 0.0)
        new_rank = {
            v: (1.0 - damping) * p_norm[v] + damping * dangling * p_norm[v]
            for v in rels
        }
        for u in rels:
            total_w = out_totals[u]
            if total_w <= 0.0:
                continue
            share = damping * rank[u] / total_w
            for v, w in out_edges[u].items():
                new_rank[v] += share * w
        rank = new_rank

    scored: list[tuple[float, int, str]] = []
    for rel in rels:
        in_deg = len(in_neighbors[rel])
        score = rank[rel] + 0.05 * in_deg + direct_boost[rel]
        scored.append((score, in_deg, rel))

    scored.sort(key=lambda row: (-row[0], -row[1], row[2]))

    header = f"## Repository Map ({engine}, {files_scanned} files)"
    if len(header) > max_chars:
        markdown = header[:max_chars]
        return {
            "files_scanned": files_scanned,
            "engine": engine,
            "items": [],
            "markdown": markdown,
        }

    chunks: list[str] = [header]
    used = len(header)
    items: list[dict] = []

    for score, in_deg, rel in scored:
        defs = file_defs[rel]
        if not defs and rel not in focus_set:
            continue
        file_head = f"\n`{rel}`"
        if used + len(file_head) > max_chars:
            break

        sym_lines: list[str] = []
        included_syms: list[dict] = []
        block_len = len(file_head)
        for idx, sym in enumerate(defs):
            line_str = f"\n  L{sym['line']}: {sym['signature']}"
            remaining = len(defs) - idx - 1
            more_hint = f"\n  ... (+{remaining} more)" if remaining > 0 else ""
            if used + block_len + len(line_str) <= max_chars:
                sym_lines.append(line_str)
                included_syms.append(sym)
                block_len += len(line_str)
            else:
                if sym_lines and more_hint and used + block_len + len(more_hint) <= max_chars:
                    sym_lines.append(more_hint)
                    block_len += len(more_hint)
                break

        if defs and not included_syms:
            # Couldn't even fit a single symbol line for this file; stop cleanly
            break

        chunks.append(file_head + "".join(sym_lines))
        used += block_len
        items.append({
            "path": rel,
            "score": round(score, 6),
            "in_degree": in_deg,
            "symbols": included_syms,
        })

    markdown = "".join(chunks)
    if len(markdown) > max_chars:
        markdown = markdown[:max_chars]
    return {
        "files_scanned": files_scanned,
        "engine": engine,
        "items": items,
        "markdown": markdown,
    }
