"""Generate multi-harness agent instructions bridging external agents to Stead.

Solves context bloat and instruction drift by emitting a compact, budget-capped
AGENTS.md (pointing agents at Stead's MCP tools instead of stuffing full history),
a standards-compliant SKILL.md, thin `@AGENTS.md` bridges for Claude Code and
Gemini CLI, GitHub Copilot instructions, Cursor `.mdc` rules (synthesized
directly from Stead's built-in + custom anti-slop rules), and Windsurf rules.

Also provides safe directory export (`export_to_directory`) with deterministic
`<!-- stead-export-sha256: ... -->` headers and drift detection
(`check_export_drift`).
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

from ctx import objects, safety, slop

EXPORT_TARGETS = (
    "agents",
    "skill",
    "claude",
    "gemini",
    "cursor",
    "copilot",
    "windsurf",
    "all",
)

_SHA_COMMENT_RE = re.compile(r"^<!-- stead-export-sha256: ([0-9a-f]{64}) -->\r?\n?", re.MULTILINE)


def _load_repo(root: Path, repo_id: str) -> dict | None:
    if not repo_id:
        return None
    found = objects.find(root, "repo", repo_id)
    if found is None:
        return None
    meta, _body = found[1], found[2]
    return meta


def _repo_code_path(repo_meta: dict | None) -> Path | None:
    if not repo_meta:
        return None
    raw = str(repo_meta.get("code_path") or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_dir() else None


def _as_str_list(raw: object) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, list | tuple):
        return [str(s).strip() for s in raw if str(s).strip()]
    return []


def _recent_decisions(root: Path, repo_id: str, *, limit: int = 5) -> list[str]:
    decisions: list[str] = []
    for _path, meta, _body in objects.iter_objects(root, "document"):
        tags = meta.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        if "decision" not in [str(t).lower() for t in tags]:
            continue
        if repo_id:
            rel = meta.get("related") or []
            if isinstance(rel, str):
                rel = [rel]
            if repo_id not in rel and meta.get("repo") != repo_id:
                continue
        decisions.append(f"- `{meta.get('id')}` — {meta.get('title')}")
        if len(decisions) >= limit:
            break
    return decisions


def _collect_slop_rules(root: Path, repo_meta: dict | None = None) -> list[dict]:
    """Combine built-in and custom Stead anti-slop rules in deterministic order."""
    merged: dict[tuple[str, tuple[str, ...]], dict] = {}
    for item in slop.builtin_rules():
        exts = tuple(sorted(item.get("extensions") or ["*"]))
        key = (str(item["id"]), exts)
        merged[key] = {
            "id": str(item["id"]),
            "extensions": list(exts),
            "message": str(item["message"]),
            "hard": bool(item["hard"]),
            "builtin": True,
        }
    for item in slop.load_custom_rules(root, code_path=_repo_code_path(repo_meta)):
        exts = tuple(sorted(item.get("extensions") or ["*"]))
        key = (str(item["id"]), exts)
        merged[key] = {
            "id": str(item["id"]),
            "extensions": list(exts),
            "message": str(item["message"]),
            "hard": bool(item["hard"]),
            "builtin": False,
            "source": str(item.get("source") or ""),
        }
    return sorted(
        merged.values(),
        key=lambda r: (0 if r["hard"] else 1, 0 if not r["builtin"] else 1, r["id"], tuple(r["extensions"])),
    )


def _protected_path_globs(repo_meta: dict | None) -> list[str]:
    globs: list[str] = [".github/**", ".gitlab-ci.yml", ".circleci/**", "tests/**", ".env*"]
    for custom in _as_str_list(repo_meta.get("protected_paths") if repo_meta else None):
        if custom not in globs:
            globs.append(custom)
    # Include CI defaults from safety.CI_GLOBS if not already represented.
    for ci_glob in safety.CI_GLOBS:
        if ci_glob not in globs and ci_glob in (".github/**", ".gitlab-ci.yml", "Jenkinsfile"):
            globs.append(ci_glob)
    return globs


def render_agents_md(root: Path, repo_id: str = "") -> str:
    """Render a concise, budget-capped AGENTS.md pointing agents to Stead MCP."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"

    decisions = _recent_decisions(root, repo_id, limit=5)

    lines = [
        f"# AGENTS.md — {title}",
        "",
        "This repository uses **Stead** as its shared, git-versioned context system.",
        "Do not guess conventions or past architectural decisions — retrieve them via Stead MCP.",
        "",
        "## Guardrails",
        "",
        f"- **Autonomy ceiling:** `{reach}` (never push to the default branch; never auto-merge).",
    ]
    if checks:
        lines.append(f"- **Verification command:** `{checks}`")
    lines.extend([
        "- **Planning before code:** Read the active spec and acceptance criteria before editing.",
        "- **Never overwrite canonical decisions directly:** Propose new decisions via `propose_decision` (or `inbox/`).",
        "",
        "## How to query context (Stead MCP)",
        "",
        "1. `context_search(query)` — BM25 full-text search across specs, decisions, and glossary.",
        "2. `context_bundle(contribution)` — budgeted, provenance-tagged bundle for one task/spec.",
        "3. `context_graph(id)` — traverse related specs, ADRs, and cross-repo links.",
        "4. `prompts/get` — invoke `stead:draft-spec`, `stead:review-branch`, `stead:triage-inbox`, or `stead:onboard-repo`.",
    ])
    if decisions:
        lines.extend(["", "## Recent decisions (ADRs)", "", *decisions])
    lines.append("")
    return "\n".join(lines)


def render_skill_md(root: Path, repo_id: str = "") -> str:
    """Render a portable SKILL.md teaching external coding agents how to use Stead."""
    repo_meta = _load_repo(root, repo_id)
    scope = f" for `{repo_meta.get('title') or repo_id}` (`{repo_id}`)" if repo_meta else ""
    return (
        "---\n"
        "name: stead-context\n"
        "description: Query Stead's git-versioned specs, ADRs, glossary, rejection memory, "
        "and budgeted context bundles via MCP before planning or editing code.\n"
        "---\n\n"
        f"# Stead Context Workflow{scope}\n\n"
        "Use this skill whenever starting a feature, investigating past decisions, "
        "reviewing a branch, or proposing an architectural change.\n\n"
        "## Procedure\n\n"
        "1. **Retrieve before assuming:** Call `context_search` with key domain terms "
        "or `context_bundle` for the active contribution/spec ID.\n"
        "2. **Check past decisions & dead ends:** Inspect linked ADRs (`context_graph`) "
        "and avoid approaches previously rejected in the spec.\n"
        "3. **Respect the autonomy ceiling:** Keep changes scoped to the approved acceptance "
        "criteria, add tests that fail before the fix and pass after, and run the repo checks.\n"
        "4. **Write back safely:** If you discover an architectural decision or follow-up task, "
        "call `propose_decision` or `inbox_capture` (when `--allow-writes` is enabled) instead "
        "of editing canonical history directly.\n"
    )


def render_claude_md(root: Path, repo_id: str = "") -> str:
    """Render a concise CLAUDE.md bridging to @AGENTS.md and Stead MCP quick-commands."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"

    lines = [
        f"# CLAUDE.md — {title}",
        "",
        "@AGENTS.md",
        "",
        "## Stead MCP Quick-Commands",
        "",
        "- `/mcp__stead__draft-spec` (`stead:draft-spec`) — bootstrap a spec-driven plan from repo ADRs and glossary.",
        "- `/mcp__stead__review-branch` (`stead:review-branch`) — verify branch changes against acceptance criteria, fail-before tests, and protected paths.",
        "- `/mcp__stead__triage-inbox` (`stead:triage-inbox`) — triage unsorted `inbox/` captures.",
        "- `/mcp__stead__onboard-repo` (`stead:onboard-repo`) — read `stead://wiki/<repo>/home` and recent timeline.",
        "",
        "## Session Rules",
        "",
        f"- Respect autonomy ceiling `{reach}`; never push to the default branch or edit canonical ADRs directly.",
        "- Retrieve context via `context_search`, `context_bundle`, and `context_graph` before editing.",
    ]
    if checks:
        lines.append(f"- Run `{checks}` before completing changes.")
    lines.append("")
    return "\n".join(lines)


def render_gemini_md(root: Path, repo_id: str = "") -> str:
    """Render a concise GEMINI.md bridging to @AGENTS.md with Stead MCP workflow pointers."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"

    lines = [
        f"# GEMINI.md — {title}",
        "",
        "@AGENTS.md",
        "",
        "## Stead MCP Workflow",
        "",
        "1. Start every task by calling `context_search` or `context_bundle` for the active spec/contribution.",
        "2. Inspect related ADRs and rejected dead ends via `context_graph` before designing edits.",
        "3. Use Stead MCP prompts (`stead:draft-spec`, `stead:review-branch`, `stead:onboard-repo`) for structured flows.",
        "4. Write new architectural proposals via `propose_decision` or `inbox_capture` instead of mutating canonical docs.",
        "",
        "## Verification",
        "",
        f"- Autonomy ceiling: `{reach}` (no direct pushes to default branch, no auto-merge).",
        "- Add tests that fail before the fix and pass after.",
    ]
    if checks:
        lines.append(f"- Required verification command: `{checks}`")
    lines.append("")
    return "\n".join(lines)


def render_copilot_instructions(root: Path, repo_id: str = "") -> str:
    """Render .github/copilot-instructions.md for Copilot coding agent & Code Review."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"
    protected = _protected_path_globs(repo_meta)
    slop_rules = _collect_slop_rules(root, repo_meta)
    decisions = _recent_decisions(root, repo_id, limit=5)

    hard_rules = [r for r in slop_rules if r["hard"]]
    advisory_rules = [r for r in slop_rules if not r["hard"]]

    lines = [
        f"# Copilot Instructions — {title}",
        "",
        "This repository is governed by **Stead** (`AGENTS.md` + Stead MCP).",
        "Follow these rules for both **GitHub Copilot coding agent** tasks and **Copilot Code Review**.",
        "",
        "## Core Engineering & Review Gates",
        "",
        f"- **Autonomy ceiling:** `{reach}` — never push directly to the default branch and never auto-merge.",
        "- **Fail-before test rule:** Every behavior change or bug fix must include a real test that fails before the fix and passes after. Flag PRs with missing or hollow tests.",
        "- **Spec & ADR alignment:** Retrieve active specs and ADRs via Stead MCP (`context_bundle`, `context_search`, `stead:review-branch`) before editing or approving.",
    ]
    if checks:
        lines.append(f"- **Verification command:** Run `{checks}` and ensure all checks pass cleanly.")
    lines.extend([
        "",
        "## Protected Paths (Do Not Modify Without Explicit Approval)",
        "",
        "Flag or refuse unapproved modifications to protected CI, secret, or existing test gates (adding a brand-new test file is allowed unless explicitly protected):",
        "",
    ])
    for glob in protected:
        lines.append(f"- `{glob}`")

    lines.extend(["", "## Anti-Slop Rules", ""])
    if hard_rules:
        lines.append("### Hard Gates (Must Fix)")
        lines.append("")
        for rule in hard_rules:
            scope = ", ".join(rule["extensions"])
            origin = " [custom]" if not rule["builtin"] else ""
            lines.append(f"- `{rule['id']}` (`{scope}`){origin}: {rule['message']}")
    if advisory_rules:
        lines.extend(["", "### Advisory Checks", ""])
        for rule in advisory_rules:
            scope = ", ".join(rule["extensions"])
            origin = " [custom]" if not rule["builtin"] else ""
            lines.append(f"- `{rule['id']}` (`{scope}`){origin}: {rule['message']}")

    if decisions:
        lines.extend(["", "## Recent Decisions (ADRs)", "", *decisions])
    lines.append("")
    return "\n".join(lines)


def render_cursor_rules(root: Path, repo_id: str = "") -> dict[str, str]:
    """Render Cursor `.mdc` rules mapping relative paths to file contents."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"
    protected = _protected_path_globs(repo_meta)
    decisions = _recent_decisions(root, repo_id, limit=5)

    core_lines = [
        "---",
        f"description: Stead core guardrails, MCP context retrieval, and autonomy ceiling for {title}",
        "alwaysApply: true",
        "---",
        "",
        f"# Stead Core Rules — {title}",
        "",
        "- **Single source of truth:** Follow `AGENTS.md` and retrieve live context via Stead MCP (`context_search`, `context_bundle`, `context_graph`).",
        f"- **Autonomy ceiling:** `{reach}` (never push to the default branch; never auto-merge).",
        "- **Fail-before test rule:** Add a test that fails before the fix and passes after.",
        "- **Protected paths:** Do not weaken CI or existing test gates (" + ", ".join(f"`{g}`" for g in protected[:6]) + ").",
        "- **Decision writeback:** Propose new ADRs via `propose_decision` instead of editing canonical history directly.",
    ]
    if checks:
        core_lines.append(f"- **Verification command:** `{checks}`")
    if decisions:
        core_lines.extend(["", "## Recent Decisions (ADRs)", "", *decisions])
    core_lines.append("")

    # Synthesize glob-scoped anti-slop rules directly from built-in + custom slop rules.
    slop_rules = _collect_slop_rules(root, repo_meta)
    ext_globs: set[str] = set()
    for rule in slop_rules:
        for ext in rule["extensions"]:
            if ext == "*":
                continue
            ext_globs.add(f"**/*{ext}")
    if not ext_globs:
        ext_globs.add("**/*")
    globs_str = ", ".join(sorted(ext_globs))

    slop_lines = [
        "---",
        "description: Stead deterministic anti-slop rules synthesized from built-in and workspace custom rules",
        f"globs: {globs_str}",
        "alwaysApply: false",
        "---",
        "",
        f"# Stead Anti-Slop Rules — {title}",
        "",
        "Avoid these deterministic anti-slop patterns enforced by Stead's build and review gates:",
        "",
        "## Hard Rules (Fail Build/Review)",
        "",
    ]
    for rule in [r for r in slop_rules if r["hard"]]:
        scope = ", ".join(rule["extensions"])
        origin = " [custom]" if not rule["builtin"] else ""
        slop_lines.append(f"- `{rule['id']}` (`{scope}`){origin}: {rule['message']}")

    advisory = [r for r in slop_rules if not r["hard"]]
    if advisory:
        slop_lines.extend(["", "## Advisory Rules", ""])
        for rule in advisory:
            scope = ", ".join(rule["extensions"])
            origin = " [custom]" if not rule["builtin"] else ""
            slop_lines.append(f"- `{rule['id']}` (`{scope}`){origin}: {rule['message']}")
    slop_lines.append("")

    return {
        ".cursor/rules/stead-core.mdc": "\n".join(core_lines),
        ".cursor/rules/stead-anti-slop.mdc": "\n".join(slop_lines),
    }


def render_windsurf_rules(root: Path, repo_id: str = "") -> str:
    """Render Windsurf rules (`.windsurf/rules/stead.md` / `.windsurfrules`)."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"
    protected = _protected_path_globs(repo_meta)
    slop_rules = [r for r in _collect_slop_rules(root, repo_meta) if r["hard"]]

    lines = [
        f"# Windsurf Rules — {title}",
        "",
        "Follow `AGENTS.md` as the canonical instruction source and query **Stead MCP** before editing.",
        "",
        "## Guardrails",
        "",
        f"- **Autonomy ceiling:** `{reach}` (never push directly to the default branch; never auto-merge).",
        "- **Retrieve context first:** Call `context_search`, `context_bundle`, and `context_graph` to read specs, ADRs, and dead ends.",
        "- **Fail-before tests:** Add a failing-before/passing-after test for every behavior change.",
        "- **Protected paths:** Do not modify " + ", ".join(f"`{g}`" for g in protected[:6]) + " without explicit approval.",
        "- **Safe writeback:** Use `propose_decision` or `inbox_capture` rather than editing canonical docs directly.",
    ]
    if checks:
        lines.append(f"- **Verification command:** `{checks}`")
    if slop_rules:
        lines.extend(["", "## Hard Anti-Slop Gates", ""])
        for rule in slop_rules:
            scope = ", ".join(rule["extensions"])
            origin = " [custom]" if not rule["builtin"] else ""
            lines.append(f"- `{rule['id']}` (`{scope}`){origin}: {rule['message']}")
    lines.append("")
    return "\n".join(lines)


def _normalize_target(target: str) -> str:
    key = str(target or "all").strip().lower()
    if key not in EXPORT_TARGETS:
        raise ValueError(
            f"unsupported export target {target!r}; choose from {', '.join(EXPORT_TARGETS)}"
        )
    return key


def render_target(root: Path, target: str = "all", repo_id: str = "") -> dict[str, str]:
    """Render relative destination paths -> canonical markdown contents for one target (or ``all``)."""
    key = _normalize_target(target)
    if key == "agents":
        return {"AGENTS.md": render_agents_md(root, repo_id)}
    if key == "skill":
        return {"SKILL.md": render_skill_md(root, repo_id)}
    if key == "claude":
        return {"CLAUDE.md": render_claude_md(root, repo_id)}
    if key == "gemini":
        return {"GEMINI.md": render_gemini_md(root, repo_id)}
    if key == "copilot":
        return {".github/copilot-instructions.md": render_copilot_instructions(root, repo_id)}
    if key == "cursor":
        return render_cursor_rules(root, repo_id)
    if key == "windsurf":
        return {".windsurf/rules/stead.md": render_windsurf_rules(root, repo_id)}

    # target == "all"
    out: dict[str, str] = {}
    for sub in ("agents", "skill", "claude", "gemini", "copilot", "cursor", "windsurf"):
        out.update(render_target(root, sub, repo_id))
    return out


def _target_for_rel_path(rel_path: str) -> str:
    if rel_path == "AGENTS.md":
        return "agents"
    if rel_path == "SKILL.md":
        return "skill"
    if rel_path == "CLAUDE.md":
        return "claude"
    if rel_path == "GEMINI.md":
        return "gemini"
    if rel_path == ".github/copilot-instructions.md":
        return "copilot"
    if rel_path.startswith(".cursor/rules/"):
        return "cursor"
    if rel_path.startswith(".windsurf/") or rel_path == ".windsurfrules":
        return "windsurf"
    return "unknown"


def _content_sha256(canonical_text: str) -> str:
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def _stamp_content(canonical_text: str) -> tuple[str, str]:
    """Attach a deterministic ``<!-- stead-export-sha256: ... -->`` comment header.

    For files beginning with YAML frontmatter (``---``), places the comment
    immediately after the closing ``---`` so frontmatter parsers (Cursor `.mdc`,
    Agent Skills `SKILL.md`) stay valid.
    """
    digest = _content_sha256(canonical_text)
    header = f"<!-- stead-export-sha256: {digest} -->\n"
    if canonical_text.startswith("---\n"):
        end_idx = canonical_text.find("\n---\n", 4)
        if end_idx != -1:
            insert_at = end_idx + len("\n---\n")
            stamped = canonical_text[:insert_at] + header + canonical_text[insert_at:]
            return stamped, digest
    return header + canonical_text, digest


def _extract_header_and_body(disk_text: str) -> tuple[str, str]:
    """Extract embedded sha256 header (if present) and return canonical body without it."""
    match = _SHA_COMMENT_RE.search(disk_text)
    if not match:
        return "", disk_text
    digest = match.group(1)
    stripped = disk_text[:match.start()] + disk_text[match.end():]
    return digest, stripped


def _validate_safe_rel_path(rel_path: str) -> Path:
    raw = str(rel_path or "").strip()
    if not raw or "\\" in raw or raw.startswith("/") or ":" in raw:
        raise ValueError(f"invalid relative export path: {rel_path!r}")
    p = Path(raw)
    if p.is_absolute() or bool(p.anchor) or any(part in ("", ".", "..") for part in p.parts):
        raise ValueError(f"refusing path traversal in export path: {rel_path!r}")
    return p


def _assert_no_symlinks(dest_dir: Path, rel_path: Path) -> Path:
    """Verify neither ``dest_dir`` nor any intermediate/final path component is a symlink."""
    if dest_dir.is_symlink():
        raise ValueError(f"refusing symlink destination directory: {dest_dir}")
    dest_root = dest_dir.resolve()
    cur = dest_dir
    for part in rel_path.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"refusing symlink path inside export destination: {rel_path.as_posix()}")
    resolved_target = cur.resolve()
    if not resolved_target.is_relative_to(dest_root):
        raise ValueError(f"refusing path traversal outside export destination: {rel_path.as_posix()}")
    return cur


def _atomic_write_no_symlink(dest_dir: Path, rel_path: Path, text: str) -> Path:
    target = _assert_no_symlinks(dest_dir, rel_path)
    parent = target.parent
    # Create parent directories one component at a time, refusing symlinks at each step.
    cur = dest_dir
    for part in rel_path.parts[:-1]:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"refusing symlink directory inside export destination: {cur}")
        cur.mkdir(exist_ok=True)
    if target.is_symlink():
        raise ValueError(f"refusing symlink target file: {rel_path.as_posix()}")
    fd, tmp_name = tempfile.mkstemp(prefix=".stead-export-", suffix=".tmp", dir=str(parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        if target.is_symlink():
            raise ValueError(f"refusing symlink target file: {rel_path.as_posix()}")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass  # best-effort cleanup of temp export file on error
        raise
    return target


def export_to_directory(
    root: Path,
    dest_dir: Path,
    *,
    repo_id: str = "",
    target: str = "all",
    overwrite: bool = True,
) -> dict:
    """Safely write rendered agent instruction files into ``dest_dir``.

    Refuses symlinks (at ``dest_dir``, any parent dir, or target file) and path
    traversal. Each written file includes a deterministic
    ``<!-- stead-export-sha256: ... -->`` comment header.
    """
    target_key = _normalize_target(target)
    dest = Path(dest_dir)
    if dest.is_symlink():
        raise ValueError(f"refusing symlink destination directory: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    dest_root = dest.resolve()

    rendered = render_target(root, target_key, repo_id=repo_id)

    # Validate all paths before writing anything.
    validated: list[tuple[str, Path, str]] = []
    for rel_str, canonical in rendered.items():
        rel_p = _validate_safe_rel_path(rel_str)
        _assert_no_symlinks(dest, rel_p)
        validated.append((rel_str, rel_p, canonical))

    written: list[str] = []
    skipped: list[str] = []
    files: list[dict] = []

    for rel_str, rel_p, canonical in validated:
        stamped, digest = _stamp_content(canonical)
        full_path = dest / rel_p
        if full_path.exists() and not overwrite:
            skipped.append(rel_str)
            files.append({
                "path": rel_str,
                "target": _target_for_rel_path(rel_str),
                "sha256": digest,
                "status": "skipped",
            })
            continue
        _atomic_write_no_symlink(dest, rel_p, stamped)
        written.append(rel_str)
        files.append({
            "path": rel_str,
            "target": _target_for_rel_path(rel_str),
            "sha256": digest,
            "status": "written",
        })

    return {
        "ok": True,
        "dest_dir": str(dest_root),
        "repo_id": repo_id,
        "target": target_key,
        "written": written,
        "skipped": skipped,
        "files": files,
    }


def check_export_drift(
    root: Path,
    dest_dir: Path,
    *,
    repo_id: str = "",
    target: str = "all",
    include_missing: bool = False,
) -> list[dict]:
    """Detect exported instruction files in ``dest_dir`` that drifted from Stead context."""
    target_key = _normalize_target(target)
    dest = Path(dest_dir)
    if dest.is_symlink():
        raise ValueError(f"refusing symlink destination directory: {dest}")
    dest_root = dest.resolve()

    rendered = render_target(root, target_key, repo_id=repo_id)
    drifted: list[dict] = []

    for rel_str, canonical in rendered.items():
        rel_p = _validate_safe_rel_path(rel_str)
        expected_sha = _content_sha256(canonical)
        target_name = _target_for_rel_path(rel_str)

        # Check every path component for symlinks without following them.
        cur = dest
        is_sym = False
        for part in rel_p.parts:
            cur = cur / part
            if cur.is_symlink():
                is_sym = True
                break
        if is_sym:
            drifted.append({
                "path": rel_str,
                "target": target_name,
                "status": "symlink",
                "reason": "exported path is a symlink (refused for safety)",
                "expected_sha256": expected_sha,
                "actual_sha256": "",
                "header_sha256": "",
            })
            continue

        if not cur.exists():
            if include_missing:
                drifted.append({
                    "path": rel_str,
                    "target": target_name,
                    "status": "missing",
                    "reason": "exported file is missing",
                    "expected_sha256": expected_sha,
                    "actual_sha256": "",
                    "header_sha256": "",
                })
            continue

        resolved = cur.resolve()
        if not resolved.is_relative_to(dest_root) or not cur.is_file():
            drifted.append({
                "path": rel_str,
                "target": target_name,
                "status": "invalid",
                "reason": "exported path is not a regular file inside destination directory",
                "expected_sha256": expected_sha,
                "actual_sha256": "",
                "header_sha256": "",
            })
            continue

        disk_text = cur.read_text(encoding="utf-8")
        header_sha, disk_body = _extract_header_and_body(disk_text)
        actual_sha = _content_sha256(disk_body)

        if actual_sha == expected_sha and header_sha == expected_sha:
            continue

        if header_sha and header_sha != expected_sha and actual_sha == header_sha:
            status = "stale"
            reason = "Stead canonical context changed since last export"
        elif header_sha and header_sha != actual_sha:
            status = "modified"
            reason = "exported file was manually edited on disk"
        elif not header_sha:
            status = "modified"
            reason = "missing stead-export-sha256 header or manually edited"
        else:
            status = "stale"
            reason = "exported file is out of sync with Stead canonical context"

        drifted.append({
            "path": rel_str,
            "target": target_name,
            "status": status,
            "reason": reason,
            "expected_sha256": expected_sha,
            "actual_sha256": actual_sha,
            "header_sha256": header_sha,
        })

    return drifted
