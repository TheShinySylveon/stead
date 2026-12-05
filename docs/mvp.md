# MVP: a repo, end to end

**Status: met — the full loop (draft → approve → build → PR → merge) has now run
end to end on a fresh, model-drafted issue and scored correct. The draft is
model-drafted (`qwen3.8-flash`) with a fast human review; the build is autonomous.**
See [Dogfood](dogfood.md) for the scores.

## The MVP in one sentence

For one repo, end to end: Stead keeps the context updated, monitors for issues,
and — for issues enabled for it — creates the spec, docs, and code plan, builds
the code, opens a PR, and **comments on the issue linking the PR** so a human
can review, merge, and close in one place. Autonomy is per repo; a human gates
the consequential steps.

## The loop

1. **Monitor** — `sync github` (read-only) caches issues/PRs; `trigger: watch`
   plus the scheduler picks up enabled issues.
2. **Spec / docs / plan** — the `ghost` rung drafts the spec, doc changes, and a
   code plan for approval. No code applied yet.
3. **Approve** — a person approves the spec by content hash (`spec approve`).
4. **Build** — `stead build` implements the approved spec: plan once → read →
   write → check → finish, with `require_tests` and protected paths.
5. **PR** — at the `pr` ceiling, publish opens a pull request from an isolated
   branch.
6. **Comment** — Stead comments on the source issue linking the PR (and CI
   status), so the human can merge and close together.
7. **Review + merge** — a human reviews; CI must be green; merge is the human's
   (or, later, gated `merge`). Stead never auto-merges at MVP.
8. **Context updated** — a `build-record` is written, contribution/task status
   updates, and the next bundle reads the prior record. `stead metrics` reports
   it.

## Definition of done

The MVP is met when, on a local model, **three real issues** each go through the
loop and:

- [x] the issue is picked up by monitor/watch (or authored locally) and enabled;
- [x] spec/docs/code plan are produced (`observe`/ghost) and the spec is approved by hash;
- [x] the build implements the spec **correctly** — criteria actually satisfied,
      not just "checks passed";
- [x] a test was added that fails without the change and passes with it;
- [x] checks run scrubbed/containerized and pass;
- [x] a PR opens at the `build` (`pr`) ceiling from an isolated branch; CI is green;
- [x] **Stead comments on the issue linking the PR**;
- [x] a human reviews, merges, and closes;
- [x] context is updated (build-record, status) and `stead metrics` reports it;
- [x] a build that cannot meet the spec **fails honestly** with a transcript —
      no silent empty work.

Results live in [Dogfood](dogfood.md); safety gates in [Trust](trust.md).

## Milestone progress

Two states: **code landed** (the change is merged) and **acceptance met** (the
milestone's own measurement passed). Only the second is "done".

| Milestone | Code | Acceptance |
|---|---|---|
| M0 foundations | landed | run |
| M1 harness | landed | Set A (tuning) + Set B scored (2/3 hand-finished, 1/3 autonomous) + baseline |
| M5 spec draft | landed | **measured end to end** (#111 → #179): `qwen3.8-flash` drafts, a fast human review catches residual fabrication, the build is autonomous; gates + cite-and-verify landed |
| M3 intake | landed | exercised on real issues |
| M2 comment | landed | exercised (#30 on #25, #34 on #27, #166/#167/#169); clean skip for local-only specs (#178, exercised on #179) |
| M4, M6, M7 | procedure written | **Set C 3/3 + hold-out 1/1, all correct** (built autonomously on the 27B, merged with no human edits) |

The frozen scoring is complete and the full loop is measured end to end:
[Dogfood](dogfood.md) records every verdict. The draft step was the one human
gate; it is now model-drafted by `qwen3.8-flash` with a fast review (a spot-check,
not a rewrite), and the build after it is autonomous.

The code milestones above carry the review fixes for PRs #4–#8. Acceptance needs
real model runs and a green PR at the `pr` ceiling, per [Dogfood](dogfood.md).

**2026-11-22:** the first real-model runs on Arete 27B found four harness gaps,
fixed in #15, #17, #18, and #21 (stale-branch records, per-call timeout, long
files unreadable and unwritable, update merges counted as human edits). After
them, Set A spec 2 (`metrics --since`) built correctly, was published at `pr`
as #20, passed CI, and was merged by a human; `sync github` recorded it as
merged with no human edits. Details: [Dogfood](dogfood.md#arete-27b-2026-11-22).

Later the same day, Set A spec 1 went through every step on a real GitHub
issue: #25 was synced, drafted by the model into a spec, approved, built on
Arete 27B in 27 minutes with no repair rounds, published as #30 with
`Closes #25`, commented on the issue by Stead, merged by a human, and
reconciled by `sync github` (no human edits). Each fix that run surfaced landed
first: the drafter sees the repo tree (#26), drafting uses the model's call
timeout (#29), and builds report progress as they run (#24). Set A spec 3
(`inbox list`, #27) then ran the same loop on its first attempt, published as
#34 with `Closes #27` and merged with no human edits. "Exercised" above means
a step has run for real on a tuning issue; acceptance still means the
milestone's own measurement on the frozen sets.

## In scope (state)

| Stage | State |
|---|---|
| Model config + `model test`/`list` (local LM Studio/Ollama) | working |
| Monitor: `sync github` + `trigger: watch` + scheduler | working (read-only) |
| Spec/docs/plan: `spec draft` + `spec approve` | working; **draft→approve→build→PR→merge validated end to end on a model draft** (#111 → #179); a fast human review still catches residual fabrication |
| Spec approval by content hash | working |
| Build correctness on a local model | harness built (structured output, fail-before/pass-after, line-range reads, exact edits); Set A (#20, #30, #34), Set B, Set C (3/3), hold-out (1/1), and #111 → #179 scored (see [Dogfood](dogfood.md)) |
| `require_tests`, protected paths, scrubbed/container checks | working |
| PR from isolated branch (`pr`) | working: #20 published by `factory publish`, CI green, human-merged |
| **Comment on the issue linking the PR** | built (gated: `allow_comment`, `kind: own`); skips cleanly when the spec has no real upstream issue (#178) |
| Write-back record + `stead metrics` | working: a human merge reconciles via `sync github` (scoped with `--repo`, #22); update-from-base merges are not human edits (#21) |
| Merge gates (green + required checks, no `--admin`) | working (human merges at MVP) |
| `stead doctor`, cockpit local read/build | working |

## Blockers — cleared

The three operational blockers are now done:

1. **Build correctness on a real model** — Set B scored (2/3 hand-finished,
   1/3 autonomous on the 27B), and Set C 3/3 + hold-out 1/1 all correct.
2. **Reach a green PR at `pr`** — `build --publish` opened green PRs (#166,
   #167, #169) that CI passed and a human merged with no edits.
3. **Run the sign-off (M7)** — the frozen Set C + hold-out ran end to end;
   every spec scored correct (see [Dogfood](dogfood.md)).

The last human gate was the **draft step**, and it is now measured end to end:
model-drafted by `qwen3.8-flash` (fast), with a **fast human review** that
spot-checks the plan. The build after it was autonomous (0 repair rounds,
0 human commits). So the split is **draft = fast review, build = human-rarely** —
the loop completes on a model draft, but drafting is not yet unattended. The gate
stack (path → symbol → data-model → citation → CLI-flag existence, plus the
completion-retry) catches fabrication as a backstop.

## Post-MVP roadmap (shipped through Phase 22)

The definition of done is satisfied, the full loop is measured end to end, and
all Phase 3–5 code roadmap items have now shipped on `main`:

- **Shared-server hardening** (roles `viewer`/`editor`/`admin`, live permission checks, sliding-window rate limiting with `STEAD_TRUSTED_PROXIES`, native TLS `--tls-cert`/`--tls-key`) — **shipped** (#64, PR #224).
- **Eval redesign & no-regression promotion gate** (multi-run judge, relative comparison against production baseline, recorded promotion comparisons, code-pipeline replay evals) — **shipped** (#56/#186 PR #215, #57 PR #220).
- **Filing issues upstream** (confirmation-gated, opt-in `allow_issue_file`, `kind: own` only, sync URL deduplication) — **shipped** (#63, PR #223).
- **Per-spec acceptance check** (`acceptance:` bound to domain-separated spec approval hash, run in build and via CLI/cockpit) — **shipped** (#52, PR #216).
- **Stronger, model-agnostic independent reviewer** (pre-model static diff checks for protected/secret/renamed/quoted paths, structured criterion-by-criterion verification, `require_independent_reviewer`) — **shipped** (#51, PR #219).
- **Unified-diff edits & lifted per-file size cap** (`patch` action in build/address loops, payload-capped edits on >200KB files) — **shipped** (#55, PR #217).
- **Cumulative spend caps & provider quota enforcement** (daily/monthly USD ledger `private/spend.jsonl`, provider-reported cost capture, HTTP 429/402 `QuotaExceededError`) — **shipped** (#53, PR #221).
- **Pluggable sandboxed CLI executor** (`executor: cli` + `executor_command` behind mandatory Docker/host-trust gate and post-diff containment checks) — **shipped** (#54, PR #222).
- **`.stead/` public context publish & global chronological timeline** (manifest-pruned public export, symlink guards, cross-context timeline with filters & JSON export) — **shipped** (#65, PR #225).

- **Post-Phase 5 roadmap (Phases 0–5, PRs #254–#262)** — **shipped**:
  - Local hardening & parity (atomic `0o600` config writes, Docker worktree `.git` mounts, CSP/`X-Frame-Options`, CLI ↔ GUI parity) (#254).
  - Live SSE task streaming, structured step/token/cost metrics, SQLite `background_tasks` persistence, and `stead run tasks` (#235, PR #255).
  - Run-log garbage collection (`stead gc`) and offline scheduled job health tracking (`stead schedule status`) (#236, #237, PR #256).
  - CI failure repair (`stead repair`), check auto-detection (`--detect-checks`), post-merge branch cleanup, HTTP 5xx retry, and Anthropic `max_tokens`/prompt caching (#257).
  - Universal `observe / spec / build / deliver` autonomy ladder with enforced docs-only `spec` rung (#258).
  - Full-object SQLite FTS5 index, budgeted two-tier `stead context bundle`, and append-only `history/events.jsonl` + `stead context compact` (#259).
  - Simplified vs. Advanced cockpit mode (`stead settings ui`), GFM tables/strikethrough, and Node JS cockpit tests in CI (#260).
  - Pluggable `ForgeAdapter` (GitHub, GitLab, LocalGit) and parallel cross-repo `factory watch --workers N` (#238, PR #261).
  - Shared-server end-to-end RBAC/session-revocation tests, SSRF metadata guard, and `checks_isolation: vm` (`--runtime runsc` / `checks_runtime`) (#262).

- **v2 Roadmap (Phases 6–10, PRs #263–#270)** — **shipped**:
  - Wheel packaging for shipped `factories/` (`ctx._bundled_factories`), Python 3.11–3.13 CI matrix + eval CI gate + isolated wheel smoke test, and tag-triggered GitHub Release workflow (#263).
  - Documentation sync across `docs/` and 3-step Cockpit Welcome onboarding (#264).
  - Global role-tagged spend ledger & cap enforcement across all model callers, CLI executor `spec_only`/acceptance hardening, `stead spec approve --build` full flags, and async `/api/factory/watch` (#265).
  - Incremental FTS5 indexing & BM25 `search()`, bundle staleness & build-context enrichment, lifecycle `events.jsonl` in `timeline()`, and manifest-pruned `repo.md`/`glossary.md`/`history/events.jsonl` in `.stead/` (#266).
  - Persisted progress lines & shared CLI/Cockpit per-task cancellation, `Last-Event-ID` SSE reconnect with backoff, Background Jobs panel, Simplified Mode palette filtering, and `#wiki/<repo>/<page>` hash routing (#267).
  - Modular `ctx/cockpit/palette.js` (ranked/fuzzy + ARIA combobox/listbox + debounced `/api/search` body hits) and expanded Node JS cockpit test suite (#268).
  - Full `ForgeAdapter` parity (GitLab pipeline rollup, CI logs, required-pipeline branch protection, idempotent MR-validated issue notes), per-worktree branch locking for same-repo parallel watch builds, and Docker/VM isolation preflight in `stead doctor` (#269).
  - Persisted `stead model bench` ledger & profile comparison (`--history`/`--compare`), live-model `stead eval replay --live` with test-overwrite guard, auto-indexed active `improve` loop, and visibility-safe `context_search`/`context_timeline` JIT tools in `agent.build` (#241, PR #270).

- **v3 Roadmap (Phases 11–16)** — **shipped**:
  - **Phase 11 (P0 Bug Bash & Alpha Unblock):** live build cancellation propagation, `--resume` & `stead repair` recovery + duplicate-PR guard, language-agnostic non-Python specs, enforced `spec` rung, worktree branch locks & git mutex, `executor: cli` parity, Cockpit/API route cross-check, and docs truth sync.
  - **Phase 12 (Live FTS5, SQLite Scale & Backup):** unified `objects.write_object`/`remove_object` live FTS5 hook, `PRAGMA user_version` migrations, `stead backup`/`restore`, `relations` graph table, indexed snapshot/doctor, locked JSONL appends, and expanded `stead gc`.
  - **Phase 13 (Multi-Forge, Signed Webhooks & Containment v2):** full `ForgeAdapter` parity across GitHub, GitLab (`stead sync gitlab`), LocalGit, and Gitea/Forgejo; GitHub HMAC & GitLab signed webhooks with replay cache & `stead hook revoke`; pluggable `IsolationAdapter`, Windows Docker worktree fix, local secret-injecting egress proxy, DLP secret scan, and DNS-resolving SSRF guard.
  - **Phase 14 (Real Evals, Context Intelligence, Parity & Modularity):** unified `feature-builder` prompt, real `eval replay --live`, Bench v2 role suites & async streaming, `context_read` JIT tool, complete `.stead/` export/hydration, Anthropic `system`/prompt-caching split & HTTP 429 retry, full CLI ↔ GUI parity (`project`/`document`/`meeting`/`show`/`rename`/`run show`/`wiki`), monolith decomposition, 60+ Cockpit JS tests, and wider `ruff`.
  - **Phase 15 (Team Shared-Server v2):** SQLite persistent sessions with per-session CSRF & sliding expiry, `stead account delete|disable|password|sessions|repos`, proxy-aware `Secure`/`SameSite=Strict` cookies & HSTS, `Origin`/`Referer` + `STEAD_ALLOWED_HOSTS` + optional `STEAD_SSO_HEADER`, CSP nonces (`'nonce-...'`), HTTP/1.1 keep-alive & `/healthz`, complete RBAC, per-repo `allowed_repos` ACLs, append-only `private/audit.jsonl` (`stead audit list`), GET/per-account rate limits, and optimistic concurrency (`409 Conflict`) + file-locked JSON RMW.
  - **Phase 16 (Distribution, MCP Server & Cross-Repo Graph):** Python 3.11–3.14 CI matrix, version-sync & tag-match release gates, PyPI OIDC Trusted Publishing, multi-arch (`amd64`/`arm64`) pinned-digest GHCR images, `stead upgrade` / `stead init --update-factories`, built-in stdlib read-only `stead mcp` stdio server ([MCP guide](mcp.md)), cross-repo relation traversal (`stead context graph`) & repo-federated search/timeline, and optional light theme (`stead settings theme` + `prefers-color-scheme: light`).

- **v3 Roadmap (Phases 17–22) — shipped:**
  - **Phase 17 (Worktree Bootstrap, Resilient Edits & Flaky Quarantine):** `worktree_setup` dependency bootstrap, container `checks_cache_volumes`, parallel worker port offsets, whitespace-resilient fuzzy patch fallback, check log compression, and flaky CI quarantine retries.
  - **Phase 18 (MCP Resources/Writes, Context Drift & Rejection Memory):** MCP `resources/list` & `resources/read`, opt-in inbox/task MCP write tools, IDE config generator (`stead mcp config`) & self-test (`stead mcp check`), deterministic context-drift linter (`stead doctor --drift`), and first-class dead-end rejection memory (`stead spec reject`).
  - **Phase 19 (Local Pre-PR Review & Proof-of-Work):** interactive Cockpit diff explorer, local pre-PR `review-note` & `address --local`, intent-grouped review walkthroughs, and DLP-scrubbed acceptance proof-of-work.
  - **Phase 20 (Diff-Hunk Anti-Slop & Test Quality Gates):** diff-hunk anti-slop gate, data-driven `context/slop-rules.json` (`stead slop`), and AST + heuristic hollow-test assertion gate.
  - **Phase 21 (Micro Specs, Live Steering & Spec Split DAG):** two-speed `--profile micro` specs, live mid-build operator steering (`stead steer`), `spec split` vertical decomposition, `depends_on` readiness DAG, and plan overlap scheduler.
  - **Phase 22 (Starter Scaffolds, PR Triage, External Trackers & Peer `.stead/` Mounts):** project starter scaffolds & PR triage (`pr-triage`), read-only Linear/Jira `TrackerAdapter` (`stead sync tracker`), external peer `.stead/` directory mounts (`stead context mount|unmount|mounts` & `--global` federated search/timeline), and v3 documentation sync.
  - **Phase 23 (GUI-First Onboarding, Root Discovery & Outbound Notifications):** interactive 3-step Cockpit Welcome wizard with 1-click **Explore demo workspace** (`ctx/demo.py`, `stead demo`, `stead ui --demo`), local tool & loopback Ollama/LM Studio probe (`stead probe`), dismissible **Getting Started** checklist, `STEAD_ROOT` / default workspace auto-discovery (`stead workspace show|use|clear`), SSRF-guarded OS desktop + Slack/Discord/webhook notifications (`ctx/notify.py`, `stead notify`) wired to live background task & spend-cap events, and shell completions (`stead completion`).
  - **Phase 24 (Agent Ecosystem Bridge):** named `executor: cli` presets (`claude-code`, `codex`, `gemini-cli`, `opencode`, `aider`), MCP `prompts/list` & `prompts/get`, Streamable HTTP `POST /mcp`, and `AGENTS.md` / `SKILL.md` generation (`ctx/agent_exports.py`, `stead mcp export`).
  - **Phase 25 (Review-Centric Cockpit Polish):** unified vs. side-by-side diff explorer with offline zero-dep JS syntax highlighting and per-file Viewed checkboxes, `VS Code`/`Cursor` deep-links, inline SVG `depends_on` DAG, Trust & Spend telemetry strip, and Linear-style `g` keyboard navigation chords.
  - **Phase 26 (Tier 3 Power Features):** optional zero-dependency hybrid BM25 + cosine semantic search (`ctx/semantic.py`, `stead embeddings`), opt-in bi-directional Linear/Jira comments (`allow_tracker_comment`, `stead tracker comment`), Obsidian `[[wikilink]]` rendering & relation graph extraction, and a Homebrew formula (`deploy/homebrew/stead.rb`).
  - **Phase 27 (Daily UX Polish & CI Hooks):** global Quick-Capture modal (`n` hotkey, `+ Capture`, `stead capture`), Print/PDF + Download `.md` + Copy `.md` + fenced code-block Copy buttons, 1-click GitHub Actions & local `pre-push` git hook generator (`ctx/ci_hooks.py`, `stead hooks`), clickable `#tag` filters in Library, recent workspaces list (`stead workspace list`), and Split-pane Markdown editor preview.

- **v4 SOTA Roadmap (Phases 28–32) — shipped:**
  - **Phase 28 (Multi-Turn Caching, Streaming CLI Parity, Hybrid GraphRAG & Cross-OS Polish):** native multi-turn `messages` + Anthropic prompt-caching breakpoints (`ctx/models.py`, `ctx/agent.py`), built-in `gemini` and `lmstudio` provider presets, live NDJSON streaming + token/cost telemetry extraction & mid-build steering for pluggable CLI executors (`ctx/executor.py`), RRF hybrid BM25 + semantic + 1-hop graph-boosted retrieval with optional `stead[rag]` ONNX embeddings (`ctx/semantic.py`, `ctx/bundle.py`), intra-line diff word highlights + unified syntax highlighting, `zed://` IDE deep-links, `stead slop --diff` / `--staged` / `--github-annotations`, and native macOS `launchd` + Linux `systemd`/cron scheduling (`stead schedule install` / `--uninstall`).
  - **Phase 29 (Multi-Language Code Intel, Stacked PRs & Devcontainers):** multi-language repo map & symbol drift (`ctx/repo_map.py`, `ctx/drift.py`, optional `stead[code]` `tree-sitter`), optional zero-dep stdio LSP diagnostics (`ctx/lsp.py`), fan-out/fan-in `spec split --dag --stack` (`ctx/spec_split.py`), stacked branch management (`ctx/stack.py`, `stead stack status|restack`), and hardened `.devcontainer/devcontainer.json` JSONC isolation (`ctx/devcontainer.py`, `checks_isolation: devcontainer`).
  - **Phase 30 (MCP 2.0, ACP & Universal Harness Sync):** MCP `2026-07-28` stateless HTTP (`Mcp-Method`/`Mcp-Name`), deterministic verification gate tools (`slop_check`, `test_quality_check`, `spec_validate`, `metrics_summary`), URI resource templates, argument completions, spec elicitation, MCP Apps HTML cards (`ctx/mcp_server.py`), zero-dep ACP stdio agent server (`ctx/acp_server.py`, `stead acp serve|check`), and universal multi-harness instruction exports (`stead mcp export --target agents|skill|claude|gemini|cursor|copilot|windsurf|all` + drift checks).
  - **Phase 31 (SARIF 2.1, OpenTelemetry, Encrypted Backups & Live Trackers/ChatOps):** OASIS SARIF 2.1.0 export (`ctx/sarif.py`, `--format sarif` on `slop`/`test-quality`/`doctor`), SSRF-guarded zero-dep OpenTelemetry `gen_ai.*` OTLP/HTTP span export (`ctx/otel.py`), golden-task retrieval benchmarking (`ctx/context_bench.py`, `stead context bench`), review-bot suggestion parsing, optional Scrypt + AES-256-GCM encrypted backups (`stead[security]`, `stead backup --encrypt`), real-time Linear/Jira webhook ingestion (`Linear-Signature` HMAC + `POST /hook`), and strictly HTTPS + cryptographically verified ChatOps (`ctx/chatops.py`, `POST /api/chatops`).
  - **Phase 32 (Cockpit Graph, PWA, Transcripts & Desktop Integrations):** topological Bézier SVG Pipeline DAG with clickable nodes, interactive inline SVG Knowledge Graph in Reader **Related graph**, installable offline PWA manifest (`GET /manifest.webmanifest`), WebVTT/SRT meeting transcript ingestion (`.vtt`/`.srt`), desktop Raycast scripts & Web Clipper bookmarklet (`ctx/integrations.py`, `stead integrations`), and live workspace watcher (optional `stead[live]` `watchfiles` with stdlib polling fallback).

- **v0.5–v0.6 Onboarding, Auto-Updating Wiki & Cockpit UX Waves (Phases 33–34 & `v0.6.0`–`v0.6.5`) — shipped:**
  - **Phase 33–34 (Full CLI ↔ GUI Parity & Day-0 Onboarding Overhaul):** `stead otel` / `stead chatops` / encrypted restore / repo instruction exports / SARIF 2.1.0 & stacked PR cockpit parity, Day-0 auto-bootstrap (`state.db` + bundled `factories/`), absolute Windows MCP/ACP config resolution, saved default workspaces (`stead workspace use --create`), git remote/branch auto-detection on `onboard` / `repo set`, and 1-click CLI harness binding.
  - **Auto-Updating Materialized Markdown Wiki & Obsidian Integration (`v0.6.0`, #307):** automatic per-project Obsidian-native Markdown wikis under `context/wiki/<slug>/` + `context/wiki/Home.md`, auto-maintained section pages preserving human notes outside `<!-- stead:wiki:start/end -->` markers, automatic `wiki/`/`docs/` import with conflict protection on repo link, `stead wiki sync|auto|import|create|enrich`, external Obsidian vault mirroring (`Stead Wiki/`), and `obsidian://open` deep-links.
  - **Cockpit UI/UX Deep-Dive Waves 1–3 (`v0.6.1`–`v0.6.5`, #308–#310):** line-by-line CommonMark/CRLF `renderMarkdown()`, Reader Knowledge Graph fix, single-row header/demo chrome + collapsible Getting Started bar, deduplicated collapsible Repo Settings & Settings folds with native switch toggles, compact Wiki toolbar with anchored `More ▾` popover + mobile collapsed tree, interactive Context Bundle Inspector drawer, CLI/Cockpit Steering read receipts (`stead steer --status`), live `<progress>` token/cost/step burn meters & clickable Trust Strip, walkthrough-linked Diff Viewer + `Collapse viewed`/`Expand all`, unified Capture `kind` parity (`stead capture --kind`, `stead inbox capture --kind`, `Ctrl+Enter`), richer Command Palette quick actions, and Windows streaming test cleanup hardening.

## Future Additions Backlog (Deferred Optional Packs)

Deliberately deferred outside the zero-dependency base package to keep Stead fast, auditable, and dependency-free by default:

- **`stead[ingest]` (`pymupdf` / `markitdown`, `faster-whisper`):** local PDF, Office (`.docx`/`.pptx`/`.xlsx`), and meeting audio transcription ingestion into `inbox/`.
- **`stead[visual]` (`playwright`):** automated headless browser screenshot and axe accessibility proof-of-work during `feature-builder` verification.
- **Hardware Passkeys (`webauthn`):** FIDO2 biometric step-up approvals for sensitive shared-server actions and spec approvals.
- **Cloud MicroVM Sandboxes (`e2b` / `modal` / `daytona`):** remote multi-tenant microVM check and executor isolation for hosted Shared Server builds.

Remaining open tracking issues:
- **External developer Alpha pilot** — issue #197 (human pilot).
- **Ongoing dogfooding ledger** — issue #58 ([Dogfood](dogfood.md)).

## Rule

If it is not part of the loop and not a blocker for the definition of done, it
goes on the deferred list and waits. Record it, link it, move on.