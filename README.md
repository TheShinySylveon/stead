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

Requires Python 3.11+ (tested on 3.11–3.14). Base `stead` has **zero third-party runtime dependencies** (Python standard library only). Optional modular capability extras unlock accelerated local features while degrading gracefully to stdlib fallbacks when absent:

- `stead[rag]` — local ONNX embeddings and vector search (`sqlite-vec` + `fastembed`)
- `stead[code]` — multi-language Repo Map and symbol drift (`tree-sitter` + `tree-sitter-language-pack`)
- `stead[security]` — AES-256-GCM encrypted backups and Discord Ed25519 verification (`cryptography`)
- `stead[live]` — instant filesystem watching and Socket Mode (`watchfiles` + `websockets`)
- `stead[all]` — all optional packs above

Install from a GitHub Release wheel or PyPI (`pipx` / `uv tool` / `pip` — shipped factories are bundled in the wheel), via the macOS/Linux Homebrew formula (`deploy/homebrew/stead.rb`), or by cloning the repo directly. Follow [Getting started](docs/getting-started.md#install) for macOS, Linux, or Windows. Keep the app and your workspace in separate folders so replacing the app never touches your notes, set a saved default workspace with `stead workspace use` (or `STEAD_ROOT`) to avoid repeating `--root`, and use `stead upgrade` to pull newly shipped factory prompts and evals into an existing workspace. Open **http://127.0.0.1:8765/** and walk through the 3-step Welcome setup — or launch an offline sandbox immediately with `stead ui --demo` (`stead demo`) — with no model or login required.

![Stead cockpit in Advanced mode, showing a fictional project's task board with four status columns](docs/images/cockpit.png)

![Welcome to Stead: create a local workspace with a project title and optional GitHub URL](docs/images/welcome.png)

## What you get

- **Auto-updating Markdown wiki, Obsidian sync & Hybrid GraphRAG.** Projects, tasks, documents, meetings, and repos linked by flat-YAML frontmatter relations and inline Obsidian `[[wikilinks]]`. Adding a project automatically materializes an Obsidian-native Markdown wiki under `context/wiki/<slug>/` (`Home.md`, `Overview.md`, plus auto-maintained `Architecture.md`, `Specs.md`, `Decisions.md`, `Glossary.md`, `Tasks.md`, `Documents.md`, and `History.md` that preserve human notes outside `<!-- stead:wiki:start/end -->` markers); onboarding or linking a repo imports existing `wiki/` and `docs/` with conflict protection, and optional external vault mirroring + `obsidian://open` deep-links bridge straight into Obsidian (`stead wiki sync|auto|import|create|enrich`). Traverse links across repos (`stead context graph` + Cockpit reader interactive inline SVG **Knowledge Graph**), mount external peer `.stead/` directories (`stead context mount` + `--global` search/timeline), publish/hydrate `.stead/` packs, and query via RRF hybrid BM25 + heading-chunked `float32` semantic + 1-hop graph-boosted retrieval (`stead embeddings`, `stead context bundle`, `stead context bench`). Git is the audit trail.
- **Equal-priority external agents, MCP 2.0 & ACP.** External CLI harnesses (`claude-code`, `codex`, `gemini-cli`, `opencode`, `aider`) get live NDJSON streaming, exact token/cost telemetry, auto-injected `.stead-executor-mcp.json`, and mid-run `stead steer` parity alongside `builtin`. Built-in stdlib **MCP 2.0 (`2026-07-28`)** serves stdio and stateless Streamable HTTP (`POST /mcp` with `Mcp-Method`/`Mcp-Name`, deterministic verification gate tools `slop_check`/`test_quality_check`/`spec_validate`/`metrics_summary`, URI templates, argument completions, spec elicitation, workflow prompts, and interactive MCP Apps `stead://ui/spec/<id>`). A zero-dep **ACP** stdio server (`stead acp serve` / `stead acp check`) connects Zed, JetBrains, and Neovim, and `stead mcp export --target agents|skill|claude|gemini|cursor|copilot|windsurf|all` keeps multi-harness instruction files in sync with SHA-256 drift checks.
- **Per-repo autonomy, multi-forge, live trackers & HTTPS ChatOps.** Set `observe / spec / build / deliver` per repo (legacy `ghost` and `draft-pr` retain their distinct limits; Deliver requires an explicit per-repo setting and never bypasses branch protection). Forge adapters support GitHub (`gh`), GitLab (`glab`, including `stead sync gitlab`), Forgejo (`tea`), and air-gapped `local` Git checkouts, plus deterministic offline `stead pr-triage`. Linear and Jira sync (`stead sync tracker`, Jira `/rest/api/3/search/jql`) is read-only by default, with signed `Linear-Signature` / Jira webhook ingestion on `POST /hook` and explicit per-repo opt-ins for comments and status transitions (`allow_tracker_comment`, `allow_tracker_transition`, `stead tracker comment`). Strictly HTTPS and cryptographically verified Slack/Discord/Telegram **ChatOps** (`POST /api/chatops` + outbound `wss://` Socket Mode) unconditionally refuses plaintext HTTP.
- **Factories, stacked PRs, multi-language code intel & hardened isolation.** Four shipped pipelines plus starter scaffolds (`stead factory new --template`), AST/Tree-Sitter multi-language Repo Map, non-Python `dead-symbol` drift (`stead doctor --drift`), multi-language AST `test-quality`, stdio LSP diagnostics, `worktree_setup`, `--profile micro`, fan-out `spec split --dag --stack`, stacked branch management (`stead stack status` / `restack`), AI review-bot suggestion/severity parsing (`CodeRabbit`/`Copilot`/`Greptile` in `stead address`), flaky-aware `stead repair`, parallel worktree builds (`factory watch --workers N`), and host / Docker / rootless Podman / gVisor `vm` / hardened `.devcontainer` check isolation with a loopback egress allowlist proxy.
- **Write-back, SARIF/OTel, backups & cross-OS scheduling.** Builds that reach a model write a versioned `build-record`. Lifecycle events append to `history/events.jsonl` (compacted quarterly via `stead context compact`); decisions and glossary terms are only *proposed* to `inbox/` (alongside `.vtt`/`.srt` meeting transcripts and desktop Raycast / Web Clipper `stead integrations`), never quietly written. Deterministic gates (`slop`, `test-quality`, `doctor`) emit OASIS **SARIF 2.1.0** (`--format sarif`), optional stdlib **OpenTelemetry** (`gen_ai.*`) OTLP/HTTP spans trace model calls, checksum-verified backups support optional Scrypt + AES-256-GCM encryption (`stead backup --encrypt`), `stead schedule install` / `uninstall` works natively on Windows, macOS (`launchd`), and Linux (`systemd`/cron), and `stead gc` prunes old runs and orphaned sidecars.
- **Cockpit UX, agent supervision, offline PWA & daily workflows.** Strict CLI ↔ GUI parity in an offline local cockpit and installable offline PWA (`/manifest.webmanifest` dynamically linked on boot): 3-step Welcome wizard (1-click **Explore demo workspace**, `stead probe` tool/Ollama/LM Studio detection, collapsible Getting Started bar), **System / Dark / Light** themes, **Simplified** / **Advanced** modes, interactive **Context Bundle Inspector** drawer (budget presets, `<progress>` utilization meter, Tier chips, rendered + raw Markdown), live **Steering read receipts** (`Steer queued` → `Steer applied`, matching `stead steer --status`), live token/cost/step burn-rate progress bars & clickable Trust Strip, `Ctrl+K` command palette with quick actions, `g` keyboard chords (`?` cheat sheet), unified Quick Capture (`n` hotkey, `+ Capture`, `stead capture --kind` with `Ctrl+Enter` submit), unified & side-by-side diff explorer with full parity (offline syntax highlighting, intra-line `<mark>` word diffs, inline `+` pre-PR review notes, walkthrough-linked file jumps, **Collapse viewed** / **Expand all**, and `VS Code` / `Cursor` / `Zed` `zed://` deep-links), collapsible Repo Settings & Settings sections with native switch toggles, topological cubic-Bézier SVG Pipeline DAGs, Split-pane Markdown editor, Reader Copy/Download/Print-PDF, clickable `#tag` filters, CI/pre-push hook generator (`stead hooks`), resilient SSE live progress with persisted Background Jobs and desktop/Slack/Discord/webhook alerts (`stead notify`), plus an optional hardened shared Docker server ([deploy](docs/deploy.md)) with persistent SQLite sessions, RBAC, per-repo ACLs, CSP nonces, audit log, `/healthz`, and native TLS.
- **Per-role model profiles, multi-turn prompt caching, readiness bench & global spend caps.** Bind separate connections for `build`, `draft`, `review`, `address`, and `judge` across `openai`, `anthropic`, `gemini`, `grok`, `openrouter`, `ollama`, `lmstudio`, and `custom` presets (with multi-turn `messages`, Anthropic ephemeral prompt-caching breakpoints, and automatic HTTP 429/5xx retry), verify any model with `stead model bench` (`--suite core|role|all` + persisted comparison history), enforce daily/monthly USD spend caps across *all* model roles, gate prompt promotion with recorded judge evals, and run live pipeline replay (`stead eval replay --live`).

## Build checks

Stead checks the spec before building and runs the repo's tests before delivery.
These checks complement human review:

- **Planning before code, always.** A build refuses to start without a spec and
  an approved plan; autonomy changes what the agent may produce, never whether
  it plans. Rejected approaches are recorded as private dead-end memory
  (`stead spec reject`) so later drafts do not repeat them.
- **Spec validation, multi-language symbol & citation checks.** A spec is refused if it's too vague,
  too large, has no acceptance criteria, or asks for a value a hardcoded number
  could satisfy — a "score" or "non-zero float" gets flagged `fabricated-value`
  before any code is written. Multi-language AST/Tree-Sitter symbol maps verify
  referenced symbols and `(file:line)` citations against the checkout, and optional
  per-spec `acceptance:` commands bind to the approval hash and run during build or
  via `stead spec acceptance`.
- **Fail-before, pass-after & multi-language hollow-test gates.** The build maps
  acceptance criteria to tests. When enabled, Stead checks that new tests contain
  real assertions (`stead test-quality`, using AST checks across Python, JS/TS, Go,
  and Rust to reject smoke-only or tautological tests) and fail without the change
  before passing with it.
- **Anti-slop gate, SARIF & CI/pre-push hooks.** Deterministic, language-agnostic
  built-in and custom rules (`stead slop`, `context/slop-rules.json`) check build
  diffs, git ranges (`--diff` / `--staged`), or files, refusing hard findings
  (bare `except:`, `gets(`, `%`-format, commented-out code, dead branches) and
  nudging on advisory ones (debug `print`, `console.log`, `any` types). Gates emit
  OASIS **SARIF 2.1.0** (`--format sarif`) and wire directly into GitHub Actions or
  local pre-push git hooks via `stead hooks`. The repo's own linter via `checks:`
  stays the authoritative gate — Stead layers on top, it doesn't replace it.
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

Stead can run code and merge it. Hardened containment includes container check
isolation (Docker, rootless Podman, gVisor `vm`, and `.devcontainer` with no
network and loopback egress allowlist proxy), strictly HTTPS and cryptographically
verified ChatOps (`POST /api/chatops`), and optional Scrypt + AES-256-GCM
encrypted backups (`stead backup --encrypt`). The threat model, merge gates, and
exactly what leaves the machine live in **[docs/trust.md](docs/trust.md)** —
alongside current limits (no per-object shared-server permissions, opt-in check
sandboxing, reviewer strength).

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Requirements, macOS/Linux/Windows & Homebrew install, first command |
| [MVP](docs/mvp.md) | What shipped, what remains for the external pilot, and what’s deferred |
| [First run](docs/first-run.md) | Welcome, and what it refuses to do |
| [Walkthrough](docs/walkthrough.md) | A real issue-to-merge run and where a person stepped in |
| [Concepts](docs/concepts.md) | Files, the index, public and private, the glossary |
| [Trust](docs/trust.md) | Threat model, merge gates, isolation, and what leaves the machine |
| [Cockpit](docs/cockpit.md) | The browser UI and offline PWA |
| [CLI](docs/cli.md) | Every command |
| [MCP Server](docs/mcp.md) | Built-in stdlib MCP 2.0 stdio/HTTP server (`stead mcp`), ACP (`stead acp`), and multi-harness exports |
| [Factories](docs/factories.md) | The four workflows and custom factory scaffolds |
| [Models](docs/models.md) | Model profiles, role bindings, prompt caching, bench, and evals |
| [Spec Kit](docs/spec-kit-workflow.md) | Spec-Driven Development flow and `stead onboard` |
| [Review guide](docs/review.md) | What to verify before merging a PR |
| [Dogfood](docs/dogfood.md) | Stead manages Stead: the contract and the ledger |
| [Deploy](docs/deploy.md) | Hardened shared Docker server, RBAC, ACLs, HTTPS ChatOps, and TLS |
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
a `v*` tag (or dispatching the `Release` workflow with an existing tag) verifies
version sync, builds and publishes a GitHub Release (wheel, sdist,
`SHA256SUMS.txt`), publishes to PyPI via OIDC Trusted Publishing (auto-skipping
cleanly until the Trusted Publisher is registered on `pypi.org`; set repository
variable `STEAD_REQUIRE_PYPI=true` to enforce it once live), and pushes
multi-arch (`linux/amd64`, `linux/arm64`) semver-tagged GHCR images. The
[review guide](docs/review.md) applies whether feedback comes from a person or a
review bot.

## License

Apache License, Version 2.0. Copyright 2026 Tyler Rathbone. See [LICENSE](LICENSE).
