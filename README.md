# Stead

**Rent the model. Own the context.**

[![CI](https://github.com/TheShinySylveon/stead/actions/workflows/ci.yml/badge.svg)](https://github.com/TheShinySylveon/stead/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/TheShinySylveon/stead)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](docs/getting-started.md)

Stead is a local workspace for projects, tasks, notes, and GitHub work. It stores
context in plain Markdown you can read and version with Git. Browse those files
in the cockpit or use the CLI; neither requires a model or an account.

With a model configured, a **factory** can draft a spec from an issue, build the
approved change on a separate branch, and run the repo's checks. Each repo has
its own limit: for example, draft a plan only, open a PR, or merge after the
configured checks pass. Build records go back into the same Markdown store.

See [MVP status and roadmap](docs/mvp.md) for what's shipped and
[the issue-to-merge walkthrough](docs/walkthrough.md) for a real run, including
where a person had to step in.

## Quick start

Requires Python 3.11+ (tested on 3.11–3.14). Base `stead` has **zero third-party runtime dependencies** (Python standard library only). Optional modular capability extras unlock accelerated local features while degrading gracefully to stdlib fallbacks when absent: `stead[rag]` (local ONNX embeddings via `fastembed` + `numpy`), `stead[code]` (multi-language `tree-sitter` repo map & symbol drift), `stead[security]` (AES-256-GCM encrypted backups & Discord Ed25519 via `cryptography`), and `stead[live]` (instant filesystem watching via `watchfiles` and Socket Mode via `websockets`).

Install from a GitHub Release wheel or PyPI (`pipx` / `uv tool` / `pip` — shipped factories are bundled in the wheel) or clone the repo directly. Follow [Getting started](docs/getting-started.md#install) for Windows or Linux. Keep the app and your workspace in separate folders so replacing the app never touches your notes, and use `stead upgrade` to pull newly shipped factory prompts and evals into an existing workspace. Open **http://127.0.0.1:8765/** and walk through the 3-step Welcome setup (no model or login required). The guide also covers setup without a browser.

![Stead cockpit in Advanced mode, showing a fictional project's task board with four status columns](docs/images/cockpit.png)

![Welcome to Stead: create a local workspace with a project title and optional GitHub URL](docs/images/welcome.png)

## What you get

- **One connected graph.** Projects, tasks, documents, meetings, and repos linked
  by relations in flat-YAML-frontmatter markdown, with cross-repo relation graph
  traversal (`stead context graph` + Cockpit reader **Related graph**) and
  external peer `.stead/` mounts (`stead context mount` + `--global`
  search/timeline). Git is the audit trail.
- **Two readers, FTS5/hybrid retrieval, MCP 2.0 & ACP.** Agents get
  character-budgeted, provenance-tagged bundles (`stead context bundle`,
  benchmarkable via `stead context bench`), BM25 + RRF hybrid & graph-boosted
  search (`stead context search`), `.stead/` export/hydration
  (`stead context publish` / `hydrate`), universal instruction sync
  (`stead mcp export --target agents|skill|claude|gemini|cursor|copilot|windsurf|all`),
  a zero-dependency stdlib **MCP 2.0** server over stdio and stateless Streamable
  HTTP (`POST /mcp` with `Mcp-Method`/`Mcp-Name`, tools, resource templates,
  prompts, completions, elicitation, and MCP Apps), and a zero-dep **ACP**
  stdio agent server (`stead acp serve` / `stead acp check`) for Zed/JetBrains;
  people get a Confluence-style wiki with `#wiki/<repo>/<page>` URLs. No second
  store to drift.
- **One autonomy dial per repo, any forge or tracker.** Choose `observe / spec / build / deliver`
  per repo. Legacy values still work; `ghost` and `draft-pr` retain their distinct
  limits. Deliver requires an explicit per-repo setting and never bypasses branch
  protection. Forge adapters support GitHub (`gh`), GitLab (`glab`, including
  `stead sync gitlab`), Forgejo (`tea`), and air-gapped `local` Git checkouts;
  read-only tracker adapters sync Linear and Jira (`stead sync tracker`), and
  `stead pr-triage` triages cached inbound PRs.
- **Factories that execute.** Four shipped pipelines — contribution digest,
  project status, feature-builder, context maintenance — plus starter scaffolds
  (`stead factory new --template`), plan, assemble, and (with a model) edit code
  (with `worktree_setup`, `--profile micro`, live mid-build `stead steer`,
  fan-out `spec split --dag --stack` DAGs, and stacked PR branch management via
  `stead stack status` / `restack`), run checks (host, Docker, Podman, gVisor
  `vm`, or hardened `.devcontainer` isolation), stream live progress & token/cost
  telemetry from pluggable CLI executors (`claude-code`, `codex`, `gemini-cli`,
  `opencode`, `aider`), handle local pre-PR review notes (`review-note` +
  `address --local`) and proof-of-work walkthroughs, repair failing CI
  (`stead repair` with flaky retries), and deliver under the repo's ceiling with
  parallel worktree builds (`factory watch --workers N`).
- **Write-back, SARIF/OTel, backups & cross-OS scheduling.** Builds that reach
  the model write a versioned `build-record`. Lifecycle events go to
  `history/events.jsonl` (compacted quarterly via `stead context compact`);
  decisions and glossary terms are only *proposed* to the inbox (including
  `.vtt`/`.srt` meeting transcripts and desktop Raycast / Web Clipper
  `stead integrations`), never quietly written. Deterministic gates (`slop`,
  `test-quality`, `doctor`) emit OASIS **SARIF 2.1.0** (`--format sarif`),
  optional zero-dep **OpenTelemetry** (`gen_ai.*`) OTLP/HTTP spans trace model
  calls, verified backups support optional AES-256-GCM encryption
  (`stead backup --encrypt`), `stead schedule install` / `--uninstall` works
  natively on Windows, macOS (`launchd`), and Linux (`systemd`/cron), and
  `stead gc` keeps workspaces clean.
- **A browser cockpit or the CLI.** Strict CLI ↔ GUI parity — an offline local
  cockpit with an interactive **3-step Welcome wizard** (with 1-click **Explore
  demo workspace**, local tool & Ollama/LM Studio detection, and a dismissible
  **Getting Started** checklist), `STEAD_ROOT` & saved default workspace
  auto-discovery (`stead workspace use`), **System / Dark / Light** themes
  (`stead settings theme` + `prefers-color-scheme`), **Simplified** (5 core
  views) and **Advanced** (all 10 views) modes, a `Ctrl+K` command palette with
  ranked/fuzzy and FTS5 body search, Linear-style `g` keyboard chords (`?`
  cheat sheet), resilient SSE live progress with persisted Background Jobs,
  inline per-task cancel, and outbound OS desktop + Slack/Discord/webhook
  alerts (`stead notify`), an interactive unified/side-by-side diff explorer
  with offline syntax highlighting, per-file Viewed checkboxes, local review
  notes, and `VS Code`/`Cursor` deep-links, inline SVG `depends_on` DAGs, a
  Trust & Spend telemetry strip, drag-and-drop task board with undo, Wiki focus
  mode, slide-over drawers with optimistic concurrency (`409 Conflict`), named
  `executor: cli` presets (`claude-code`, `codex`, `gemini-cli`, `opencode`,
  `aider`), and an optional hardened shared Docker server
  ([deploy](docs/deploy.md)) with persistent SQLite sessions, RBAC, per-repo
  ACLs, CSP nonces, audit log, `/healthz`, and native TLS.
- **Per-role model profiles, multi-turn prompt caching, readiness bench & global spend caps.** Bind separate
  connections for `build`, `draft`, `review`, `address`, and `judge` (including
  built-in `openai`, `anthropic`, `gemini`, `grok`, `openrouter`, `ollama`,
  `lmstudio`, and `custom` presets, multi-turn `messages` with Anthropic
  ephemeral prompt-caching breakpoints, and automatic HTTP 429/5xx retry), verify
  any model with `stead model bench` (`--suite core|role|all` + persisted
  comparison history), enforce daily/monthly USD spend caps across *all* model
  roles, gate prompt promotion with recorded judge evals, and run live pipeline
  replay (`stead eval replay --live`).

## Build checks

Stead checks the spec before building and runs the repo's tests before delivery.
These checks complement human review:

- **Planning before code, always.** A build refuses to start without a spec and
  an approved plan; autonomy changes what the agent may produce, never whether
  it plans. Rejected approaches are recorded as private dead-end memory
  (`stead spec reject`) so later drafts do not repeat them.
- **Spec validation & acceptance checks.** A spec is refused if it's too vague,
  too large, has no acceptance criteria, or asks for a value a hardcoded number
  could satisfy — a "score" or "non-zero float" gets flagged `fabricated-value`
  before any code is written. Optional per-spec `acceptance:` commands bind to
  the approval hash and run during build or via `stead spec acceptance`.
- **Fail-before, pass-after & hollow-test gates.** The build maps acceptance
  criteria to tests. When enabled, Stead checks that new tests contain real
  assertions (`stead test-quality`, rejecting smoke-only or tautological tests)
  and fail without the change before passing with it.
- **Anti-slop gate on diff hunks.** Deterministic, language-agnostic built-in
  and custom rules (`stead slop`, `context/slop-rules.json`) refuse hard
  findings (bare `except:`, `gets(`, `%`-format, commented-out code, dead
  branches) and nudge on advisory ones (debug `print`, `console.log`, `any`
  types). The repo's own linter via `checks:` stays the authoritative gate —
  Stead layers on top, it doesn't replace it.
- **Honest CI.** The build runs the repo's checks and reports them truthfully.
  Nothing is claimed green that wasn't checked.

## Build records and metrics

The context outlives the model, and the system gets stricter over time. Every
build that reaches the model — success or failure — writes a versioned
`build-record` into the same graph. A human marks each one against the correctness
rubric. When a build is wrong, that verdict feeds back two ways:

- **Mistake → rule.** Mark a build incorrect with
  `stead metrics mark ID --correct false --rule "…"`, and the described check
  is proposed to the inbox as a candidate anti-slop rule. A failure becomes a
  future automated check instead of a repeat.
- **The ledger.** `stead metrics` reports what actually happened — builds,
  failure rate, share merged after review, hand-checked correct vs. committed —
  so the number you ship is real, never invented.

## Safety

Stead can run code and merge it. The threat model, the merge gates, and exactly
what leaves the machine: **[docs/trust.md](docs/trust.md)**. It's 0.1.1 — the
known limits (no per-object shared-server permissions, opt-in check sandboxing,
reviewer strength) live there too.

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Requirements, wheel/clone install, first command |
| [MVP](docs/mvp.md) | What shipped, what remains for the external pilot, and what’s deferred |
| [First run](docs/first-run.md) | Welcome, and what it refuses to do |
| [Walkthrough](docs/walkthrough.md) | A real issue-to-merge run and where a person stepped in |
| [Concepts](docs/concepts.md) | Files, the index, public and private, the glossary |
| [Trust](docs/trust.md) | Threat model, merge gates, and what leaves the machine |
| [Cockpit](docs/cockpit.md) | The browser UI |
| [CLI](docs/cli.md) | Every command |
| [MCP Server](docs/mcp.md) | Built-in stdlib stdio MCP server (`stead mcp`) for external agents |
| [Factories](docs/factories.md) | The four workflows and custom factory scaffolds |
| [Models](docs/models.md) | Model profiles, role bindings, bench, and evals |
| [Spec Kit](docs/spec-kit-workflow.md) | Spec-Driven Development flow and `stead onboard` |
| [Review guide](docs/review.md) | What to verify before merging a PR |
| [Dogfood](docs/dogfood.md) | Stead manages Stead: the contract and the ledger |
| [Deploy](docs/deploy.md) | Hardened shared Docker server, RBAC, ACLs, and TLS |
| [Several writers](docs/multi-actor.md) | Actors, git, and why SQLite stays |
| [Vision](docs/vision.md) | The autonomy slider and long-range design |
| [Roadmap](PLAN.md) | Design history and the §7 roadmap |
| [CONVENTIONS.md](CONVENTIONS.md) | Frontmatter schema. Read before writing objects. |
| [AGENTS.md](AGENTS.md) | Entry point for coding agents |

## Repository layout

| Path | What belongs there |
|---|---|
| [`stead/`](stead/) and [`ctx/`](ctx/) | Command entry point and standard-library implementation |
| [`tests/`](tests/) | Regression tests |
| [`factories/`](factories/) | Workflow definitions, prompts, and eval cases |
| [`context/`](context/), [`inbox/`](inbox/), and [`examples/`](examples/) | Store structure, capture entry point, and sample data. Keep your working data in a separate context repo. |
| [`docs/`](docs/) | User and contributor guides |
| [`deploy/`](deploy/) | Container startup script; `Dockerfile` and `docker-compose.yml` stay at the root |

Local worktrees, caches, generated runs, and credentials are not part of the
source tree. See [local artifact rules](docs/README.md#keep-local-artifacts-out-of-commits).

## Develop

```bash
python -m unittest discover -s tests -b
node --test tests/test_cockpit_js.mjs
```

CI runs the full suite on Python 3.11, 3.12, 3.13, and 3.14 (Linux and Windows),
plus `ruff` (config in `ruff.toml`), Node JS cockpit syntax/unit/offline checks,
structural & pipeline replay eval gates (`stead eval run` / `stead eval replay`),
an isolated wheel/sdist install smoke test, Docker non-root upgrade verification,
and CodeQL. Merging to `main` publishes `ghcr.io/theshinysylveon/stead`; pushing
a `v*` tag verifies version sync, builds and publishes a GitHub Release (wheel,
sdist, `SHA256SUMS.txt`), publishes to PyPI via OIDC Trusted Publishing, and
pushes multi-arch (`linux/amd64`, `linux/arm64`) semver-tagged GHCR images. The
[review guide](docs/review.md) applies whether feedback comes from a person or a
review bot.

## License

Apache License, Version 2.0. Copyright 2026 Tyler Rathbone. See [LICENSE](LICENSE).
