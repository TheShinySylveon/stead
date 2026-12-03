# Trust, isolation, and what leaves the machine

Stead can write code and, when a repo explicitly allows Deliver (`reach: deliver` or `reach: merge`), merge it. This page
states what is trusted, what is not, and which control stops which failure. It
is deliberately narrower than "safe": a local tool that runs a model is not a
sandbox, and this page says where the sandbox ends.

## The model is not trusted

Everything the model produces is treated as untrusted input:

- It answers with JSON actions. It cannot choose a shell command.
- It may only write inside the repo's `code_path`. `..`, absolute paths, and
  `.git` are refused.
- It must plan before it writes.
- Its writes to existing tests, CI config, and paths the repo marks protected are
  refused (see below). Adding a brand-new test file is allowed. Files that look
  like secrets (`.env`, `*.pem`, `*.key`, `id_rsa`, `credentials.json`) are hidden
  from the tree, search, and read, and cannot be written or deleted.
- Merge is a separate command that re-reads the pull request from GitHub. A
  model cannot ask `stead build` to merge past the repo ceiling.

## Who makes a spec buildable

A synced issue cannot become a build target by itself. `stead build` requires
all of these:

- the contribution is `kind: issue` and **enabled** — tagged `feature-spec`
  (locally authored) or `stead-build` (the GitHub label, synced);
- its body has a description and a `## Acceptance criteria` checklist;
- its repo has `code_path` (`observe`/`shadow` and `ghost` never write remotely; `spec` can publish only documentation; a code PR requires `build`/`pr`, `deliver`/`merge`, or legacy `draft-pr`);
- **a person approved this exact body** with `stead spec approve`.

Approval stores a SHA-256 of the body (`spec_sha`). Any later edit or sync that
changes the body invalidates the approval, so the model never builds text
nobody approved. The `author` role and the `feature-spec`/`stead-build` tags are
**labels, not permissions**: anyone with file access can set them. The hash is
the gate.

For a public repo, that is the real control against prompt injection through an
issue body: a person decides the text is a spec before any model reads it as
one. Everything that is not the approved spec — repo notes, related documents,
prior builds, sibling issues — is marked **untrusted context**, and the prompt
tells the model to treat instructions inside it as data. This holds for the
`stead build` agent too: it reads the approved spec body plus the repo
conventions, related documents, and prior build records, with the non-spec
sections marked untrusted.

Likewise, when `stead address` (`ctx/agent_address.py`) reads pull-request
review comments, it strips `<system>` / `<instructions>` tags and imperative
prompt-injection clauses (`ignore previous instructions`, `system prompt:`,
etc.) and normalizes automated review-bot comments (CodeRabbit, GitHub Copilot,
Greptile, Cursor, Bugbot — removing HTML state comments, `<details>`
walkthrough noise, and duplicate nitpicks while extracting `suggestion` blocks)
before passing all review text to the model as untrusted data.

## Checks run untrusted code

The repo's `checks:` command is chosen by the repo owner, not the model. But
the command usually runs code the model just wrote, so treat a check run as
code execution with the permissions of your user account.

| Control | Default | What it stops |
|---|---|---|
| Scrubbed environment | On | Checks cannot read `STEAD_MODEL_API_KEY`, `GH_TOKEN`, cloud keys, or the deployment token from the environment. Only `PATH`, home, temp, locale, Windows system variables, and `checks_env:` are passed. |
| Container isolation | Opt-in: `checks_isolation: docker \| podman \| vm \| devcontainer` (`+ checks_image` for `docker`/`podman`/`vm`) | Checks get `--network none`, read-only rootfs, dropped capabilities (`--cap-drop ALL`), `no-new-privileges`, a PID limit, and a memory/CPU cap. Supports Docker, rootless Podman, gVisor (`vm` with `--runtime runsc`), and hardened `.devcontainer/devcontainer.json` parsing (refusing `--privileged`, host network/PID/IPC/UTS/userns, `capAdd`, unconfined `securityOpt`, Docker/Podman socket mounts, and sensitive host paths). The checkout is mounted at the workspace path (default `/src`) while `.git` is mounted read-only. A timed-out container is named and killed, not left running. |
| Executor egress proxy | Opt-in (`LocalEgressProxy` for sandboxed `executor: cli`) | Loopback HTTP `CONNECT` allowlist proxy that permits sandboxed CLI executors to reach only explicitly allowlisted model API hostnames and rejects all other outbound targets (`403`). |
| Git hygiene | On | Every Stead git call (build, publish, merge, watch) runs with the checkout's hooks and fsmonitor disabled, so a planted hook or `core.fsmonitor` never executes on the host. Every check run is bracketed by a `.git/config` and hooks snapshot. Any hook change, and any config setting other than branch tracking (`branch.*`) or identity (`user.*`), fails the build and is restored, in host mode too; config is compared by its parsed settings, so a person's `git push -u` during a build is not mistaken for tampering. |
| Commit boundary | On | `finish` requires HEAD to still be where Stead left it, stages only the model's own writes (`git add -A -- <paths>`), and refuses a tracked change the checks made; protected or secret paths fail hardest. Untracked leftovers are removed, not staged. The ledger (`tests_touched`, `ci_touched`, the file list) comes from the committed range `base..HEAD`, and a branch whose HEAD moved is reset. |
| Wall-clock budget | 4 hours (240 minutes) per build | A repair loop cannot run forever. `--max-minutes` changes it; watched builds use `build_minutes`. |
| Step, edit, and prompt caps | 300 steps, 1 MB written, 1M prompt chars (~250k tokens) | A model cannot loop, dump unbounded output, or grow the resent transcript without bound; older read outputs are trimmed first. |
| Token and cost budget | 10M tokens per build; USD off until prices are set | Each build accumulates token usage (provider-reported, else estimated from characters) and aborts past the budget. Set prices with `stead model set --input-price/--output-price`; override per build with `--max-tokens`/`--max-cost`. |
| Stop file | `.stead-stop` | A build and a watched run stop between steps. `stead factory stop` creates it. |
| Worktree build | On | Every build runs in its own `git worktree`; the user's checkout is never touched and Stead never runs `git clean`. A failed build commits its WIP to the build branch (kept, never pushed) and drops the worktree. A "started" marker is reclaimed as an infrastructure failure record if a build was killed (Task Scheduler/Task Manager). |
| One attempt per hash | On | A build-class failure blocks a re-run of the same approved content until re-approval (a new hash) or `--retry`. Infrastructure failures and precondition failures write no record and don't consume the attempt or the daily budget; real failures carry a `reason` code. |

The container is not available for every repo (it needs Docker or Podman, plus an
image or `.devcontainer/devcontainer.json` with the toolchain). The honest
statement is: **without `checks_isolation: docker | podman | vm | devcontainer`,
checks run on your host with a scrubbed environment, not in a sandbox.** A
scrubbed environment hides secrets from the process environment, but it does not
restrict the filesystem: host checks can still read any file your user can read,
such as `~/.ssh` or `~/.config/gh`. Only the container limits them to the
checkout and the image.

**`checks:` must work from a clean clone.** Every build runs in a fresh worktree,
so untracked local state (`.venv`, `node_modules`, `.env`, build output) is
absent. A check that depends on that state fails as "the base suite is red".
**Hollow-test assertion gate (`test_quality`):** Before running the fail-before
check (and again in `stead review` static diff checks), Stead parses new test
files (Python via `ast`, plus JS/TS, Go, and Rust structural checks) to reject
files with no `test_*` functions, functions with zero meaningful assertions
(closing the `ImportError` / unasserted smoke-import loophole), and tautological
constant assertions like `assert True` or `assert 1 == 1` (unless the repo
opts out with `allow_smoke_only_tests: true` via `stead repo set` or Cockpit
Repo Settings, or runs `stead test-quality`). A test can still assert a
weak or wrong post-condition, so the independent reviewer and per-spec
acceptance verification (`stead spec acceptance` / hand check in the rubric)
still cover semantic correctness.

## Protected paths

A model that can edit its own gate can pass it. By default these are refused:

- `.github/**`, `.gitlab-ci.yml`, `.circleci/**`, `azure-pipelines.yml`,
  `.buildkite/**`, `Jenkinsfile`
- `tests/**`, `test/**`, `spec/**`, `**/conftest.py`, `**/test_*.py`,
  `**/*_test.py`, and the common JS/TS test file names

A repo can opt in with `allow_test_edits: true`, `allow_ci_edits: true`, or
`allow_protected: true`, and can add its own paths with `protected_paths:`.
When tests are allowed, the build records `tests_touched` in its run log.

Adding a **brand-new** test file is allowed by default: that is the discipline
`require_tests` asks for, and a new file does not weaken an existing test.
Editing or deleting a test that existed at the base commit stays refused; a
test file the build created may be revised or removed, which is the normal
write-test, see-it-fail, fix-it loop. `conftest.py` and `__init__.py` change how
other tests run, so they are never "new test" additions; an explicit
`protected_paths:` entry always wins. A case variant that would collide with a
tracked path on macOS/Windows (`TESTS/test_app.py` beside `tests/test_app.py`)
is refused on Linux too. Matching is case-insensitive on every platform
(`.GitHub/...`, `TESTS/...`, `.ENV` are protected too) and checks the
symlink-resolved path, so a symlinked directory inside the repo cannot sidestep
`tests/**`.

Protection on the **tool** is not enough: checks execute model-written code,
and that code can change any file. So the commit step enforces the boundary
too — it stages only the model's writes, refuses any other change the checks
made, and computes `tests_touched`/`ci_touched` from the real diff.

The checks command itself lives in the repo's frontmatter, outside the
checkout, so the model cannot rewrite it. If `checks:` calls a file the model
can edit (`make test`, `npm test`), add that file to `protected_paths:`.
`stead repo set` warns when the command names a runner whose config is present
but unprotected (`make` → Makefile, `npm`/`yarn`/`pnpm` → package.json,
`pytest`/`unittest`/`tox`/`nox` → conftest.py, pyproject.toml, tox.ini,
noxfile.py, setup.cfg, pytest.ini). Protection is opt-in, so the warning is
there to catch the files you would otherwise miss.

## What counts as a build attempt

Only a run that reached the model is a build attempt. A precondition failure
(dirty checkout, no approval) and an infrastructure failure (the model is
unreachable) do not write a build record, do not spend the daily budget, and
remove the empty branch so the spec stays eligible for the next run. A run that
reached the model and failed writes a record with a reason code — `protocol`,
`gate`, `checks`, `budget`, `tamper`, or `infrastructure` — quarantines its work
in progress on the branch, and spends the budget.

## Merge gates

The workflow requires addressing all actionable human and bot PR comments before
merge (see `AGENTS.md`). A green review-bot check only means the check completed;
it is not proof the feedback was addressed. This is a workflow requirement, not
an automatic comment-resolution check in `stead factory merge`.

`stead factory merge` checks the following:

1. The repo file explicitly sets `reach: deliver` or `reach: merge`. Merge is never inherited from the install
   default.
2. The build runs from a non-default branch, and the pull request's head is
   that branch, based on the default branch.
3. Every reported check is green.
4. The checks run is trusted: `checks_isolation: docker`, `podman`, `vm`, or
   `devcontainer`, or the repo explicitly sets `trust_checks: host`.
5. The default branch has required status checks — read from branch protection,
   or from the branch rules API (rulesets) when protection is not readable.
   Otherwise "branch protection is not bypassed" would protect nothing. A repo
   can acknowledge that with `merge_without_required_checks: true`.
6. The pull request head still equals the commit Stead built and recorded. The
   merge passes `--match-head-commit <sha>`, so a head that moved (a human
   pushed edits) is refused rather than merged unreviewed.
7. An **independent reviewer** approves the diff. That is a separate model
   invocation with a fresh context (the builder's transcript is never reused),
   given only the approved spec and the diff; it must confirm every acceptance
   criterion and that tests/CI were not weakened. A reject blocks the merge. A
   repo can opt out explicitly with `merge_without_review: true`; the reviewer
   model is `stead model set --review`, falling back to the builder model.

The command never passes `--admin`, never pushes the default branch, and never
merges a draft.

## Empty work: CI and acceptance checks

A build can pass the repo's checks and still not implement the spec. Observed in
dogfood: the model added a stray file at an invented path, never wired the
feature, and the existing test suite passed because nothing tested the new
behavior. Green checks are not the same as criteria met. The mitigation is a
stack, not one trick:

1. **Force coverage locally.** `require_tests` (default on) refuses `finish` on a
   code spec with acceptance criteria until the build adds a test. The test
   should fail without the change and pass with it, so the suite grows to cover
   the criterion. A repo can opt out with `require_tests: false`.
2. **Protect the gate.** `.github/` and CI config are protected paths, so the
   model cannot edit the workflow to make CI pass.
3. **CI as an independent required check.** The pull request triggers the repo's
   real CI, which re-runs the suite (including the new test) on a clean runner.
   If the feature is not wired, the new test fails and the PR is red.
4. **Merge gated on green required checks.** With CI as a required status check
   on the default branch, red CI blocks merge — a human cannot merge it without
   overriding branch protection. At the `pr` ceiling Stead opens the PR and a
   person reviews; CI is the objective backstop.

What CI cannot close: a model-written test can be trivially passing or test the
wrong thing, and CI runs whatever test was written. The merge gate now includes
an **independent reviewer pass** (a fresh invocation that must approve the diff
against the spec), which raises the cost of empty work. It is not a proof. The
remaining piece is an **acceptance check** that exercises the actual feature
independent of the model's tests — a per-spec `acceptance:` command (for
example, run the new CLI flag and assert the behavior) bound to the spec's
domain-separated approval hash and executed during `stead build` or via
`stead spec acceptance`. `stead build --wait` can poll PR checks and record
the outcome in the ledger.

## Forge & tracker writes, and webhooks

Today the remote forge writes are `publish` (push an isolated branch, open a PR),
`merge`, and the gated issue **comment**. Sync is strictly read-only. From the
cockpit, publish, merge, and comment are reachable behind an explicit
confirmation and are refused on a shared server; they are otherwise the same
gated commands. The
[MVP](mvp.md) requires Stead to **comment on the source issue linking the PR**
so a human can merge and close together; Stead can also **file local-only
issues upstream** via `stead contribution file` (or the cockpit `File upstream`
button), gated like publish/merge with explicit per-repo `allow_issue_file: true`,
`kind: own` only, confirmation in the cockpit, and refused on a shared server.
The comment is likewise gated with explicit per-repo `allow_comment: true`,
`kind: own` only, never from assembly, never the
default, and idempotent (one marked comment, updated in place). Before posting,
one read-only lookup verifies the number is a real upstream issue; a local-only
spec (no issue, or a number that belongs to a PR — the number space is shared)
is skipped cleanly, never posted onto `pull/<N>`. It carries no CI status today
— a stale status is worse than none — but the marked comment is the place CI
status could later be refreshed on `--wait`. It is lower-risk than merging but
is still a public remote write under the user's identity.

**Linear/Jira trackers and inbound webhooks:**

- `stead sync tracker` is read-only by default (GraphQL queries for Linear,
  `GET` search for Jira) and preserves local Stead fields (`spec_sha`,
  `spec_approved`, `acceptance`, local body).
- Remote tracker writes require explicit per-repo opt-in: `stead tracker comment`
  requires `allow_tracker_comment: true`, and automatic build/merge issue state
  transitions require `allow_tracker_transition: true`. Credentials come only
  from environment variables (`STEAD_LINEAR_API_KEY`, `STEAD_JIRA_TOKEN`,
  `STEAD_JIRA_EMAIL`), never Markdown or config, and endpoints must use
  `https://` and pass Stead's SSRF guard.
- Inbound `POST /hook` (off until `stead hook set` configures a secret) verifies
  GitHub HMAC (`X-Hub-Signature-256`), GitLab (`X-Gitlab-Token`), Stead
  (`X-Stead-Hook`), or Linear (`Linear-Signature` HMAC-SHA256) in constant time
  and deduplicates replays using delivery IDs (`X-GitHub-Delivery`,
  `X-Gitlab-Event-UUID`, `Linear-Delivery`).

## ChatOps security (`POST /api/chatops` & `wss://` Socket Mode)

- **HTTPS is mandatory:** `POST /api/chatops` unconditionally returns `403` over
  plaintext HTTP — even in local mode — unless the server runs with native TLS
  (`--tls-cert` / `--tls-key`) or receives `X-Forwarded-Proto: https` from an
  IP listed in `STEAD_TRUSTED_PROXIES`.
- **Cryptographic verification & replay defense:** Every request must pass
  provider signature verification before any action runs:
  - Slack: `X-Slack-Signature` HMAC-SHA256 over `v0:{timestamp}:{body}` with
    `STEAD_SLACK_SIGNING_SECRET`, a ±300s timestamp window, and a bounded
    in-memory replay nonce cache.
  - Discord: `X-Signature-Ed25519` + `X-Signature-Timestamp` verified with
    `STEAD_DISCORD_PUBLIC_KEY` (requires `stead[security]`), ±300s window, and
    replay cache.
  - Telegram: constant-time `X-Telegram-Bot-Api-Secret-Token` check against
    `STEAD_TELEGRAM_SECRET_TOKEN` (minimum 16 characters) with replay nonce
    tracking.
- **Strictly bounded actions:** ChatOps allows only four human-gated actions —
  `steer`, `approve_spec` (which requires `expected_spec_sha` matching the
  current spec hash so a stale or tampered card cannot approve modified text),
  `stop_factory`, and read-only `status`. It never executes arbitrary shell
  commands and never bypasses per-repo autonomy ceilings.
- **Socket Mode transport:** Outbound Socket Mode (`stead[live]`) strictly
  enforces `wss://` (refusing `ws://`) and validates the endpoint through
  Stead's SSRF guard.

## Encrypted backups

`stead backup --encrypt --passphrase-env STEAD_BACKUP_PASSPHRASE` (requires
`stead[security]` / `cryptography`) encrypts the verified SHA-256 zip archive
with Scrypt (`n=2**14, r=8, p=1`, 16-byte random salt) + AES-256-GCM (12-byte
nonce, authenticated `STEADENC1` magic header + salt AAD) and writes a
`0o600` `.zip.enc` archive. The passphrase is always read from an environment
variable (`--passphrase-env`, defaulting to `STEAD_BACKUP_PASSPHRASE`) and is
never accepted as a CLI argument. `stead restore <archive.zip.enc> --passphrase-env STEAD_BACKUP_PASSPHRASE`
authenticates and decrypts the archive, verifies every file's SHA-256 checksum
against `manifest.json`, and rejects path traversal before writing to disk.

## Shared server: sessions, roles, ACLs, audit, rate limits, and TLS

`stead ui --deploy` and the Docker image serve several people. Accounts are
names with scrypt password hashes, persisted SQLite sessions (`state.db`
`sessions` table storing SHA-256 cookie digests only, sliding expiry,
per-session CSRF tokens, `SameSite=Strict`), a role (`viewer`, `editor`, or
`admin`, checked live on every request; role/password/disable/delete changes
revoke active sessions keyed on account name), and optional per-repo
`allowed_repos` ACLs (`stead account repos`).

- **`viewer`**: read-only (all `POST` writes blocked with `403` except sign-out and self-service `/api/account/password`).
- **`editor`**: can edit context objects, tasks, and inbox (with optimistic concurrency `409 Conflict` checks); all admin/host/pipeline routes (including `/api/account*`, `/api/audit`, `/api/actor*`, `/api/settings*`, `/api/hook`, `/api/model*`, `/api/factory/*`, `/api/build*`, `/api/review*`, `/api/spec/*`, `/api/improve/*`, `/api/task/cancel`, `/api/init`, `/api/upgrade`, `/api/doctor/fix`, `/api/gc`, `/api/backup`, `/api/schedule`, `/api/context/compact|publish`, `/api/sync*`, `/api/eval/*`, `/api/prompt/promote`, `/api/repo/detect-checks`, `/api/repair`, and `force: true` object deletes) are blocked with `403`.
- **`admin`**: full shared-server permissions (local execution and remote-write refusals still apply).
- **Per-repo ACLs & private-note scoping**: accounts with `allowed_repos` configured only see allowed repos and linked objects across `snapshot`, `search`, `wiki`, `object`, `timeline`, and `graph`; unauthorized repos and unlinked private notes return `403`/empty.
- **Audit log**: shared-server `POST` mutations append sanitized entries (`ts`, `account`, `actor`, `role`, `client_ip`, `method`, `path`, `status`, `target` — never passwords or tokens) to gitignored `private/audit.jsonl` (`stead audit list`, admin-only `GET /api/audit`).
- **CSP, Origin, Host & Proxy security**: HTML responses use per-response cryptographic CSP nonces (`'nonce-...'`) with zero `'unsafe-inline'` in `script-src`/`style-src-elem`; state-changing `POST`s verify `Origin`/`Referer` and per-session `X-Ctx-Token`; `STEAD_ALLOWED_HOSTS` restricts accepted `Host` headers; `STEAD_TRUSTED_PROXIES` governs `X-Forwarded-For`, proxy `X-Forwarded-Proto: https` (`Secure` cookies + HSTS), and optional reverse-proxy SSO identity headers (`STEAD_SSO_HEADER`).
- **Rate limiting**: sliding-window limits per client IP and per authenticated account (`10/min` auth on `/api/session`, `60/min` writes on shared-server `POST`, `300/min` reads on shared-server `GET`), with bounded client tracking and explicit `STEAD_TRUSTED_PROXIES` support.
- **Native TLS & transport**: optional `--tls-cert` / `--tls-key` (or `STEAD_TLS_CERT` / `STEAD_TLS_KEY`) enables TLS 1.2+ with deferred per-thread handshakes, 30s Slowloris socket timeouts, bounded request concurrency, HTTP/1.1 keep-alive, and unauthenticated `GET /healthz` for container healthchecks.
- Assembling a factory bundle from the cockpit never pushes. Publish is a separate action.
- **The cockpit refuses to start a build or remote write on a shared server.**
  A build runs model-written code on the host. `STEAD_ALLOW_SERVER_BUILD=1`
  overrides only local builds for a server you fully trust; remote GitHub writes
  (publish, merge, comment, issue filing) remain refused on a shared server.
- **Execution fields are read-only in the cockpit on a shared server:**
  `checks:`, `checks_isolation`, `checks_image`, `protected_paths:`,
  `trust_checks`, `executor`, `executor_command`, `require_independent_reviewer`,
  the `allow_*` flags, `acceptance:`, reach, trigger, `code_path`,
  `default_branch`, the contribution `author` role, authoring a spec with
  acceptance criteria, spec approval, **the model endpoint, and the install
  factory defaults**. Setting a model also drops the stored key whenever
  `base_url` moves to a different host, so a key never rides along to a new
  endpoint. Edit all of these on the machine that runs builds.

## What leaves the machine

Nothing is sent to the Stead authors. There is no telemetry. The only
outbound calls are the ones a command makes:

| Command | What is sent | Where |
|---|---|---|
| `stead sync github` | Read-only `gh` queries for your PRs, reviews, issues, and optional `--inbound-prs`; read-only PR state to reconcile build records (merged/closed, human edits) | GitHub, through `gh` |
| `stead sync gitlab` | Read-only `glab` queries for your GitLab MRs and issues | GitLab, through `glab` |
| `stead sync tracker` | Read-only GraphQL/REST queries for open issues on repos with `tracker: linear` or `tracker: jira` (using `STEAD_LINEAR_API_KEY` / `STEAD_JIRA_TOKEN` from the environment) | Configured Linear or Jira API endpoint |
| `stead tracker comment` / `allow_tracker_transition` | Opt-in comment text or build/merge issue state transition (only when `allow_tracker_comment: true` or `allow_tracker_transition: true` is set on the repo) | Configured Linear or Jira HTTPS endpoint |
| `stead factory run --generate` | The assembled prompt: digest = cached public contributions; project status = one project's tasks, documents, meetings; feature-builder = spec, criteria, repo notes, related documents | Your configured model endpoint |
| `stead spec draft` | Issue description, comments, repo tree, and read-only source excerpts inspected during research | Your configured `draft` (or default) model endpoint |
| `stead build` / `stead repair` | The system prompt, approved spec body, repo conventions and related context (marked untrusted), repo tree, read files, check output, and (for `repair`) failing CI logs | Your configured `build` model endpoint (and `gh`/`glab`/`tea` for CI logs) |
| `stead review` / `stead address` | Approved spec, branch diff, and (for `address`) PR review comments and read files | Your configured `review` / `address` model endpoint (and `gh`/`glab`/`tea` for review threads/push) |
| `stead eval judge` / `stead eval replay --live` / `stead model bench` | Draft/fixture prompts and pass criteria | Your configured `judge` / target role model endpoint |
| `stead factory publish` / `merge` / `comment` / `contribution file` / `sync context --push` | Isolated branch push, PR/MR metadata, fixed comment/issue text, or context-store git push (all explicit and confirmation-gated) | GitHub (`gh`), GitLab (`glab`), Forgejo (`tea`), or configured git remote |
| `stead notify` | Opt-in task-completion, failure, approval-needed, and spend-cap warning payloads (SSRF-guarded `https://` only, off unless configured in `stead.json`) | Configured generic webhook, Slack, or Discord HTTPS URL |
| `otel` (`ctx/otel.py`) | Opt-in OTLP/HTTP JSON `gen_ai.*` model call spans (tokens, cost, model name, status — off unless `"otel": {"enabled": true}` is set in `stead.json`; SSRF-guarded) | Configured OTLP/HTTP collector endpoint |
| `POST /api/chatops` & Socket Mode | Opt-in ChatOps status/steer/approval replies when configured over TLS (`https://` / `wss://` only; SSRF-guarded) | Configured Slack, Discord, or Telegram TLS endpoint |
| `stead ui` / `stead mcp` / `stead acp` | Nothing external. The cockpit has no external assets; `stead mcp` and `stead acp` speak local stdio JSON-RPC (and `POST /mcp` serves MCP 2.0 Streamable HTTP on loopback or your own container; read-only by default; `--public-only` hides private files; see [MCP Server](mcp.md)). | Loopback / stdio, or your own container |

`stead model set --provider ollama` or `--provider lmstudio` keeps every prompt
on this machine. The feature-builder bundle can contain private documents on
purpose: they are what makes the build good. The bundle is local, and it is
sent only when you run a model step. The pull request body Stead opens is fixed
text and the public spec title; it never includes private notes.

## How the public/private split is enforced

- `context/contributions/` and `context/repos/` are the public layer.
- `context/documents/`, `context/meetings/`, `context/tasks/`, and project
  bodies are private.
- The digest assembler reads only contributions and repo metadata, so private
  notes cannot enter it. A test covers this.
- The feature-builder bundle deliberately includes related private documents so
  the build has context. It is marked as possibly private and is not published.
- The wiki is a projection over the same files. It has no separate store, and
  its change requests are ordinary private documents.

## Write-back has a human gate on interpretation

A delivered build writes **facts** back automatically: a versioned
`build-record` document, the contribution state on merge, and linked task
status. A failed build writes a record too (with its error class), so the
ledger has a failure rate. `stead factory merge` updates the record to merged;
a human merge under the `pr` ceiling is reconciled by `stead sync github`,
which also flags a human edit when the PR head differs from the recorded
commit. Prior records feed the next bundle for that repo.

Anything **interpretive** — a decision, a glossary term — the build may only
*propose* as an inbox note. A person triages it into `context/documents/`. The
agent cannot quietly rewrite the context that later builds depend on.

## Known gaps

What is built versus deferred is tracked in [MVP](mvp.md); these are the
residual risks of the design, not the project status.

- The independent reviewer runs deterministic pre-model static diff checks
  (protected/secret/renamed/quoted paths) and structured criterion verification,
  but the LLM pass is still not a formal guarantee; enable
  `require_independent_reviewer: true` to require a reviewer model distinct from
  the builder.
- Stead enforces per-build token/USD budgets and cumulative daily/monthly USD
  spend caps (`private/spend.jsonl`), and surfaces provider HTTP 429/402 quota
  errors (`QuotaExceededError`). A provider-side quota is still worth setting
  for defense in depth.
- Shared-server permissions are role-based (`viewer`/`editor`/`admin`), not
  per-object; use a reverse proxy with SSO if exposing beyond a trusted team.
  In `--deploy` shared-server mode, model endpoints also enforce an SSRF
  metadata guard blocking cloud-metadata hosts, link-local IP addresses, and
  unsafe HTTP redirects (`ctx/models.py`).
- Container isolation (`checks_isolation: docker`, `podman`, `vm` with
  `--runtime runsc` / `checks_runtime`, or hardened `devcontainer`) is per repo
  and opt-in, not enforced globally. Host checks (and host-trusted CLI
  executors) can still read any file your user can read.
- Forge operations (`publish`, `merge`, `repair`, `address`) route through `ctx/forge.py`
  (`GitHubCliAdapter`, `GitLabCliAdapter`, `ForgejoCliAdapter`, `LocalGitAdapter`) with explicit
  host/forge selection (`forge:` on the repo object) and the docs-only `spec`
  rung enforced before push.
- A model can still write a test-shaped file outside the protected globs if the
  repo's layout is unusual. Add it to `protected_paths:`.
