# Built-in Stead MCP Server (`python -m stead mcp`)

Stead ships a **zero-dependency, stdlib-only, strictly read-only** [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) stdio server so external coding agents can query Stead's markdown context, budgeted bundles, chronological timeline, cross-repo relation graph, project status, and doctor checks directly — without vendor SDKs or network services.

## Safety guarantees

- **Strictly read-only:** never writes markdown files, never runs shell commands, never pushes to git or GitHub/GitLab.
- **Public/private split:** `context_bundle` defaults to `include_private: false`. Pass `--public-only` (`python -m stead mcp --public-only`) to hide all private notes, meetings, and projects when connecting an untrusted or OSS-scoped agent.
- **Stdlib only:** runs with plain Python 3.11+ over JSON-RPC 2.0 stdio (supporting both newline-delimited JSON and `Content-Length` framing).

## Tools exposed

| Tool | Purpose |
|---|---|
| `context_search` | FTS5 BM25 + substring search across one or multiple repos (`repo` / `repos`) |
| `context_bundle` | Budgeted, provenance-tagged two-tier context bundle for a contribution/spec |
| `context_timeline` | Chronological timeline across context objects, runs, and events (`repos` federation supported) |
| `context_read` | Read full frontmatter and markdown body of one context object by `id`+`type` or `context/` path |
| `context_graph` | Traverse incoming and outgoing frontmatter relations (including cross-repo edges) up to N hops |
| `status` | Project task counts by status, linked docs/meetings, and recent factory runs |
| `doctor` | Structured frontmatter, relation, date, and index lint report |

## Client configuration

Replace `/path/to/your/stead-workspace` with your Stead workspace root.

### Claude Code / Antigravity / Cursor (`mcpServers` JSON)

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
