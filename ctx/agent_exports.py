"""Generate concise AGENTS.md and SKILL.md files bridging external agents to Stead.

Solves context bloat and instruction drift by emitting a compact, budget-capped
AGENTS.md (pointing agents at Stead's MCP tools instead of stuffing full history)
and a standards-compliant SKILL.md for progressive-disclosure workflows.
"""

from __future__ import annotations

from pathlib import Path

from ctx import objects


def _load_repo(root: Path, repo_id: str) -> dict | None:
    if not repo_id:
        return None
    found = objects.find(root, "repo", repo_id)
    if found is None:
        return None
    meta, _body = found[1], found[2]
    return meta


def render_agents_md(root: Path, repo_id: str = "") -> str:
    """Render a concise, budget-capped AGENTS.md pointing agents to Stead MCP."""
    repo_meta = _load_repo(root, repo_id)
    title = str(repo_meta.get("title") or repo_id) if repo_meta else "This Workspace"
    checks = str(repo_meta.get("checks") or "").strip() if repo_meta else ""
    reach = str(repo_meta.get("reach") or "observe").strip() if repo_meta else "observe"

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
        if len(decisions) >= 5:
            break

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
