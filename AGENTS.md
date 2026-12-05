# AGENTS.md — Stead

Entry point for **any** agent (Hermes, Claude Code, Codex, Cursor, or a human).
This file follows the open AGENTS.md convention. Nothing here is tied to a
specific tool, model, or vendor.

> Guiding principle: **Rent the intelligence. Own the context.**
> All knowledge lives in plain Markdown + YAML frontmatter, versioned with git.
> Base `stead` is Python standard library only (`dependencies = []`) with
> optional, gracefully-degrading capability extras (`stead[rag]`, `stead[code]`,
> `stead[security]`, `stead[live]`). The core is fully offline. External CLI
> executors (`claude-code`, `codex`, `gemini-cli`, `opencode`, `aider`), MCP
> 2.0, and ACP (`stead acp`) are first-class peers to `builtin`. Optional
> **read-only** forge/tracker sync uses `gh`, `glab`, `tea`, or env-keyed APIs;
> optional factory runs call the model endpoint or CLI harness the user
> configured. No vendor SDK, no hardwired key, no SaaS account required to read
> or write context.

## Tool preference

**Prefer the cockpit (GUI) over the CLI — always.** For every operation the
local cockpit (`stead ui`) exposes, drive it there first: the page reads and
writes the same markdown through the same handlers as the CLI, so the SQLite
index stays in sync and remote writes stay confirmation-gated. Reach for the CLI
only when the cockpit does not offer the operation (for example `stead doctor`,
`stead metrics`, `stead factory merge`, `stead build --publish --wait`) or when
a script or a scheduled job needs it.

**CLI ↔ GUI parity — always.** Every feature, flag, and behavior ships in both
the cockpit and the CLI in the same change. When you add or change something,
implement it on both sides: a cockpit control has a matching CLI flag/command,
and a CLI capability has a cockpit control. Do not leave one side behind (for
example a cockpit action that auto-resolves a value while its CLI command still
requires the flag). Both sides share the same handlers and helpers — never
duplicate logic that should resolve identically.

## What this system is

A local **context system** plus **factories**, covering both your
own projects and the open-source projects you contribute to (one cockpit).
The shape comes from Notion's *A New Shape for Work*. The deliberate twist is
that a factory executes as a pipeline, not merely a prompt, and that autonomy
is granted per repo rather than globally.

1. **Context system** — one shared, organized, versioned place where humans and
   agents read and write knowledge. Objects: projects, tasks, documents,
   meetings, repos, contributions. Relations live in frontmatter. Everything
   has one logical home.
2. **Factories** — named pipelines that take an input through plan, build,
   verify, and delivery under a per-repo reach ceiling. Each lives under
   `factories/<name>/` with versioned prompts, evals, and run logs.
   `weekly-contribution-digest` covers OSS and own-project PRs.
   `weekly-project-status` drafts one project's status. `feature-builder` turns
   an authored feature spec into a planning-first issue→PR build.
   `context-maintenance` drafts a triage note for the inbox, broken relations,
   stale objects, and duplicate titles. See `docs/spec-kit-workflow.md`.

## Layout

```
AGENTS.md            <- you are here (agent entry point)
README.md            <- human entry point
CONVENTIONS.md       <- ontology + frontmatter schema (READ BEFORE WRITING)
PLAN.md              <- design history (owned by the human; do not edit)
docs/                <- human documentation (start at docs/README.md)
  spec-kit-workflow.md <- always-on SDD flow (method selects tooling only)
context/
  projects/          <- one .md per project
  tasks/             <- one .md per task (status: to-do|doing|done|blocked)
  documents/         <- PRIVATE notes, decisions, specs, research
  meetings/          <- meeting notes, linked to projects
  repos/             <- one .md per repo/project (kind: own|oss)
  contributions/     <- cached GitHub issues/PRs (visibility: public)
  actors/            <- humans and agents who write here (kind: human|agent)
inbox/               <- unsorted capture; triage it, don't let it rot
factories/
  weekly-contribution-digest/   <- OSS + own-project digest
  weekly-project-status/        <- own-project status updates
  feature-builder/              <- issue->PR planning-first build
  context-maintenance/          <- inbox, relations, stale, duplicates
    FACTORY.md       <- trigger, inputs, stages, outputs, risk level
    prompts/v2.md    <- versioned prompt (production; v1 retired)
    evals/           <- test cases + pass criteria (JSON)
    runs/            <- one directory per run: bundle.md, prompt.md, run.json
ctx/                 <- Python stdlib-only package (python -m stead)
  ui.py              <- localhost cockpit (stead ui); cockpit.html is the page
  schema.sql         <- SQLite schema; state.db is rebuilt from this
  sync.py            <- read-only GitHub sync via gh subprocess
  deliver.py         <- file an approved run as a document
  schedule.py        <- cross-OS local job scheduling (Windows, macOS launchd, Linux systemd/cron)
stead/               <- the `python -m stead` package entry
private/             <- GITIGNORED; shared-server account hashes
state.db             <- GITIGNORED, rebuildable operational index (stead init)
```

## How to read (navigation protocol)

0. The status of the Stead project itself lives in `docs/mvp.md` — the single
   source. The README, `docs/trust.md`, and `docs/vision.md` link to it rather
   than restating it.
1. Start here, then read `CONVENTIONS.md` for the frontmatter schema.
2. "What is the status of project X?" -> `python -m stead status <project-id-or-slug>`
   or read `context/projects/<slug>.md` plus the task files whose frontmatter
   `project:` points at it.
3. "What needs my attention across my OSS work?" -> `python -m stead contribution list`,
   then `python -m stead digest` (or `factory run --factory weekly-contribution-digest
   --shadow`) and read the bundle under `factories/weekly-contribution-digest/runs/`.
4. Follow frontmatter relations (`project:`, `repo:`) instead of guessing folders.
   Files are the source of truth; `state.db` is an index that can always be
   rebuilt with `python -m stead init`.

## How to write (safety rules)

- **Always** give new objects full frontmatter: `id`, `type`, `title`, `created`,
  `updated`, plus relations (`project:` for tasks/docs/meetings; `repo:` for
  contributions). Schema and naming rules: `CONVENTIONS.md`.
- **One logical place** per object. If unsure where something goes, put it in
  `inbox/` and flag it for triage. Never scatter freestyle files.
- Write through the cockpit or the CLI (both keep files and the SQLite index in
  sync). If you edit markdown by hand, run `python -m stead init` afterwards to
  re-index (init is a safe, idempotent rebuild).
- Update the `updated:` date whenever you change an object. Never edit `created:`
  or `id:`.
- **Public/private split:** GitHub-derived data (`repos/`, `contributions/`) is
  public; your notes and strategy (`documents/`, `meetings/`, project/task bodies)
  are private. Never copy private strategy into a contribution file or a digest.
- **Core GitHub access is read-only:** `sync`/`digest` never create
  issues/PRs/comments/labels and never push; the digest only drafts locally and a
  human reviews before anything is filed. The gated exceptions are explicit
  commands, not factory assembly: `stead factory publish` may push an isolated
  branch and open a pull request; `stead factory merge` may merge when the repo
  explicitly allows Deliver and the merge gates pass. Neither pushes the default
  branch. From the cockpit, publish, merge, and comment require explicit
  confirmation and are refused on a shared server.
- Do not edit `PLAN.md`. Do not delete run logs under `factories/*/runs/`.
- Commit meaningful changes with git; the history is the audit trail.

## CLI reference (run from the repo root, Python 3.11+, zero-dep base)

```
python -m stead version                       # print 0.6.5
python -m stead probe [--no-models] [--json]  # detect local tools (git/gh/docker) and Ollama/LM Studio
python -m stead demo [--clear] [--json]       # seed or clear the self-contained offline demo workspace
python -m stead workspace show [--json]       # show active workspace root and source
python -m stead workspace use [PATH] [--create]  # save default workspace root (avoiding --root)
python -m stead workspace list [--json]       # list saved and recent workspaces
python -m stead workspace clear               # clear saved default workspace root
python -m stead completion bash|zsh|fish|powershell  # print shell completion script
python -m stead doctor [--fix] [--dry-run] [--drift] [--repo ID] [--format text|json|sarif] [--json]  # lint frontmatter, relations & drift
python -m stead model show                    # configured endpoint; never prints the key
python -m stead model set --provider openai|anthropic|gemini|grok|openrouter|ollama|lmstudio|custom --name NAME [--review] [--input-price X --output-price Y] [--prompt-caching|--no-prompt-caching]
python -m stead model add PROFILE --provider P --name NAME [--base-url U] [--key-env E] [--call-timeout S] [--prompt-caching|--no-prompt-caching]  # save a named provider connection
python -m stead model profiles                 # list saved profiles and role bindings
python -m stead model role ROLE PROFILE        # bind build|draft|review|address|judge to a profile (PROFILE "-" = unbind)
python -m stead model remove PROFILE
python -m stead model bench [--role R] [--suite core|role|all] [--history|--compare] [--json]  # readiness self-test & comparison ledger
python -m stead eval run [--factory F]        # structural check, no model
python -m stead eval replay [--factory feature-builder] [--case ID] [--live --role R] [--json]  # code-pipeline replay evals
python -m stead repo set ID --trigger on-demand|watch --reach observe|spec|build|deliver|ghost|shadow|draft-pr|pr|merge [--detect-checks]
python -m stead repo set ID --set checks_isolation=docker|podman|vm|devcontainer --set checks_image=python:3.12-slim [--set checks_runtime=runsc]
python -m stead repo set ID --set forge=github|gitlab|forgejo|local
python -m stead repo set ID --set tracker=linear|jira|none --set tracker_project=KEY [--set tracker_url=URL] [--set allow_tracker_comment=true] [--set allow_tracker_transition=true]
python -m stead repo set ID --set executor=cli --set executor_preset=claude-code|codex|gemini-cli|opencode|aider [--set executor_command="..."]
python -m stead factory stop                  # .stead-stop: halt builds between steps
python -m stead factory start                 # remove the stop file
python -m stead factory defaults --max-builds-per-day N --build-minutes N [--max-tokens-per-build N] [--max-cost-per-build USD] [--max-spend-per-day USD] [--max-spend-per-month USD]
python -m stead factory watch [--build] [--workers N]  # watched feature specs; no push without --publish
python -m stead factory new [--name NAME --title T] [--input project|contribution|repo|none] [--template inbound-pr-triage]
python -m stead factory delete --name NAME [--force]  # refuses shipped factories + run logs without --force
python -m stead capture TEXT [--title T] [--kind K]   # quick-capture a note into inbox/ from anywhere
python -m stead inbox import PATH             # local .eml .ics .md .txt .vtt .srt into inbox/
python -m stead inbox list [--kind KIND]      # read-only: what is waiting in inbox/
python -m stead inbox capture --title T [--body B] [--kind note|decision|glossary|rule]
python -m stead inbox triage NAME --type T [--project P] [--title T]
python -m stead inbox delete NAME
python -m stead integrations raycast [--kind capture|search|all] [--json]   # Raycast quick-capture/search scripts
python -m stead integrations bookmarklet [--origin URL] [--json]            # browser Web Clipper bookmarklet
python -m stead notify show [--json]          # show OS desktop & Slack/Discord/webhook alert settings
python -m stead notify set [--desktop on|off] [--bell on|off] [--webhook-url URL|--clear-webhook] [--webhook-kind generic|slack|discord] [--events LIST]
python -m stead notify test [--json]          # send a test alert
python -m stead otel show [--json]            # show OpenTelemetry OTLP/HTTP GenAI span export settings
python -m stead otel set [--enable|--disable] [--endpoint URL] [--service-name NAME] [--headers-env ENV] [--include-prompts|--no-include-prompts] [--json]
python -m stead chatops show [--json]         # show HTTPS-only ChatOps readiness & provider configuration
python -m stead chatops set [--enable|--disable] [--json]  # enable or disable inbound ChatOps actions
python -m stead hooks github-action           # print GitHub Actions CI workflow running Stead gates
python -m stead hooks pre-push                # print local pre-push git hook script
python -m stead hooks install --repo ID [--force]  # install local pre-push git hook into repo checkout
python -m stead improve list                  # model-proposed improvements (eval-case/prompt/code)
python -m stead improve accept NAME           # apply one: eval-case/prompt write data, code files a task
python -m stead improve edit NAME --change C  # edit the ## Change section of a proposal
python -m stead improve reject NAME [--reason R]  # dismiss one
python -m stead hook set|show|revoke          # capture webhook token (GitHub HMAC, GitLab, Linear-Signature & Jira webhooks)
python -m stead backup [--out PATH] [--no-private] [--encrypt] [--passphrase-env ENV] [--include-private-config] [--json]  # verified zip backup (+ optional AES-256-GCM)
python -m stead restore ARCHIVE [--force] [--passphrase-env ENV] [--include-private-config] [--json]  # checksum-verified restore (+ decrypt)
python -m stead factory publish --contribution ID [--include-proof]  # isolated branch + pull request. Never merges.
python -m stead build --contribution ID [--publish] [--merge] [--resume] [--wait] [--steps N] [--max-tokens N] [--max-cost USD] [--include-proof] [--steer TEXT]
python -m stead steer --contribution ID (--note TEXT [--resume] | --status) [--json]  # queue steering or inspect receipts
python -m stead diff --contribution ID [--stat] [--file PATH] [--notes] [--json]   # inspect committed local git diff on a build branch
python -m stead review --contribution ID [--require-independent] [--walkthrough|--no-walkthrough]  # static diff checks + independent reviewer pass
python -m stead test-quality [--path FILE | --contribution ID] [--format text|json|sarif] [--json]  # multi-language AST hollow-test check
python -m stead review-note add|list|clear --contribution ID ...  # local pre-PR inline review notes
python -m stead address --contribution ID [--local] [--no-push] [--json]  # fix PR (incl. AI review bots) or local review comments
python -m stead repair --contribution ID [--no-push] [--flaky-retries N]  # fetch failing CI logs and run a resumable repair build
python -m stead spec draft --contribution ID [--all] [--redraft] [--profile standard|micro]  # issue -> spec (model)
python -m stead spec approve --contribution ID [--build [--publish --merge --wait ...]]  # bind approval to spec body + acceptance hash
python -m stead spec reject --contribution ID --reason TEXT  # clear approval & record private dead-end rejection memory
python -m stead spec split --contribution ID [--max-slices N] [--deterministic] [--dag] [--stack]  # split large spec into dependency/stacked slices
python -m stead spec acceptance --contribution ID [--path DIR]    # run approved per-spec acceptance command
python -m stead stack status [--repo ID] [--json]                 # inspect stacked PR branches & readiness
python -m stead stack restack --repo ID [--dry-run] [--json]      # rebase stacked child branches onto updated parents
python -m stead slop check (--contribution ID|--path FILE|--diff RANGE|--staged) [--format text|json|sarif] [--github-annotations]  # diff-hunk anti-slop gate
python -m stead slop rules|add|remove ...                 # manage active anti-slop rules
python -m stead factory merge --contribution ID [--cleanup]    # green checks + independent reviewer. Repo must explicitly allow Deliver.
python -m stead actor add --title T [--kind human|agent]       # register a human or agent writer
python -m stead actor list                                     # list actors in context/actors/
python -m stead actor use ID                                   # stamp subsequent local writes with this actor
python -m stead account add --name NAME --actor ACTOR [--role viewer|editor|admin]  # shared-server sign-in. Hash only.
python -m stead account role --name NAME --role viewer|editor|admin  # update a shared-server account role
python -m stead account disable --name NAME [--enable]        # disable or re-enable a shared-server account
python -m stead account delete --name NAME                    # delete an account and revoke its sessions
python -m stead account password --name NAME                  # self-service password change
python -m stead account repos --name NAME [--repos R1,R2|--all]  # per-repo ACL scoping
python -m stead account sessions [--revoke ID|--revoke-all]   # list or revoke persisted sessions
python -m stead audit list [--limit N] [--account NAME]       # inspect shared-server mutation audit log
python -m stead init [--reset] [--update-factories] [--demo]  # rebuild markdown index (preserves runs unless --reset)
python -m stead upgrade [--dry-run] [--json]                  # safely pull newly shipped factory prompts & evals
python -m stead mcp [serve|config|check] [--public-only] [--allow-writes]  # MCP 2.0 stdio server, IDE config & self-test
python -m stead mcp export --target agents|skill|claude|gemini|cursor|copilot|windsurf|all [--repo ID] [--out PATH] [--check-drift] [--json]  # multi-harness instruction sync
python -m stead acp serve [--public-only] [--use-model]       # zero-dep ACP stdio agent server (Zed/JetBrains/Neovim)
python -m stead acp check [--public-only] [--json]            # in-memory ACP JSON-RPC self-test
python -m stead gc [--factory F] [--older-than DAYS] [--keep-last N] [--no-orphans] [--apply]  # prune old run artifacts & orphaned sidecars (dry-run default)
python -m stead lock --contribution ID [--clear] [--force]  # inspect or clear a checkout build lock
python -m stead settings deployment --mode single|multi     # switch deployment mode
python -m stead settings ui --mode simplified|advanced      # switch cockpit Simplified vs Advanced mode
python -m stead settings theme --mode system|dark|light     # switch cockpit color theme (system/dark/light)
python -m stead settings onboarding [--dismiss|--show]      # show or hide Cockpit Getting Started checklist
python -m stead settings rotate                             # rotate shared-server access token
python -m stead project add|set|list ...                    # manage projects
python -m stead document add|list ...                       # manage private/public documents
python -m stead meeting add|list ...                        # manage meeting notes
python -m stead show TYPE ID [--json]                       # inspect any context object
python -m stead rename TYPE ID --title T                    # rename without changing id
python -m stead wiki show|pin|move|request|sync|auto|enrich|import|create ...  # inspect, organize, create/import, auto-sync, Obsidian-mirror, or enrich wiki spaces
python -m stead task add --title T --project P [--status to-do]
python -m stead task list [--project P] [--status S] [--sort] [--json]
python -m stead task set ID --status S
python -m stead status PROJECT                # task rollup + recent factory runs
python -m stead embeddings show [--json]      # inspect hybrid semantic search status
python -m stead embeddings set [--enable|--disable] [--provider ollama|openai|custom] [--model M] [--base-url U] [--key-env E]
python -m stead embeddings index [--force] [--json]  # chunk & embed markdown store into state.db
python -m stead context search QUERY [--repo ID] [--repos R1,R2] [--global] [--json]  # FTS5 BM25 + hybrid & mounted search
python -m stead context graph ID [--depth N] [--json]         # traverse cross-repo relation graph
python -m stead context bundle --contribution ID [--budget N] [--include-private] [--json]  # budgeted two-tier + GraphRAG bundle
python -m stead context bench [--path FILE] [--json]          # evaluate golden retrieval benchmark cases
python -m stead context publish --repo ID [--dir PATH] [--dry-run]  # export public specs, docs, repo.md, glossary.md & events to .stead/
python -m stead context hydrate [--repo ID] [--json]          # offline import of .stead/ specs, docs & decisions
python -m stead context timeline [--since YYYY-MM-DD] [--repo ID] [--repos R1,R2] [--kind TYPE] [--limit N] [--global] [--json]  # chronological timeline
python -m stead context compact --quarter YYYY-QN [--apply] [--include-private] [--generate]  # quarterly history compaction
python -m stead context mount --repo ID --path DIR [--json]  # mount an external peer .stead/ directory
python -m stead context unmount --repo ID [--json]           # remove an external peer .stead/ mount
python -m stead context mounts [--json]                      # list mounted and auto-discovered .stead/ dirs

python -m stead repo add --title T [--url URL] [--kind own|oss] [--status active|paused|archived]
python -m stead repo list [--kind own|oss] [--json]
python -m stead contribution add --title T --repo REPO --kind issue|pr --number N [--role author|assignee|reviewer] [--state open|closed|merged] [--ci pending|pass|fail|none] [--method spec-kit|builtin] [--profile standard|micro]
python -m stead contribution list [--repo R] [--kind issue|pr] [--role R] [--state S] [--ready] [--json] [--count]
python -m stead contribution set ID [--state S] [--ci C] [--review R] [--role R] [--method spec-kit|builtin] [--profile standard|micro] [--acceptance CMD] [--depends-on IDS]
python -m stead contribution file --contribution ID [--label L]  # file a local-only issue upstream (opt-in per own repo)
python -m stead delete TYPE ID [--force]       # TYPE: project task document meeting repo actor contribution

python -m stead sync github [--author @me] [--limit N] [--inbound-prs]  # READ-ONLY refresh via gh
python -m stead sync github --offline                    # no network: re-index cache
python -m stead sync github --digest                     # assemble only if the cache changed
python -m stead pr-triage --repo REPO [--json]           # deterministic triage of cached inbound PRs
python -m stead sync gitlab [--offline] [--repo G/N]     # READ-ONLY refresh via glab
python -m stead sync tracker [--repo ID] [--limit N] [--json]  # READ-ONLY refresh from Linear/Jira
python -m stead tracker comment --repo ID --issue KEY --body TEXT [--dry-run] [--json]  # opt-in Linear/Jira comment (requires allow_tracker_comment: true)
python -m stead sync context [--push] [--message TEXT]   # git commit + pull --rebase (+ optional push) for context/
python -m stead schedule show [--project P] [--interval hourly|daily]   # print weekly or monitor job command
python -m stead schedule install [--project P] [--interval hourly|daily]  # install natively (Windows Task Scheduler, macOS launchd, Linux systemd/cron)
python -m stead schedule uninstall [--job all|weekly|monitor] [--json]  # remove installed scheduled jobs
python -m stead schedule status [--json]                 # offline scheduled-job health log

python -m stead run log --factory F --task REF --prompt-version V [--output TEXT] [--verdict V]
python -m stead run verdict --run ID --verdict approved|rejected [--note TEXT] [--remember]
python -m stead run show ID [--json]                     # inspect run record, prompt, bundle & draft
python -m stead run file --run ID [--title T]   # approved digest/status -> context/documents/
python -m stead run tasks [--limit N] [--json]  # list persisted background tasks & metrics
python -m stead run cancel --id TASK_ID         # cancel a running background task
python -m stead prompt list --factory F
python -m stead prompt promote --factory F --version V
python -m stead factory run --factory weekly-contribution-digest [--shadow|--live]
python -m stead factory run --factory weekly-project-status --project P [--shadow|--live]
python -m stead factory run --factory feature-builder --contribution ID [--shadow|--live]
python -m stead digest                        # shortcut for the digest shadow run
python -m stead metrics [--json] [--repo R] [--since YYYY-MM-DD]  # dogfood numbers: committed vs correct
python -m stead metrics mark ID --correct true|false  # record the hand-checked rubric verdict
python -m stead onboard --title T [--kind own|oss] [--url URL] [--path DIR] [--method spec-kit|builtin] [--no-specify]
python -m stead welcome --title T [--url URL] # first run: one project, no Spec Kit
python -m stead ui [--demo] [--tls-cert CERT --tls-key KEY]  # local cockpit (or shared server with --deploy)
python3 -m unittest discover -s tests -b     # run the test suite (buffered)
```

`factory run` assembles a context bundle and emits the prompt under
`factories/<name>/runs/<run-id>/`. That step is deterministic and does not
call a model. `--generate` sends the assembled prompt to the configured
endpoint and writes `output.md`. It does not post, push, or merge. The digest
factory groups cached contributions by repo (PRs in flight / reviews awaiting
reply / claimed issues / CI flags); the status factory bundles a project's tasks +
documents + meetings; feature-builder bundles a feature spec + acceptance criteria
+ repo conventions. A person or an agent can still read `prompt.md` and record
the result with `stead run log --output ... --verdict ...`. Triggers are
scheduler-agnostic: any cron/Task Scheduler/systemd timer can invoke the CLI.

## Local cockpit

`python -m stead ui` opens a browser on `127.0.0.1:8765` (default port 8765,
printed at startup; `--port N` overrides, `--no-browser` serves without
opening one). A normal start stays on loopback even if Settings says
shared server. `--deploy`, or the Docker image, is the shared server: it
binds `0.0.0.0` and will not start unless an account exists, or
`STEAD_ACCESS_TOKEN` is set and no account exists yet. Human docs:
`docs/README.md`. Deploy: `docs/deploy.md`.

The page reads the same markdown and writes through the same handlers as the
CLI: projects, tasks, documents, meetings, repos, and actors; note edits;
contribution fields (including role, CI, review, and method); inbox capture,
file import, and triage; local issues and feature specs (public files); a
read-only GitHub sync; shadow factory assembly; factory scaffolding; eval
checks and prompt promotion; filing an approved digest or status as a
document; sign-ins, webhook token, index rebuild, and the weekly job. It calls
a model only when Draft with model is checked. Remote writes — publish, merge,
and issue comments — need an explicit confirmation and are refused on a shared
server. Long model steps (build, spec draft, review) run in the background and
are polled for progress.
The Wiki view is the human record for a repo as a Confluence-style space: a
home page, a page tree, and child pages for specs, decisions, glossary, and
tasks, with labels, metadata, and an on-page table of contents. Arrange
reorders and pins; Request a change files a document instead of editing a
generated page.
A contribution body is a public spec, not a private note.
Cockpit factory runs are local: shadow assembly, or a build that plans, edits,
checks, and commits (and may publish or merge behind a confirmation). It refuses
to run a build or a remote write when the deployment is a shared server. The
page has no external assets, so it works offline.

## GitHub sync (read-only, offline-capable)

- `stead sync github` shells out to the open-source `gh` CLI (stdlib `subprocess`)
  and caches your open PRs (author), review-requested PRs, and assigned issues as
  contribution markdown (`visibility: public`). It owns the GitHub-derived fields
  (`title`, `url`, `state`, `ci`, `review`, `updated`); your edits to `role`,
  `method`, `tags`, `related`, `created`, and the body are preserved across
  syncs. A missing `method` is filled with `spec-kit`; sync never overrides it.
- **READ-ONLY:** only `gh search` / `gh pr view` / `gh issue view` / `gh api user`
  (GET). No remote writes, ever. `--offline` skips the network and re-indexes
  cached files.
- `gh` missing or not authenticated -> clear message; use `--offline`. Sample
  data marked `EXAMPLE` lives in `examples/context/`, not in a fresh `context/`.

## feature-builder (issue → PR, within the repo’s autonomy ceiling)

A build target is a `contribution` with `kind: issue`, linked to a `repo`,
tagged `feature-spec` (or `stead-build`, the synced GitHub label), whose body
has a description + a `## Acceptance criteria` checklist and a `## Plan`
section. `stead spec draft --contribution ID` turns a synced issue into one.
`stead factory run --factory feature-builder --contribution ID`
assembles a deterministic, LLM-free, network-free bundle (spec + criteria + repo
conventions + related docs + sibling contributions for a duplicate sweep) and
flags thin/large/criteria-less specs for decomposition. A pluggable coding agent
then reads `prompt.md` and implements under the issue-to-PR discipline (read
issue + comments → duplicate sweep → validate premise → criterion→test map → TDD
red-green → sabotage-test → quality gates → honest CI).

Every run is **spec-driven and planning-first**. No implementation is written
before a specification, a technical plan, and dependency-ordered tasks exist
and have been reviewed. That discipline is unconditional. The contribution
field `method` selects only the *tooling*:

- `method: spec-kit` (default, including when the field is omitted) — Spec-Driven
  Development via the external, optional `specify` CLI (GitHub Spec Kit). Phases:
  constitution → specify → plan → tasks → implement (TDD) → converge.
- `method: builtin` — the same phases, hand-rolled as markdown
  (`constitution.md` / `spec.md` / `plan.md` / `tasks.md`); no `specify` CLI.

Factory assembly never imports or invokes `specify` (`stead onboard` may invoke
`specify init` in a repo checkout unless `--no-specify` is passed). Full flow,
install, and own-vs-OSS
rules: `docs/spec-kit-workflow.md`. Production prompt is `prompts/v2.md`
(`stead init` seeds the highest version as production for a fresh factory and
preserves existing promotions; switch or roll back with `stead prompt promote`).

**Autonomy is two knobs, per repo.** `trigger` is `on-demand` (default) or
`watch`. `reach` is the ceiling: `observe` (default), `spec`, `build`, or
`deliver`. A run may ask for less, never more. Deliver must be explicit on the
repo (`reach: deliver` or `reach: merge`); it is never inherited from install
defaults. `stead factory publish` may push an isolated branch and open a PR.
`stead build --publish` runs the model build first; `--merge` additionally
runs the merge gates. Neither bypasses branch protection or pushes the default
branch.

**Autonomous pipeline.** A factory is not only an assembly step. With a model
configured, `stead build` plans, edits the repo checkout, runs the repo's
`checks:`, commits on an isolated branch, and can publish and merge. The
`trigger: watch` repo plus `stead factory watch --build --publish [--merge]`
turns that into issue-to-delivery without a person in the loop. On-demand and
Observe are the safe defaults.

**[Autonomy ladder](docs/concepts.md#one-ladder-one-vocabulary):** Observe builds
locally without remote writes; Spec can publish only documentation; Build can
publish code without merging; Deliver can merge only after its gates pass.
`shadow`, `pr`, and `merge` alias Observe, Build, and Deliver. Legacy `ghost`
allows only local docs and planning without checks; `draft-pr` opens a draft
PR for a person to review and merge.

**Containment (what the build may touch):** tests and CI config are protected
paths by default; a repo opts in with `allow_test_edits` / `allow_ci_edits`.
`checks:` runs with a scrubbed environment (no model key, no `GH_TOKEN`).
`checks_isolation: docker|podman|vm|devcontainer` runs checks in a networkless
container (with `checks_image` for `docker`/`podman`/`vm`, optional
`checks_runtime: runsc` for gVisor, or hardened `.devcontainer/devcontainer.json`
parsing for `devcontainer`, plus an optional loopback egress allowlist proxy).
Merge requires isolation or an explicit `trust_checks: host`, and the
default branch must have required status checks (or an explicit
`merge_without_required_checks: true`). Merge also runs an independent reviewer
pass unless the repo sets `merge_without_review: true`. A build has a wall-clock
budget (`--max-minutes`, watched builds use `build_minutes`), a token budget
(default 10M, `--max-tokens`) and an optional USD budget, a step cap, and a stop
file (`stead factory stop` / `.stead-stop`). Watched builds stop at
`max_builds_per_day` and the token/cost budgets. `stead doctor` lints the store;
`docs/trust.md` is the threat model and egress table.

**Spec approval is bound to content.** `stead spec approve` stores a SHA-256 of
the body; a build refuses an unapproved spec or one whose body changed. The
`author` role and `feature-spec` tag are labels, not permissions. Bundle text
that is not the approved spec is marked untrusted.

**Write-back & shared server.** A successful build writes a versioned
`build-record` document, updates contribution/task status on merge, and prior
records feed the next bundle. Interpretive notes (decisions, glossary) are only
proposed to `inbox/` for a person to triage. On a shared server the cockpit
makes execution fields (checks, protected_paths, reach, trigger, code_path,
author role, spec approval) read-only, so an account cannot reach a shell
through a later scheduled build. Inbound ChatOps (`POST /api/chatops`) requires
both HTTPS and cryptographic provider signature verification — plaintext HTTP
is unconditionally refused.

**Hard rules (every mode):** never push to main/default branch; merge only
when the repo explicitly allows Deliver and the merge gates pass; no `--admin`; vague or
large specs are flagged, never guessed; report CI honestly. Assembly alone
does no LLM/network/subprocess/remote writes. `stead build` is a separate,
explicit step.

**PR review before merge (all repos and delivery modes).** Use the
[review guide](docs/review.md). Check the live PR, including inline threads,
review summaries, and top-level comments, for human
and bot feedback (including Greptile). Address every actionable comment before
merging or handing off as ready to merge: make and verify the fix on the current
PR head, or record why no change is needed and get reviewer or maintainer
agreement. Always reply inline to each actual review comment thread on GitHub
(`gh api -X POST repos/<owner>/<repo>/pulls/<pr>/comments/<id>/replies`) with
the fix commit SHA and outcome, and resolve the thread where possible. A green
check, including a successful review-bot check, does not clear findings. If
feedback is pending, unresolved, or cannot be verified, hold the merge and say
what is outstanding. This policy does not expand the repo's merge permissions.

## Factory protocol (incremental risk)

1. **Shadow first.** New factories and new prompt versions run in shadow mode
   (`--shadow`, the default): outputs are drafts, a human reviews before anything
   is filed or acted on. The digest **never auto-posts** to GitHub. Assembly
   does not push. Publish and merge are separate commands, and only inside the
   repo ceiling (autonomy ladder above).
2. Promote prompts only after evals pass: `stead prompt promote` refuses until
   every eval case has a recorded pass for that version. The old production
   version is retired, never deleted.
3. Log every run. Review run logs; fix real observed failures, not imagined
   ones. Start simple.
