"""Deterministic anti-slop rules for model-written code.

Language-agnostic by construction: a universal set of textual checks plus a
per-extension registry. stdlib regex/text only — no parser, no network, no
SaaS. This is Stead's own thin layer on top of the repo's linter (which
``checks:`` already runs), not a replacement for it: the language's real
toolchain (clang-tidy, ruff, eslint) stays the authoritative gate.

Every rule is either *hard* or *advisory*:

- **Hard** — a pattern that is almost never correct (a bare ``except:`` that
  swallows an error, ``gets(`` in C, ``%``-format in Python 3). A *new* file
  the model authored whole that still carries a hard finding fails the build
  after the repair rounds, mirroring the fail-before gate.
- **Advisory** — a pattern that is usually slop but can be legitimate (a debug
  ``print`` in a CLI entrypoint). Fed back to the model as a nudge only.

The split exists because false positives are cheap to tolerate as advice and
expensive as a refused build. The shapes here come from the public
"anti-slop" and "show-me" ideas: reject low-evidence patterns, and name the
specific language shape rather than a vibe.
"""

from __future__ import annotations

import difflib
import importlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

MAX_SCAN_BYTES = 200 * 1024
RULE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_EXT_RE = re.compile(r"^\.[a-z0-9_-]+$")
_REDOS_PATTERNS = (
    re.compile(r"\([^)]*[+*][^)]*\)[+*?]"),
    re.compile(r"(\.\*){3,}"),
)

# A rule is (name, compiled pattern, message, hard). Patterns are matched
# against the whole file text. Anchored to the start of a line where the
# pattern is a single-line statement, so a comment mentioning the word does
# not fire.
_Rule = tuple[str, re.Pattern, str, bool]


def _line(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.MULTILINE)


# --- universal (every language) -------------------------------------------

_UNIVERSAL: list[_Rule] = [
    # A run of three or more consecutive full-line comments that look like
    # code — they carry an assignment (`=`), a statement terminator (`;`), or
    # a block brace — is dead code left behind. Deliberately narrow: a prose
    # doc-comment is full of `:`, `,`, `(`, `)`, which must NOT read as code.
    ("commented-out-code",
     _line(r"(?:^[ \t]*(?:#|//|;)[^\n]*[=;{}][^\n]*$(?:\r?\n|$)){3,}"),
     "a block of commented-out code; delete it instead of leaving it", True),
    # More than five TODO/FIXME/HACK markers in one file is debt accumulation.
    ("todo-accumulation",
     re.compile(r"\b(?:TODO|FIXME|HACK|XXX)\b"),
     "many TODO/FIXME markers; resolve or track them instead of accumulating",
     False),
    ("dead-branch",
     _line(r"^\s*if\s+(?:False|false|FALSE)\s*:\s*$|^\s*if\s*\(\s*false\s*\)"),
     "a branch that can never run (condition is always false)", True),
]


# --- per-language registry ------------------------------------------------

_LANG: dict[str, list[_Rule]] = {
    ".py": [
        ("bare-except",
         _line(r"^\s*except\s*:\s*$"),
         "a bare `except:` swallows every error; catch the specific exception",
         True),
        ("except-pass",
         _line(r"^\s*except\s+(?:Exception|BaseException)\b[^:]*:\s*\n\s*pass\b"),
         "an `except Exception` that silently passes; catch the specific "
         "exception", True),
        ("percent-format",
         _line(r'"[^"\n]*%[sd]\b[^"\n]*"\s*%'),
         "`%`-style string formatting; use an f-string", True),
        ("debug-print",
         _line(r"^\s*print\("),
         "a debug `print(`; remove it or use the project's logger", False),
    ],
    ".c": [
        ("gets",
         re.compile(r"\bgets\s*\("),
         "`gets` is unsafe (unbounded read); use `fgets`", True),
        ("debug-printf",
         re.compile(r"\bprintf\s*\(|fprintf\s*\(\s*stderr"),
         "a debug `printf`/`fprintf(stderr`; remove it", False),
    ],
    ".h": [
        ("gets",
         re.compile(r"\bgets\s*\("),
         "`gets` is unsafe (unbounded read); use `fgets`", True),
    ],
    ".js": [
        ("console-log",
         re.compile(r"\bconsole\.(?:log|debug|info)\s*\("),
         "a debug `console.log`; remove it", False),
        ("any-type",
         re.compile(r":\s*any\b|<any>"),
         "an explicit `any` defeats the type checker; use a narrower type",
         False),
    ],
    ".ts": [
        ("console-log",
         re.compile(r"\bconsole\.(?:log|debug|info)\s*\("),
         "a debug `console.log`; remove it", False),
        ("any-type",
         re.compile(r":\s*any\b|<any>"),
         "an explicit `any` defeats the type checker; use a narrower type",
         False),
    ],
    ".go": [
        ("debug-print",
         re.compile(r"\b(?:fmt\.Println|fmt\.Print|println)\s*\("),
         "a debug print; remove it", False),
    ],
    ".rs": [
        ("debug-print",
         re.compile(r"\b(?:println!|dbg!)\s*\("),
         "a debug print; remove it", False),
    ],
}


def known_extensions() -> frozenset[str]:
    """The file extensions this module has rules for."""
    return frozenset(_LANG)


_MIN_COUNTS = {"todo-accumulation": 6}
_DOC_EXTS = {".md", ".markdown", ".mdx", ".txt", ".rst"}


def _find(text: str, rules: list[_Rule], *, ext: str = "") -> list[dict]:
    scan_text = text[:MAX_SCAN_BYTES]
    findings: list[dict] = []
    for name, pattern, message, hard in rules:
        if name == "commented-out-code" and ext in _DOC_EXTS:
            continue
        matches = list(pattern.finditer(scan_text))
        count = len(matches)
        if count >= _MIN_COUNTS.get(name, 1):
            first_line = scan_text.count("\n", 0, matches[0].start()) + 1
            findings.append({"rule": name, "message": message,
                             "count": count, "hard": hard, "line": first_line})
    return findings


def validate_custom_rule(rule_dict: dict) -> dict:
    """Validate and normalize one custom anti-slop rule with strict ReDoS guards."""
    if not isinstance(rule_dict, dict):
        raise ValueError("custom rule must be a JSON object")
    rid = str(rule_dict.get("id") or "").strip()
    if not RULE_ID_RE.match(rid):
        raise ValueError(
            "rule 'id' must match ^[a-z0-9][a-z0-9_-]{1,63}$"
        )
    pattern = rule_dict.get("pattern")
    if not isinstance(pattern, str) or not (1 <= len(pattern) <= 240):
        raise ValueError("rule 'pattern' must be a non-empty string of at most 240 characters")
    for redos_re in _REDOS_PATTERNS:
        if redos_re.search(pattern):
            raise ValueError(
                "unsafe regex pattern: nested quantifiers or repeated wildcards are rejected"
            )
    try:
        re.compile(pattern, re.MULTILINE)
    except re.error as exc:
        raise ValueError(f"invalid regex pattern: {exc}") from exc
    raw_msg = rule_dict.get("message")
    msg = raw_msg.strip() if isinstance(raw_msg, str) else ""
    if not (1 <= len(msg) <= 300):
        raise ValueError("rule 'message' must be a non-empty string of at most 300 characters")
    hard = rule_dict.get("hard")
    if not isinstance(hard, bool):
        raise ValueError("rule 'hard' must be a boolean")
    raw_exts = rule_dict.get("extensions")
    if not isinstance(raw_exts, list):
        raise ValueError("rule 'extensions' must be a list of '.ext' strings or '*'")
    norm_exts: list[str] = []
    seen_exts: set[str] = set()
    for item in raw_exts:
        if not isinstance(item, str):
            raise ValueError("each entry in 'extensions' must be a string")
        ext = item.strip().lower()
        if ext != "*" and not _EXT_RE.match(ext):
            raise ValueError(f"invalid extension {item!r}; use '.ext' or '*'")
        if ext not in seen_exts:
            seen_exts.add(ext)
            norm_exts.append(ext)
    cleaned: dict = {
        "id": rid,
        "extensions": norm_exts,
        "pattern": pattern,
        "message": msg,
        "hard": hard,
    }
    source = rule_dict.get("source")
    if isinstance(source, str) and source.strip():
        cleaned["source"] = source.strip()[:200]
    return cleaned


def rules_path(root: Path) -> Path:
    """Path to the workspace custom anti-slop rules file."""
    return root / "context" / "slop-rules.json"


def _read_rules_file(path: Path, *, strict: bool = False) -> list[dict]:
    if not path.is_file() or path.is_symlink():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        if strict:
            raise ValueError(f"cannot read {path}: {exc}") from exc
        return []
    if not isinstance(raw, list):
        if strict:
            raise ValueError(f"{path} must contain a JSON array of rules")
        return []
    out: list[dict] = []
    for entry in raw:
        try:
            out.append(validate_custom_rule(entry))
        except ValueError:
            if strict:
                raise
    return out


def _atomic_write_json(path: Path, data: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".slop-rules-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass  # best-effort temp-file cleanup before re-raising write failure
        raise


def load_custom_rules(root: Path | None = None, code_path: Path | None = None) -> list[dict]:
    """Load validated custom rules from ``context/slop-rules.json`` and ``<code_path>/.stead/slop-rules.json``."""
    by_id: dict[str, dict] = {}
    if root is not None:
        for rule in _read_rules_file(rules_path(root)):
            by_id[rule["id"]] = rule
    if code_path is not None:
        repo_rules = Path(code_path) / ".stead" / "slop-rules.json"
        for rule in _read_rules_file(repo_rules):
            by_id[rule["id"]] = rule
    return list(by_id.values())


def add_custom_rule(root: Path, rule_dict: dict) -> dict:
    """Validate and atomically save one custom rule to ``context/slop-rules.json``."""
    rule = validate_custom_rule(rule_dict)
    path = rules_path(root)
    existing = _read_rules_file(path, strict=True)
    updated: list[dict] = []
    replaced = False
    for item in existing:
        if item["id"] == rule["id"]:
            updated.append(rule)
            replaced = True
        else:
            updated.append(item)
    if not replaced:
        updated.append(rule)
    _atomic_write_json(path, updated)
    return rule


def remove_custom_rule(root: Path, rule_id: str) -> bool:
    """Remove a custom rule by ``id`` from ``context/slop-rules.json``."""
    rid = str(rule_id or "").strip()
    path = rules_path(root)
    if not rid or not path.is_file() or path.is_symlink():
        return False
    existing = _read_rules_file(path, strict=True)
    kept = [item for item in existing if item["id"] != rid]
    if len(kept) == len(existing):
        return False
    _atomic_write_json(path, kept)
    return True


def builtin_rules() -> list[dict]:
    """Structured metadata for all built-in universal and per-language rules."""
    out: list[dict] = [
        {"id": name, "extensions": ["*"], "pattern": pat.pattern,
         "message": msg, "hard": hard, "builtin": True}
        for name, pat, msg, hard in _UNIVERSAL
    ]
    for ext, rules in _LANG.items():
        for name, pat, msg, hard in rules:
            out.append({
                "id": name, "extensions": [ext], "pattern": pat.pattern,
                "message": msg, "hard": hard, "builtin": True,
            })
    return out


def _compile_custom_rules(custom_rules: list[dict] | None, ext: str) -> list[_Rule]:
    if not custom_rules:
        return []
    compiled: list[_Rule] = []
    for raw in custom_rules:
        try:
            rule = validate_custom_rule(raw)
        except ValueError:
            continue
        exts = rule["extensions"]
        universal = (not exts) or ("*" in exts)
        if universal:
            if ext in _DOC_EXTS:
                continue
        elif ext not in exts:
            continue
        compiled.append((
            rule["id"],
            re.compile(rule["pattern"], re.MULTILINE),
            rule["message"],
            rule["hard"],
        ))
    return compiled


def slop_flags(rel_path: str, text: str, *, custom_rules: list[dict] | None = None) -> list[dict]:
    """Deterministic anti-slop findings for one file. Empty when clean.

    ``rel_path`` selects the language rules by extension; the universal rules
    and matching ``custom_rules`` always run. Returns a list of
    ``{rule, message, count, hard}`` dicts.
    """
    ext = Path(rel_path).suffix.lower()
    rules = list(_UNIVERSAL) + _LANG.get(ext, []) + _compile_custom_rules(custom_rules, ext)
    return _find(text, rules, ext=ext)


def hard_flags(rel_path: str, text: str, *, custom_rules: list[dict] | None = None) -> list[dict]:
    """Only the hard findings — the ones that can refuse a new file or added hunk."""
    return [f for f in slop_flags(rel_path, text, custom_rules=custom_rules) if f["hard"]]


def added_blocks_from_diff(old_text: str, new_text: str) -> str:
    """Return contiguous inserted/replaced blocks of ``new_text`` separated by ``\\n\\n``.

    Unchanged lines from ``old_text`` are excluded so legacy slop in untouched
    regions of an edited file is never flagged.
    """
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    blocks: list[str] = []
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            chunk = "".join(new_lines[j1:j2]).rstrip("\r\n")
            if chunk:
                blocks.append(chunk)
    return ("\n\n".join(blocks) + "\n") if blocks else ""


_HUNK_HEADER_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@")


def _parse_diff_added_blocks_with_lines(diff_text: str) -> dict[str, list[list[tuple[int, str]]]]:
    """Extract contiguous added ``+`` line blocks with 1-based target line numbers per file."""
    per_file: dict[str, list[list[tuple[int, str]]]] = {}
    cur_file = ""
    in_hunk = False
    cur_new_line = 1
    cur_block: list[tuple[int, str]] = []

    def _flush() -> None:
        nonlocal cur_block
        if cur_file and cur_block:
            per_file.setdefault(cur_file, []).append(cur_block)
        cur_block = []

    for raw_line in (diff_text or "").splitlines():
        if raw_line.startswith("diff --git "):
            _flush()
            in_hunk = False
            cur_file = ""
            parts = raw_line.split(" b/", 1)
            if len(parts) == 2 and parts[1].strip():
                cur_file = parts[1].strip().strip('"')
            continue
        if raw_line.startswith("+++ "):
            _flush()
            in_hunk = False
            target = raw_line[4:].strip()
            if target == "/dev/null":
                cur_file = ""
            elif target.startswith("b/"):
                cur_file = target[2:].strip('"')
            else:
                cur_file = target.strip('"')
            continue
        if raw_line.startswith("--- "):
            _flush()
            in_hunk = False
            continue
        if raw_line.startswith("@@ "):
            _flush()
            in_hunk = True
            m = _HUNK_HEADER_RE.match(raw_line)
            cur_new_line = int(m.group(1)) if m else 1
            continue
        if not in_hunk or not cur_file:
            continue
        if raw_line.startswith("+"):
            cur_block.append((cur_new_line, raw_line[1:].rstrip("\r\n")))
            cur_new_line += 1
        elif raw_line.startswith(" "):
            _flush()
            cur_new_line += 1
        elif raw_line.startswith("-") or raw_line.startswith("\\"):
            continue
        else:
            _flush()
            in_hunk = False
    _flush()
    return per_file


def _parse_diff_added_blocks(diff_text: str) -> dict[str, list[str]]:
    """Extract contiguous added ``+`` line blocks per target file from a unified diff."""
    return {
        rel_path: ["\n".join(text for _ln, text in block) for block in blocks]
        for rel_path, blocks in _parse_diff_added_blocks_with_lines(diff_text).items()
    }


def slop_flags_for_diff(
    diff_text: str,
    *,
    custom_rules: list[dict] | None = None,
    hard_only: bool = False,
) -> list[dict]:
    """Run anti-slop checks over each file's added ``+`` blocks in a unified diff."""
    findings: list[dict] = []
    for rel_path, blocks in _parse_diff_added_blocks_with_lines(diff_text).items():
        if not blocks:
            continue
        text_lines: list[str] = []
        line_map: list[int] = []
        for idx, block in enumerate(blocks):
            if idx > 0:
                text_lines.append("")
                line_map.append(block[0][0])
            for ln, txt in block:
                text_lines.append(txt)
                line_map.append(ln)
        added_text = "\n".join(text_lines) + "\n"
        flags = (
            hard_flags(rel_path, added_text, custom_rules=custom_rules)
            if hard_only
            else slop_flags(rel_path, added_text, custom_rules=custom_rules)
        )
        for flag in flags:
            raw_ln = int(flag.get("line") or 1)
            mapped_ln = line_map[raw_ln - 1] if 1 <= raw_ln <= len(line_map) else 1
            findings.append({"path": rel_path, **flag, "line": mapped_ln})
    return findings


def format_github_annotations(findings: list[dict]) -> str:
    """Format anti-slop findings as GitHub Actions workflow annotation lines."""
    lines: list[str] = []
    for finding in findings:
        level = "error" if finding.get("hard") else "warning"
        path = str(finding.get("path") or "").replace("\r", " ").replace("\n", " ")
        try:
            line = max(1, int(finding.get("line") or 1))
        except (TypeError, ValueError):
            line = 1
        rule = str(finding.get("rule") or "slop")
        message = str(finding.get("message") or "").replace("\r", " ").replace("\n", " ")
        lines.append(f"::{level} file={path},line={line}::[{rule}] {message}")
    return "\n".join(lines)


def parse_extensions(raw) -> list[str]:
    """Normalize a list or comma-separated extension specification."""
    if raw is None:
        return ["*"]
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    text = str(raw).strip()
    if not text or text == "*":
        return ["*"]
    return [part.strip() for part in text.split(",") if part.strip()]


def rules_view(root: Path, *, repo: str = "") -> dict:
    """Shared helper for listing built-in and custom anti-slop rules."""
    from ctx import objects

    code_path: Path | None = None
    if repo:
        found = objects.find(root, "repo", repo)
        if found is None:
            raise ValueError(f"repo not found: {repo}")
        raw_code = str(found[1].get("code_path") or "").strip()
        if raw_code and Path(raw_code).is_dir():
            code_path = Path(raw_code)
    return {
        "ok": True,
        "builtin": builtin_rules(),
        "custom": load_custom_rules(root, code_path=code_path),
        "workspace_custom": load_custom_rules(root),
        "rules_path": rules_path(root).relative_to(root).as_posix(),
    }


def add_rule_from_payload(root: Path, payload: dict) -> dict:
    """Shared helper for ``stead slop add`` and ``POST /api/slop/rules/add``."""
    if not isinstance(payload, dict):
        raise ValueError("rule payload must be an object")
    rule_dict: dict = {
        "id": payload.get("id") or "",
        "pattern": payload.get("pattern") if payload.get("pattern") is not None else "",
        "message": payload.get("message") if payload.get("message") is not None else "",
        "extensions": parse_extensions(payload.get("extensions")),
        "hard": (
            not bool(payload.get("advisory"))
            if "advisory" in payload and "hard" not in payload
            else payload.get("hard", True)
        ),
    }
    if payload.get("source"):
        rule_dict["source"] = payload["source"]
    saved = add_custom_rule(root, rule_dict)
    return {
        "ok": True,
        "rule": saved,
        "rules_path": rules_path(root).relative_to(root).as_posix(),
    }


def remove_rule_by_id(root: Path, rule_id: str) -> dict:
    """Shared helper for ``stead slop remove`` and ``POST /api/slop/rules/remove``."""
    rid = str(rule_id or "").strip()
    if not rid:
        raise ValueError("rule id is required")
    if not remove_custom_rule(root, rid):
        raise ValueError(f"custom slop rule not found: {rid}")
    return {
        "ok": True,
        "id": rid,
        "removed": True,
        "rules_path": rules_path(root).relative_to(root).as_posix(),
    }


def _allowed_path_anchors(root: Path) -> list[Path]:
    from ctx import objects

    anchors = [root.resolve()]
    for _p, meta, _b in objects.iter_objects(root, "repo"):
        raw = str(meta.get("code_path") or "").strip()
        if raw and Path(raw).is_dir():
            anchors.append(Path(raw).resolve())
    return anchors


def _validate_git_diff_range(git_diff: str) -> str:
    diff_ref = str(git_diff or "").strip()
    if not diff_ref:
        return ""
    if diff_ref.startswith("-") or "\x00" in diff_ref or "\n" in diff_ref or "\r" in diff_ref:
        raise ValueError(f"invalid git diff range: {git_diff!r}")
    return diff_ref


def check_target(
    root: Path,
    *,
    contribution: str = "",
    path: str = "",
    text: str | None = None,
    rel_path: str = "snippet.py",
    allow_arbitrary_path: bool = True,
    git_diff: str = "",
    staged: bool = False,
    cwd: Path | None = None,
) -> dict:
    """Shared helper for ``stead slop check`` and ``POST /api/slop/check``."""
    from ctx import objects
    agent_git = importlib.import_module("ctx.agent_git")

    contrib_ref = str(contribution or "").strip()
    file_ref = str(path or "").strip()
    diff_ref = _validate_git_diff_range(git_diff)
    if diff_ref and staged:
        raise ValueError("specify either --diff or --staged, not both")
    if diff_ref or staged:
        run_cwd = Path(cwd) if cwd is not None else Path.cwd()
        cmd = (
            ["git", "diff", "--cached", "--unified=3"]
            if staged
            else ["git", "diff", "--unified=3", diff_ref]
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(run_cwd),
                capture_output=True,
                text=True,
                shell=False,
                timeout=30,
            )
        except FileNotFoundError as exc:
            raise ValueError("git is not installed") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("git diff timed out") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise ValueError(f"git diff failed: {detail or proc.returncode}")
        custom_rules = load_custom_rules(root, code_path=run_cwd if run_cwd.is_dir() else None)
        findings = slop_flags_for_diff(proc.stdout or "", custom_rules=custom_rules)
        hard_count = sum(1 for f in findings if f["hard"])
        return {
            "ok": hard_count == 0,
            "mode": "git_diff",
            "diff_range": diff_ref or "--staged",
            "findings": findings,
            "hard_count": hard_count,
            "advisory_count": len(findings) - hard_count,
        }
    if contrib_ref:
        agent = importlib.import_module("ctx.agent")

        try:
            diff_res = agent_git.build_diff(root, contrib_ref)
        except agent.BuildError as exc:
            raise ValueError(str(exc)) from exc
        code_path: Path | None = None
        found_c = objects.find(root, "contribution", contrib_ref)
        if found_c is not None:
            found_r = objects.find(root, "repo", found_c[1].get("repo") or "")
            if found_r is not None:
                raw_code = str(found_r[1].get("code_path") or "").strip()
                if raw_code and Path(raw_code).is_dir():
                    code_path = Path(raw_code)
        custom_rules = load_custom_rules(root, code_path=code_path)
        findings = slop_flags_for_diff(diff_res["diff"], custom_rules=custom_rules)
        hard_count = sum(1 for f in findings if f["hard"])
        return {
            "ok": hard_count == 0,
            "mode": "contribution",
            "contribution": contrib_ref,
            "branch": diff_res["branch"],
            "base": diff_res["base"],
            "findings": findings,
            "hard_count": hard_count,
            "advisory_count": len(findings) - hard_count,
        }
    if file_ref:
        raw_p = Path(file_ref)
        target = raw_p if raw_p.is_absolute() else (root / raw_p)
        if target.is_symlink():
            raise ValueError(f"refusing to read symbolic link: {file_ref}")
        resolved = target.resolve()
        if not allow_arbitrary_path:
            anchors = _allowed_path_anchors(root)
            if not any(resolved.is_relative_to(anchor) for anchor in anchors):
                raise ValueError("path must stay inside the Stead workspace or a registered repo checkout")
        if not resolved.is_file():
            raise ValueError(f"file not found: {file_ref}")
        content = resolved.read_text(encoding="utf-8", errors="replace")
        try:
            display_rel = resolved.relative_to(root.resolve()).as_posix()
        except ValueError:
            display_rel = resolved.name
        custom_rules = load_custom_rules(root)
        findings = [
            {"path": display_rel, **f}
            for f in slop_flags(display_rel, content, custom_rules=custom_rules)
        ]
        hard_count = sum(1 for f in findings if f["hard"])
        return {
            "ok": hard_count == 0,
            "mode": "file",
            "path": display_rel,
            "findings": findings,
            "hard_count": hard_count,
            "advisory_count": len(findings) - hard_count,
        }
    if text is not None:
        fname = str(rel_path or "snippet.py").strip() or "snippet.py"
        custom_rules = load_custom_rules(root)
        findings = [
            {"path": fname, **f}
            for f in slop_flags(fname, str(text), custom_rules=custom_rules)
        ]
        hard_count = sum(1 for f in findings if f["hard"])
        return {
            "ok": hard_count == 0,
            "mode": "snippet",
            "path": fname,
            "findings": findings,
            "hard_count": hard_count,
            "advisory_count": len(findings) - hard_count,
        }
    raise ValueError("specify --contribution, --path, --diff, --staged, or snippet text")
