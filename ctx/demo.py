"""Self-contained demo workspace seeder and cleaner for first-run evaluation.

Seeds a realistic, offline-only demo project (project, repo, constitution,
decision ADR, glossary, tasks, feature spec, merged PR record, and inbox item)
into the workspace so new users can explore Pipeline, Wiki, Tasks, Inbox, and
Ctrl+K search immediately without configuring a repo, GitHub token, or model.

Every created path is recorded in gitignored ``stead.json`` (``ui.demo_files``)
so ``clear_demo`` removes only demo artifacts and never touches user files.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from ctx import config, db, factory, objects

DEMO_PROJECT_ID = "project-stead-demo"
DEMO_REPO_ID = "repo-demo-acme-api"


class DemoError(Exception):
    """Raised when demo seeding or clearing fails."""


def _demo_objects(today: str) -> list[tuple[str, str, dict, str]]:
    """Return list of (otype, filename, frontmatter_dict, markdown_body)."""
    return [
        (
            "project",
            "stead-demo.md",
            {
                "id": DEMO_PROJECT_ID,
                "type": "project",
                "title": "Acme API (Demo)",
                "created": today,
                "updated": today,
                "status": "active",
                "tags": ["demo"],
            },
            (
                "# Acme API (Demo)\n\n"
                "Sample local workspace created by Stead Demo mode. Every item here is a plain "
                "Markdown file with YAML frontmatter indexed in local SQLite.\n\n"
                "- Repo: `repo-demo-acme-api`\n"
                "- Constitution: `document-acme-api-constitution`\n"
                "- Try **Pipeline & Repos**, **Wiki**, **Tasks**, or press `Ctrl+K` to search.\n"
            ),
        ),
        (
            "repo",
            "demo-acme-api.md",
            {
                "id": DEMO_REPO_ID,
                "type": "repo",
                "title": "Acme API",
                "created": today,
                "updated": today,
                "status": "active",
                "kind": "own",
                "project": DEMO_PROJECT_ID,
                "trigger": "on-demand",
                "reach": "observe",
                "notes": "Demo service repository (offline only; no remote GitHub writes).",
                "tags": ["demo"],
            },
            (
                "# Acme API\n\n"
                "Demo HTTP API service. Autonomy is set to `observe` (read-only/local drafts).\n\n"
                "Link your own local repository in **Pipeline & Repos** whenever you're ready.\n"
            ),
        ),
        (
            "document",
            "acme-api-constitution.md",
            {
                "id": "document-acme-api-constitution",
                "type": "document",
                "title": "Constitution — Acme API",
                "created": today,
                "updated": today,
                "project": DEMO_PROJECT_ID,
                "tags": ["constitution", "builtin", "demo"],
                "related": [DEMO_REPO_ID],
            },
            (
                "# Constitution — Acme API\n\n"
                "Planning baseline for Acme API. Feature builds check plans against these rules.\n\n"
                "## Principles\n\n"
                "- **Small diffs:** Keep PRs focused and easy to review.\n"
                "- **Tests first:** Every behavior change gets a failing test before the fix.\n"
                "- **Zero hidden state:** Decisions and specs live in Markdown alongside the code.\n"
                "- **Safety:** Never push to the default branch or bypass branch protection.\n"
            ),
        ),
        (
            "document",
            "adr-001-token-bucket-rate-limiting.md",
            {
                "id": "document-adr-001-token-bucket-rate-limiting",
                "type": "document",
                "title": "ADR-001: Token Bucket Rate Limiting",
                "created": today,
                "updated": today,
                "project": DEMO_PROJECT_ID,
                "tags": ["decision", "demo"],
                "related": [DEMO_REPO_ID],
            },
            (
                "# ADR-001: Token Bucket Rate Limiting\n\n"
                "## Context\n"
                "Public API endpoints need predictable burst handling without external Redis dependencies "
                "for single-node deployments.\n\n"
                "## Decision\n"
                "Use an in-memory per-key token bucket with configurable refill rate and burst capacity, "
                "returning standard `Retry-After` headers on HTTP 429.\n\n"
                "## Consequences\n"
                "- Zero extra infrastructure for local and single-node installs.\n"
                "- Multi-node deployments can swap the bucket store behind the same interface later.\n"
            ),
        ),
        (
            "document",
            "acme-api-glossary.md",
            {
                "id": "document-acme-api-glossary",
                "type": "document",
                "title": "Glossary — Acme API",
                "created": today,
                "updated": today,
                "project": DEMO_PROJECT_ID,
                "tags": ["glossary", "demo"],
                "related": [DEMO_REPO_ID],
            },
            (
                "# Glossary — Acme API\n\n"
                "- **Autonomy rung:** Per-repo ceiling (`observe`, `spec`, `build`, `deliver`).\n"
                "- **Context bundle:** Budgeted, provenance-tagged slice of context assembled for one task.\n"
                "- **Token bucket:** Rate-limiter algorithm chosen in ADR-001.\n"
            ),
        ),
        (
            "task",
            "demo-explore-cockpit.md",
            {
                "id": "task-demo-explore-cockpit",
                "type": "task",
                "title": "Explore Pipeline, Wiki, and Ctrl+K search",
                "created": today,
                "updated": today,
                "status": "doing",
                "project": DEMO_PROJECT_ID,
                "tags": ["demo"],
            },
            (
                "Click through **Pipeline & Repos** to inspect the sample feature spec, "
                "open **Wiki** to browse generated ADR and glossary pages, or press `Ctrl+K` "
                "to test full-text FTS5 search.\n"
            ),
        ),
        (
            "task",
            "demo-link-real-repo.md",
            {
                "id": "task-demo-link-real-repo",
                "type": "task",
                "title": "Link your own local repository",
                "created": today,
                "updated": today,
                "status": "to-do",
                "project": DEMO_PROJECT_ID,
                "tags": ["demo"],
            },
            (
                "Open **Pipeline & Repos** to add one of your own repositories, set its `code_path`, "
                "and auto-detect its test command.\n"
            ),
        ),
        (
            "task",
            "demo-connect-mcp.md",
            {
                "id": "task-demo-connect-mcp",
                "type": "task",
                "title": "Connect your IDE via Stead MCP",
                "created": today,
                "updated": today,
                "status": "done",
                "project": DEMO_PROJECT_ID,
                "tags": ["demo"],
            },
            (
                "Open **Settings → Server & People → IDE & MCP Server** to generate a ready-to-paste "
                "config for Claude Code, Cursor, Codex, Windsurf, or Antigravity.\n"
            ),
        ),
        (
            "contribution",
            "demo-acme-api-issue-42.md",
            {
                "id": "contribution-demo-acme-api-issue-42",
                "type": "contribution",
                "title": "Add Retry-After header to HTTP 429 rate-limit responses",
                "created": today,
                "updated": today,
                "repo": DEMO_REPO_ID,
                "kind": "issue",
                "number": 42,
                "role": "author",
                "state": "open",
                "visibility": "public",
                "tags": ["feature-spec", "demo"],
                "related": ["document-adr-001-token-bucket-rate-limiting"],
            },
            (
                "# Add Retry-After header to HTTP 429 rate-limit responses\n\n"
                "## Problem\n"
                "When the token bucket rejects a request with HTTP 429, clients currently receive "
                "no guidance on how long to wait before retrying.\n\n"
                "## Plan\n"
                "1. Return integer seconds until the next token is available from `TokenBucket.consume()`.\n"
                "2. Set the `Retry-After` HTTP response header on all 429 responses.\n"
                "3. Add unit tests verifying the header value is a positive integer and absent on 200 responses.\n\n"
                "## Acceptance criteria\n"
                "- [ ] HTTP 429 responses include a `Retry-After` header with integer seconds >= 1.\n"
                "- [ ] HTTP 200 responses do not include `Retry-After`.\n"
                "- [ ] Automated test fails before the change and passes after.\n"
            ),
        ),
        (
            "contribution",
            "demo-acme-api-pr-41.md",
            {
                "id": "contribution-demo-acme-api-pr-41",
                "type": "contribution",
                "title": "Implement in-memory token bucket middleware",
                "created": today,
                "updated": today,
                "repo": DEMO_REPO_ID,
                "kind": "pr",
                "number": 41,
                "role": "author",
                "state": "merged",
                "ci": "pass",
                "visibility": "public",
                "tags": ["demo"],
            },
            (
                "# Implement in-memory token bucket middleware\n\n"
                "Merged reference PR implementing ADR-001.\n"
            ),
        ),
    ]


def demo_status(root: Path) -> dict:
    """Return demo mode status and tracked demo file list."""
    st = config.demo_state(root)
    return {
        "ok": True,
        "demo_mode": bool(st["enabled"]),
        "tracked_count": len(st["files"]),
        "files": list(st["files"]),
    }


def seed_demo(root: Path) -> dict:
    """Seed the self-contained demo workspace into ``root`` and index it."""
    root.mkdir(parents=True, exist_ok=True)
    factory.seed_builtin_factories(root)
    if not db.db_path(root).exists():
        db.init_db(root)

    today = date.today().isoformat()
    created: list[str] = []
    for otype, filename, meta, body in _demo_objects(today):
        folder = root / "context" / objects.TYPE_DIRS[otype]
        path = folder / filename
        if not path.exists():
            objects.write_object(root, otype, path, meta, body)
            created.append(path.relative_to(root).as_posix())

    inbox_dir = root / "inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    inbox_file = inbox_dir / "demo-triage-idea.md"
    if not inbox_file.exists():
        inbox_file.write_text(
            "# Idea: cache health-check status for 5 seconds\n\n"
            "Drop quick thoughts, meeting snippets, or `.eml`/`.ics` imports into Inbox, "
            "then file them as a Document, Meeting, or Task when ready.\n",
            encoding="utf-8",
        )
        created.append(inbox_file.relative_to(root).as_posix())

    existing = config.demo_state(root).get("files") or []
    tracked = sorted(set(existing) | set(created))
    config.save_demo_state(root, True, tracked)
    # Re-index repos so repos table stays in sync
    db.init_db(root, reset=False)

    return {
        "ok": True,
        "demo_mode": True,
        "project": DEMO_PROJECT_ID,
        "repo": DEMO_REPO_ID,
        "created_count": len(created),
        "files": tracked,
    }


def clear_demo(root: Path) -> dict:
    """Remove only the files seeded by ``seed_demo`` and disable demo mode."""
    state = config.demo_state(root)
    tracked = list(state.get("files") or [])
    removed = 0
    resolved_root = root.resolve()
    for rel in tracked:
        path = (resolved_root / rel).resolve()
        try:
            path.relative_to(resolved_root)
        except ValueError:
            continue
        if not path.is_file():
            continue
        if rel.startswith("context/"):
            objects.remove_object(resolved_root, path)
        else:
            path.unlink()
        removed += 1

    config.save_demo_state(root, False, [])
    if (root / "state.db").is_file():
        db.init_db(root, reset=False)

    return {
        "ok": True,
        "demo_mode": False,
        "removed_count": removed,
    }
