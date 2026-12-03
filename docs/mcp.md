# Built-in Stead MCP Server (`python -m stead mcp`)

Stead ships a **zero-dependency, stdlib-only** [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) stdio server so external coding agents can query Stead's markdown context, budgeted bundles, chronological timeline, cross-repo relation graph, wiki spaces, project status, and doctor checks directly — without vendor SDKs or network services.

## Safety guarantees

- **Read-only by default:** never writes markdown files, never runs shell commands, never pushes to git or GitHub/GitLab unless `--allow-writes` is explicitly passed.
- **Opt-in safe write governance (`--allow-writes`):** unlocks `inbox_capture`, `propose_decision`, and `task_set_status`, which only write unsorted notes/decision proposals into `inbox/` or update existing task statuses (keeping markdown and `state.db` in sync). Canonical documents in `context/documents/` are never overwritten directly.
- **Public/private split:** `context_bundle` defaults to `include_private: false`. Pass `--public-only` (`python -m stead mcp --public-only`) to hide all private notes, meetings, projects, private wiki pages, and disable write tools when connecting an untrusted or OSS-scoped agent.
- **Stdlib only:** runs with plain Python 3.11+ over JSON-RPC 2.0 stdio (supporting both newline-delimited JSON and `Content-Length` framing).

## CLI subcommands & Cockpit parity

- `python -m stead mcp serve [--public-only] [--allow-writes]` — start the MCP stdio server (default when subcommand is omitted).
- `python -m stead mcp config --client claude-code|cursor|codex|windsurf|antigravity [--public-only] [--allow-writes] [--json]` — print ready-to-paste client configuration.
- `python -m stead mcp check [--public-only] [--allow-writes] [--json]` — run an in-memory JSON-RPC round-trip self-test.
- `python -m stead mcp export --target agents|skill|claude|gemini|cursor|copilot|windsurf|all [--repo ID] [--out PATH] [--check-drift] [--json]` — generate budget-capped, drift-checked instruction files across agent harnesses (`AGENTS.md`, `SKILL.md`, `CLAUDE.md`, `GEMINI.md`, Cursor `.mdc`, GitHub Copilot, Windsurf).
- `python -m stead acp serve [--public-only] [--use-model]` and `python -m stead acp check [--public-only] [--json]` — run or self-test the zero-dependency **Agent Client Protocol (ACP)** stdio server for Zed and JetBrains.
- **MCP 2.0 (`2026-07-28`) & Streamable HTTP (`POST /mcp`):** Supports both standard JSON-RPC 2.0 envelopes and stateless `Mcp-Method` / `Mcp-Name` header routing, deterministic verification gate tools (`slop_check`, `test_quality_check`, `spec_validate`, `metrics_summary`), URI resource templates (`resources/templates/list`), argument completions (`completion/complete`), spec elicitation, and interactive MCP Apps HTML cards (`stead://app/spec/<id>`).
- **Workflow prompts (`prompts/list` & `prompts/get`):** Exposes `stead:draft-spec`, `stead:review-branch`, `stead:triage-inbox`, and `stead:onboard-repo` with live workspace context.
- **Cockpit:** Settings → **Server & People** → **IDE & MCP Server** exposes the client selector, `Public-only` and `Allow inbox/task writes` toggles, **Generate Config** / **Copy**, **Run MCP Self-Test**, **Run ACP Self-Test**, **Run Context Bench**, **Desktop Integrations**, and multi-target agent export buttons.

## Tools exposed

### Read-only tools (always enabled)

| Tool | Purpose |
|---|---|
| `context_search` | FTS5 BM25 + substring search across one or multiple repos (`repo` / `repos`, plus `global: true` for mounted peer `.stead/` workspaces) |
| `context_bundle` | Budgeted, provenance-tagged two-tier context bundle for a contribution/spec |
| `context_timeline` | Chronological timeline across context objects, runs, and events (`repos` and `global: true` mount federation supported) |
| `context_read` | Read full frontmatter and markdown body of one context object by `id`+`type` or `context/` path |
| `context_graph` | Traverse incoming and outgoing frontmatter relations (including cross-repo edges) up to N hops |
| `status` | Project task counts by status, linked docs/meetings, and recent factory runs |
| `doctor` | Structured frontmatter, relation, date, index, and optional `drift: true` lint report |

### Opt-in write tools (`--allow-writes`, disabled in `--public-only`)

| Tool | Purpose |
|---|---|
| `inbox_capture` | Write an unsorted note into `inbox/` (`title`, optional `body`, optional `kind`) |
| `propose_decision` | Write a structured ADR/decision proposal into `inbox/` (`title`, `summary`, optional `repo`, `project`) |
| `task_set_status` | Update an existing task's status (`to-do`, `doing`, `done`, `blocked`) in markdown and `state.db` |

## Resources exposed (`resources/list` & `resources/read`)

| URI | MIME type | Content |
|---|---|---|
| `stead://repos` | `application/json` | Summary of visible repositories |
| `stead://repo/<repo_id>` | `text/markdown` | Repository frontmatter metadata and markdown notes |
| `stead://wiki/<repo_id>/home` | `text/markdown` | Generated wiki space home summary and page index |
| `stead://wiki/<repo_id>/<page>` | `text/markdown` | Generated wiki section or child page (private pages blocked in `--public-only`) |

## Client configuration

Generate a workspace-specific snippet with `python -m stead mcp config --client <name>` (or in the Cockpit under **Settings → Server & People → IDE & MCP Server**). Replace `/path/to/your/stead-workspace` with your Stead workspace root.

### Claude Code / Antigravity / Cursor / Windsurf (`mcpServers` JSON)

```json
{
  "mcpServers": {
    "stead": {
      "command": "python",
      "args": ["-m", "stead", "--root", "/path/to/your/stead-workspace", "mcp"]
    }
  }
}
```

### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.stead]
command = "python"
args = ["-m", "stead", "--root", "/path/to/your/stead-workspace", "mcp"]
```

### Public-only mode for OSS contributions

```json
{
  "mcpServers": {
    "stead-public": {
      "command": "python",
      "args": ["-m", "stead", "--root", "/path/to/your/stead-workspace", "mcp", "--public-only"]
    }
  }
}
```
