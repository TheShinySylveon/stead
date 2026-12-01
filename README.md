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

Requires Python 3.11+. Zero third-party runtime dependencies (Python standard library only).

Install from a GitHub Release wheel (`pipx` / `uv tool` / `pip` — shipped factories are bundled in the wheel) or clone the repo directly. Follow [Getting started](docs/getting-started.md#install) for Windows or Linux. Keep the app and your workspace in separate folders so replacing the app never touches your notes. Open **http://127.0.0.1:8765/** and walk through the 3-step Welcome setup (no model or login required). The guide also covers setup without a browser.

![Stead cockpit in Advanced mode, showing a fictional project's task board with four status columns](docs/images/cockpit.png)

![Welcome to Stead: create a local workspace with a project title and optional GitHub URL](docs/images/welcome.png)

## What you get

- **One connected graph.** Projects, tasks, documents, meetings, and repos linked
  by relations in flat-YAML-frontmatter markdown, plus external peer `.stead/`
  mounts (`stead context mount` + `--global` search/timeline). Git is the audit trail.
- **Two readers & FTS5 retrieval.** Agents get character-budgeted, provenance-tagged
  bundles (`stead context bundle`), BM25-ranked FTS5 search (`stead context search`),
  and a built-in stdlib MCP server (`stead mcp config` / `check`);
  people get a Confluence-style wiki with `#wiki/<repo>/<page>` URLs. No second store to drift.
- **One autonomy dial per repo, any forge or tracker.** Choose `observe / spec / build / deliver`
  per repo. Legacy values still work; `ghost` and `draft-pr` retain their distinct
  limits. Deliver requires an explicit per-repo setting and never bypasses branch
  protection. Forge adapters support GitHub (`gh`), GitLab (`glab`), Forgejo (`tea`), and air-gapped
  `local` Git checkouts; read-only tracker adapters sync Linear and Jira (`stead sync tracker`).
- **Factories that execute.** Four pipelines — contribution digest, project
  status, feature-builder, context maintenance — plan, assemble, and (with a
  model) edit code (with `worktree_setup`, `--profile micro`, live `stead steer`, and `spec split` DAGs), run checks (host, Docker, or gVisor `vm`), repair failing CI
  (`stead repair`), and deliver under the repo's ceiling, with parallel worktree
  builds (`factory watch --workers N`).
- **Write-back & event history.** Builds that reach the model write a versioned
  `build-record`. Lifecycle events go to `history/events.jsonl` (compacted quarterly
  via `stead context compact`);
  decisions and glossary terms are only *proposed* to the inbox, never quietly written.
- **A browser cockpit or the CLI.** Strict CLI ↔ GUI parity — a dark-mode local
  cockpit with **Simplified** (5 core views) and **Advanced** (all 10 views) modes,
  a `Ctrl+K` command palette with ranked/fuzzy and FTS5 body search, resilient SSE
  live progress with persisted Background Jobs and per-task cancel, drag-and-drop
  task board with undo, Wiki focus mode, slide-over drawers, and JSON task export,
  plus an optional shared Docker server ([deploy](docs/deploy.md)).
- **Per-role model profiles, readiness bench & global spend caps.** Bind separate
  connections for `build`, `draft`, `review`, `address`, and `judge`, verify any
  model with `stead model bench` (with persisted comparison history), enforce
  daily/monthly USD spend caps across *all* model roles, gate prompt promotion
  with recorded judge evals, and separately run live pipeline replay (`stead eval replay --live`).

## Build checks

Stead checks the spec before building and runs the repo's tests before delivery.
These checks complement human review:

- **Planning before code, always.** A build refuses to start without a spec and
  an approved plan; autonomy changes what the agent may produce, never whether
  it plans.
- **Spec validation.** A spec is refused if it's too vague,
  too large, has no acceptance criteria, or asks for a value a hardcoded number
  could satisfy — a "score" or "non-zero float" gets flagged `fabricated-value`
  before any code is written.
- **Fail-before, pass-after tests.** The build maps acceptance criteria to
  tests. When the regression-test gate is enabled, Stead checks that new tests
  fail without the change and pass with it.
- **Anti-slop gate on new code.** Deterministic, language-agnostic rules refuse
  a new file that carries a hard finding (bare `except:`, `gets(`, `%`-format,
  commented-out code, dead branches) and nudge on advisory ones (debug `print`,
  `console.log`, `any` types). The repo's own linter via `checks:` stays the
  authoritative gate — Stead layers on top, it doesn't replace it.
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
known limits (shared-server roles, check sandboxing, reviewer strength) live
there too.

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Requirements, clone, first command |
| [MVP](docs/mvp.md) | What shipped, what remains for the external pilot, and what’s deferred |
| [First run](docs/first-run.md) | Welcome, and what it refuses to do |
| [Concepts](docs/concepts.md) | Files, the index, public and private, the glossary |
| [Trust](docs/trust.md) | Threat model, merge gates, and what leaves the machine |
| [Cockpit](docs/cockpit.md) | The browser UI |
| [CLI](docs/cli.md) | Every command |
| [Factories](docs/factories.md) | The four workflows |
| [Models](docs/models.md) | The optional endpoint a factory drafts with |
| [Dogfood](docs/dogfood.md) | Stead manages Stead: the contract and the ledger |
| [Deploy](docs/deploy.md) | Docker, the image, and sign-in |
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

CI runs the full suite on Python 3.11, 3.12, and 3.13 (Linux and Windows), plus
`ruff` (config in `ruff.toml`), Node JS cockpit unit tests, structural & pipeline
eval gates (`stead eval run` / `stead eval replay`), an isolated wheel/sdist
install smoke test, Docker non-root upgrade verification, and CodeQL. Merging to
`main` publishes `ghcr.io/theshinysylveon/stead`; pushing a `v*` tag builds and
publishes a GitHub Release with wheel, sdist, and `SHA256SUMS.txt`. The
[review guide](docs/review.md) applies whether feedback comes from a person or a
review bot.

## License

Apache License, Version 2.0. Copyright 2026 Tyler Rathbone. See [LICENSE](LICENSE).
