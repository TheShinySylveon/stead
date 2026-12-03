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
- **MCP 2.0 (`2026-07-28`) & Streamable HTTP (`POST /mcp`):** Supports both standard JSON-RPC 2.0 envelopes and stateless `Mcp-Method` / `Mcp-Name` header routing, deterministic verification gate tools (`slop_check`, `test_quality_check`, `spec_validate`, `metrics_summary`), URI resource templates (`resources/templates/list`), argument completions (`completion/complete`), spec approval elicitation (`elicitation/create`), and interactive MCP Apps HTML cards (`stead://ui/spec/<id>`).
- **Workflow prompts (`prompts/list` & `prompts/get`):** Exposes `stead:draft-spec`, `stead:review-branch`, `stead:triage-inbox`, and `stead:onboard-repo` with live workspace context.
- **Cockpit:** Settings → **Server & People** → **IDE & MCP Server** exposes the client selector, `Public-only` and `Allow inbox/task writes` toggles, **Generate Config** / **Copy**, **Run MCP Self-Test**, **Run ACP Self-Test**, **Run Context Bench**, **Desktop Integrations**, and multi-target agent export buttons.

## Tools exposed

### Read-only tools (always enabled)

| Tool | Purpose |
|---|---|
| `context_search` | FTS5 BM25 + substring (and optional RRF hybrid semantic) search across one or multiple repos (`repo` / `repos`, plus `global: true` for mounted peer `.stead/` workspaces) |
| `context_bundle` | Budgeted, provenance-tagged two-tier context bundle for a contribution/spec |
| `context_timeline` | Chronological timeline across context objects, runs, and events (`repos` and `global: true` mount federation supported) |
| `context_read` | Read full frontmatter and markdown body of one context object by `id`+`type` or `context/` path |
| `context_graph` | Traverse incoming and outgoing frontmatter relations (including cross-repo links and inline `[[wikilinks]]`) up to N hops |
| `status` | Project task counts by status, linked docs/meetings, and recent factory runs |
| `doctor` | Structured frontmatter, relation, date, index, and optional `drift: true` lint report |
| `slop_check` | Run deterministic anti-slop checks on a contribution build diff, a workspace/repo-anchored file path, or inline source text (`text` + `rel_path`) |
| `test_quality_check` | Run deterministic multi-language hollow-test and tautological-assertion checks on a contribution branch diff, a test file path, or an inline unified `diff` |
| `spec_validate` | Validate a contribution spec's acceptance criteria, deterministic gate flags, and SHA-256 body approval state |
| `metrics_summary` | Collect deterministic dogfood build, review, failure, and spend metrics from durable build records (`repo`, `since`) |

> Note: The four verification gate tools (`slop_check`, `test_quality_check`, `spec_validate`, `metrics_summary`) are advertised to clients negotiating MCP protocol `2025-03-26`, `2025-06-18`, or `2026-07-28` and on stateless HTTP `POST /mcp`. In `--public-only` mode, arbitrary filesystem `path` arguments on `slop_check` / `test_quality_check` and `drift: true` on `doctor` are disabled.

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
| `stead://ui/spec/<id>` | `text/html` | Self-contained offline interactive HTML card (MCP App) rendering a contribution spec, criteria checklist, gate flags, and approval state |

## Resource templates, completions & elicitation

- **Resource templates (`resources/templates/list`):**

| URI template | MIME type | Description |
|---|---|---|
| `stead://repo/{repo}` | `text/markdown` | Repository frontmatter metadata and markdown notes by repo ID |
| `stead://wiki/{repo}/{+page}` | `text/markdown` | Generated wiki page (`home`, `overview`, `specs/<id>`, `decisions/<id>`, `glossary/<id>`) |
| `stead://ui/spec/{contribution}` | `text/html` | Interactive MCP App review card for one contribution spec |

- **Resource subscriptions (`resources/subscribe` & `resources/unsubscribe`):** Subscribes to `stead://` URIs while enforcing `--public-only` visibility rules.
- **Argument completions (`completion/complete`):** Autocompletes `repo` and `contribution` IDs (plus wiki `page` names) for `ref/prompt` and `ref/resource` requests.
- **Spec approval elicitation (`elicitation/create`):** Constructs a form schema asking the operator to confirm SHA-256-bound spec approval (`approve`), pick an execution `reach` ceiling, and add an optional `steer_note`.

## Streamable HTTP (`POST /mcp`)

When the Cockpit server (`python -m stead ui`) is running, it exposes a stateless MCP 2.0 (`2026-07-28`) HTTP endpoint at `POST /mcp` with no prior session handshake required. Clients can send either a standard JSON-RPC 2.0 body or header-routed stateless requests using `Mcp-Method` and `Mcp-Name` (plus optional `Mcp-Protocol-Version`):

```bash
# Standard JSON-RPC 2.0 envelope
curl -s -X POST http://127.0.0.1:8765/mcp \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

# Stateless MCP 2.0 header routing (Mcp-Method + Mcp-Name)
curl -s -X POST http://127.0.0.1:8765/mcp \
  -H 'Content-Type: application/json' \
  -H 'Mcp-Method: tools/call' \
  -H 'Mcp-Name: spec_validate' \
  -d '{"contribution":"contribution-my-org-my-repo-issue-42"}'
```

## Agent Client Protocol — ACP (`python -m stead acp`)

Stead ships a zero-dependency **ACP** JSON-RPC 2.0 stdio server (`protocolVersion: "2025-11-01"`) so ACP-compatible editors (Zed, JetBrains, Neovim) can query Stead context directly:

- `python -m stead acp serve [--public-only] [--use-model]` — run the ACP server over stdio (newline-delimited JSON or `Content-Length` framing). Works deterministically offline by default; pass `--use-model` to draft provenance-cited answers with your configured `draft` model.
- `python -m stead acp check [--public-only] [--json]` — run an in-memory ACP round-trip self-test.
- **Supported methods:** `initialize`, `ping`, `session/new` (accepts explicit `repo` or auto-resolves the Stead repo matching `cwd` via `code_path`), `session/load`, `session/cancel`, and `session/prompt` (streams `session/update` notifications for `plan` steps and `agent_message_chunk` output, citing retrieved specs, ADRs, and dead ends).

### Zed configuration (`~/.config/zed/settings.json`)

```json
{
  "agent_servers": {
    "Stead": {
      "command": "python",
      "args": ["-m", "stead", "--root", "/path/to/your/stead-workspace", "acp", "serve"]
    }
  }
}
```

## Universal instruction sync (`python -m stead mcp export`)

Keep instruction files across coding-agent harnesses aligned with Stead's autonomy ceiling, verification command, protected paths, anti-slop rules, and recent ADRs without manual copy-paste:

```bash
python -m stead mcp export --target all --repo repo-my-org-my-repo --out /path/to/repo
python -m stead mcp export --target all --repo repo-my-org-my-repo --out /path/to/repo --check-drift --json
```

| `--target` | Generated file(s) | Notes |
|---|---|---|
| `agents` | `AGENTS.md` | Budget-capped canonical pointer to Stead MCP tools, checks, and recent ADRs |
| `skill` | `SKILL.md` | Portable Agent Skill (`name: stead-context`) |
| `claude` | `CLAUDE.md` | Thin `@AGENTS.md` bridge + Stead MCP slash commands |
| `gemini` | `GEMINI.md` | Thin `@AGENTS.md` bridge + Stead MCP workflow pointers |
| `cursor` | `.cursor/rules/stead-core.mdc`, `.cursor/rules/stead-anti-slop.mdc` | Always-apply core rules + glob-scoped rules synthesized from built-in and custom anti-slop rules |
| `copilot` | `.github/copilot-instructions.md` | Guardrails, protected paths, and anti-slop rules for Copilot coding agent & Code Review |
| `windsurf` | `.windsurf/rules/stead.md` | Guardrails and hard anti-slop gates for Windsurf |
| `all` | All of the above | Writes every target atomically |

Every exported file is stamped with a deterministic `<!-- stead-export-sha256: ... -->` comment header (placed after YAML frontmatter for `.mdc` and `SKILL.md`). Pass `--check-drift` to detect stale or manually modified exports in CI; symlink destinations and path traversal are unconditionally refused.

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
