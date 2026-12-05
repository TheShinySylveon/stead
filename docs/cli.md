# CLI

Run from the repository root (or any directory when installed as a wheel). Base `stead` is Python standard library only (`dependencies = []`) with optional, gracefully-degrading capability extras (`stead[rag]`, `stead[code]`, `stead[security]`, `stead[live]`, `stead[all]`).

```bash
python -m stead
python -m stead version
python -m stead --help
python -m stead <command> --help
```

Run the Python module from the app checkout (or `stead` when installed). `--root` is the data folder,
not the location of the app. For a new local setup, [create a separate
workspace](getting-started.md#install) and pass its absolute path before the
subcommand, for example `python3 -m stead --root "$HOME/Stead Workspace" ui`,
or save it once with `python -m stead workspace use "$HOME/Stead Workspace"`
(or set `STEAD_ROOT`) so subsequent commands discover it automatically. If no
root is passed, set, or saved, the current directory is used. The commands below
omit `--root` for brevity.

## First run, workspace discovery & setup

```bash
python -m stead ui [--no-browser] [--port N] [--host HOST] [--deploy] [--demo] [--tls-cert CERT --tls-key KEY]
python -m stead welcome --title "My Project" [--url URL] [--deployment single|multi] [--save-default]
python -m stead demo [seed|clear|status] [--clear] [--json]
python -m stead probe [--no-models] [--json]
python -m stead workspace show [--json]
python -m stead workspace use [PATH]
python -m stead workspace list [--json]
python -m stead workspace clear
python -m stead completion bash|zsh|fish|powershell
python -m stead init [--reset] [--update-factories] [--demo]
python -m stead upgrade [--dry-run] [--json]
```

`ui`, `welcome`, `onboard`, and `demo` automatically bootstrap a brand-new empty
workspace directory (seeding built-in `factories/` and creating `state.db` when
missing), so you do not need to run `stead init` first.

`ui` opens the cockpit at **http://127.0.0.1:8765/** — port **8765** by
default, printed at startup. `--port N` changes it; `stead.json` can also
set `port`. Pass `--demo` to seed and open the self-contained offline demo
workspace immediately (or manage it standalone via `stead demo [seed|status|clear]`,
with `--clear` kept as an alias for `clear`).
On an empty checkout it shows Welcome. Without
`--deploy` it stays on loopback, even if `stead.json` says multi.
`--deploy` is the shared server. It refuses to start unless an account
exists, or `STEAD_ACCESS_TOKEN` is set for a server that has no accounts yet.
`--tls-cert` / `--tls-key` (or `STEAD_TLS_CERT` / `STEAD_TLS_KEY`) enables
native HTTPS. Prefer Docker. See [Deploy](deploy.md).

`probe` checks local tools (`git`, `gh`, `glab`, `tea`, `docker`, `podman`,
`specify`), installed CLI agent harnesses (`claude`, `codex`, `gemini`,
`opencode`, `aider`), and loopback model servers (Ollama, LM Studio; skip model
checks with `--no-models`). `workspace` shows, sets, lists, or clears your saved default
workspace root (and recent workspaces). `completion` prints a shell completion
script for `bash`, `zsh`, `fish`, or `powershell`.

`welcome` creates one project and a repo record. It does not run Spec Kit.
Pass `--save-default` to save this workspace as your default root (equivalent to
`stead workspace use`). `--deployment multi` prints an access token once and
tells you how to start the container. It does not open the port on this computer.

`init` rebuilds the Markdown index in `state.db` while preserving the runs
ledger and prompt promotions unless `--reset` is passed. `--update-factories`
also pulls newly shipped factory prompts and evals into `factories/`, and
`--demo` seeds the offline demo workspace during initialization.
`upgrade` performs that safe factory prompt/eval update standalone (`--dry-run`
previews added/updated files without writing). If there are no projects, `init`
prints the welcome commands.

`python -m stead doctor [--fix] [--dry-run] [--drift] [--repo ID] [--json]` lints the markdown store without touching it (unless `--fix` repairs mechanical frontmatter drift; `--dry-run` previews repairs): broken frontmatter, missing required fields, duplicate ids, dates that are not dates, `project:` / `repo:` relations that point at nothing, container isolation preflight, and with `--drift` (optionally scoped by `--repo`), dead local code paths, missing symbols, or broken supersession chains. It exits 1 when there are errors. Add `--json` for a machine-readable report.

Full project plus constitution, optional `specify init`:

```bash
python -m stead onboard --title "My App" --kind own|oss \
    [--url URL] [--path DIR] [--method spec-kit|builtin] \
    [--integration claude|copilot|gemini|codex|generic] [--no-specify]
```

See [Spec Kit](spec-kit-workflow.md).

## Projects, tasks, documents, meetings, repos, contributions & wiki

```bash
python -m stead project add --title T [--status active|paused|done] [--body B]
python -m stead project set ID --status active|paused|done
python -m stead project list [--status S] [--json]

python -m stead task add --title T --project P [--status to-do|doing|done|blocked]
python -m stead task list [--project P] [--status S] [--sort] [--json]
python -m stead task set ID --status S

python -m stead document add --title T [--project P] [--repo R] [--visibility private|public] [--tags a,b] [--body B]
python -m stead document list [--project P] [--repo R] [--json]

python -m stead meeting add --title T [--project P] [--date YYYY-MM-DD] [--body B]
python -m stead meeting list [--project P] [--json]

python -m stead show TYPE ID [--json]
python -m stead rename TYPE ID --title T

python -m stead wiki show --repo ID [--page SLUG] [--json]
python -m stead wiki pin --repo ID --page SLUG [--unpin]
python -m stead wiki move --repo ID --page SLUG --direction up|down
python -m stead wiki request --repo ID --text TEXT [--title T] [--page SLUG]
python -m stead wiki sync [--project P | --repo R] [--no-architecture] [--dry-run] [--json]
python -m stead wiki auto [--enable | --disable] [--obsidian-vault DIR | --clear-obsidian-vault] [--vault-name NAME] [--architecture-map | --no-architecture-map] [--json]
python -m stead wiki enrich (--project P | --repo R) [--json]
python -m stead wiki import (--project P | --repo R) [--source PATH] [--overwrite] [--max-files N] [--dry-run] [--json]
python -m stead wiki create (--title T | --project P | --repo R) [--source PATH] [--overwrite] [--max-files N] [--dry-run] [--json]

python -m stead repo add --title T [--url URL] [--kind own|oss] \
    [--status active|paused|archived] [--default-branch B] [--contributing URL] [--notes TEXT]
python -m stead repo list [--kind own|oss] [--json]

python -m stead contribution add --title T --repo REPO --kind issue|pr --number N \
    [--url URL] [--role author|assignee|reviewer] [--state open|closed|merged] \
    [--ci pending|pass|fail|none] [--review requested|approved|changes|none] \
    [--method spec-kit|builtin] [--profile standard|micro]
python -m stead contribution list [--repo R] [--kind issue|pr] [--role R] \
    [--state S] [--ready] [--json] [--count]
python -m stead contribution set ID [--state S] [--ci C] [--review R] \
    [--role R] [--method spec-kit|builtin] [--profile standard|micro] \
    [--acceptance CMD] [--depends-on ID1,ID2|none]
python -m stead contribution file --contribution ID [--label L ...]

python -m stead delete TYPE ID [--force]
```

The `list` commands read the SQLite index and are read-only. `task list --sort`
orders by title then status; `--json` emits a machine-readable array across
`project list`, `task list`, `document list`, `meeting list`, `repo list`, and
`contribution list`. `contribution list` filters by `--repo`, `--kind`, `--role`,
`--state`, and `--ready` (only specs whose `depends_on` dependencies are all
merged); `--count` prints only the number of matching contributions (a bare
integer, or a JSON number with `--json`). `contribution file` files a local-only
issue upstream on GitHub (opt-in per `kind: own` repo with `allow_issue_file: true`).

`show` inspects any object's frontmatter and body (`project`, `task`, `document`,
`meeting`, `repo`, `actor`, `contribution`); `rename` updates the title of a
`project`, `task`, `document`, or `meeting` without changing its `id`. `wiki`
inspects, pins, reorders, or files a change request for a repo's Confluence-style
wiki space.

`method` chooses tooling for feature-builder. It does not turn planning off.
Omitted, it is `spec-kit`. `--profile micro` enables the lightweight spec profile
(≤3 files / ≤80 diff lines).

`delete` removes one object file and its index row. Git history keeps the old
text. It covers projects, tasks, documents, meetings, repos, actors, and
contributions — deleting a contribution also removes the spec drafted from it.
A project with linked objects, or a repo with cached contributions, is refused
unless `--force`.

## Context search, embeddings, bundles, publish, hydrate, mounts, timeline & compaction

```bash
python -m stead embeddings show [--json]
python -m stead embeddings set [--enable|--disable] [--provider ollama|openai|custom] [--model M] [--base-url URL] [--key-env ENV]
python -m stead embeddings index [--force] [--json]
python -m stead context search QUERY [--repo ID] [--repos R1,R2] [--global] [--json]
python -m stead context graph ID [--depth N] [--json]
python -m stead context bundle --contribution ID [--budget CHARS] [--include-private] [--json]
python -m stead context publish --repo ID [--dir PATH] [--dry-run]
python -m stead context hydrate [--repo ID] [--json]
python -m stead context mount --repo ID --path DIR [--json]
python -m stead context unmount --repo ID [--json]
python -m stead context mounts [--json]
python -m stead context timeline [--since YYYY-MM-DD] [--repo ID] [--repos R1,R2] [--kind TYPE] [--limit N] [--global] [--json]
python -m stead context compact --quarter YYYY-QN [--apply] [--include-private] [--generate] [--json]
python -m stead context bench [--path FILE] [--json]
```

`embeddings` configures and indexes optional Hybrid GraphRAG semantic search:
Markdown documents are split into heading-aware chunks, packed as IEEE 754
`float32` BLOBs in `state.db` (accelerated with `sqlite-vec` / `fastembed` when
`stead[rag]` is installed), and fused with BM25 and 1-hop relation graph boosts
via Reciprocal Rank Fusion (RRF).

`context search` is read-only: when `state.db` exists, it ranks matches via
SQLite FTS5 BM25 (and RRF hybrid semantic + graph ranking when embeddings are
enabled) and merges exact substring matches; without `state.db` it falls back
to a markdown scan. Pass
`--repos` for federated multi-repo queries and `--global` to include mounted
peer `.stead/` directories (`context mount` / `unmount` / `mounts`).
`context graph` traverses incoming and outgoing cross-repo relations up to
`--depth N` hops (1–5, default 2). `context bundle` assembles a two-tier,
character-budgeted (`--budget CHARS`), provenance- and staleness-tagged slice
(mandatory spec/repo/glossary + FTS5-ranked related docs). `context publish`
exports public specs, opted-in docs, `repo.md`, public `glossary.md`, and
repo-filtered public `history/events.jsonl` into `.stead/` with manifest-based
pruning and DLP secret checks (`--dry-run` validates without writing);
`context hydrate` imports `.stead/` specs, docs, and decisions offline into
`context/`. `context timeline` merges context objects, factory runs,
`history/events.jsonl`, and (with `--global`) mounted peer `.stead/` events;
`context compact` summarizes one quarter's events into `history/YYYY-QN.md`
(dry-run by default; `--generate` drafts an executive summary with the configured model).

## People, accounts, audit, status & sync

```bash
python -m stead actor add --title "Ada" --kind human|agent
python -m stead actor list
python -m stead actor use actor-ada

python -m stead account add --name ada --actor actor-ada [--role viewer|editor|admin] [--password PW]
python -m stead account list
python -m stead account role --name ada --role viewer|editor|admin
python -m stead account repos --name ada [--repos R1,R2 | --all]
python -m stead account disable --name ada [--enable]
python -m stead account password --name ada [--current OLD --new NEW]
python -m stead account reset --name ada
python -m stead account sessions [--name ada] [--revoke PREFIX | --revoke-all] [--json]
python -m stead account delete --name ada
python -m stead audit list [--limit N] [--account NAME] [--path PREFIX] [--json]

python -m stead status PROJECT
python -m stead sync github [--author @me] [--limit N] [--digest] [--inbound-prs]
python -m stead sync github --repo OWNER/NAME [--repo ...] [--remember]
python -m stead sync github --all-repos [--remember]
python -m stead sync github --offline
python -m stead pr-triage --repo REPO [--json]
python -m stead sync gitlab [--offline] [--repo GROUP/NAME ...] [--json]
python -m stead sync tracker [--repo ID] [--limit N] [--json]
python -m stead tracker comment --repo ID --issue KEY --body TEXT [--dry-run] [--json]
python -m stead sync context [--push] [--message TEXT] [--json]
```

`sync github` is read-only. It uses `gh`. `--offline` only re-indexes files
already on disk. `--digest` assembles the digest only when the cache changed.
`--inbound-prs` also caches open inbound PRs for scoped/tracked GitHub repos
so `stead pr-triage --repo REPO` can triage them deterministically offline.
`sync gitlab` caches your GitLab MRs and issues read-only via `glab`.
`sync tracker` performs read-only issue sync for repos configured with
`tracker: linear` or `tracker: jira` (using Jira `/rest/api/3/search/jql` and
reading credentials from env vars `STEAD_LINEAR_API_KEY` / `STEAD_JIRA_TOKEN`,
never from config). `tracker comment` posts a comment to a Linear or Jira issue
when the repo explicitly opts in via `allow_tracker_comment: true` (`--dry-run`
previews without sending).
`sync context` commits local `context/` + `inbox/` changes, runs `git pull --rebase`,
and pushes only when `--push` is passed.

Sync also reconciles cached state against live GitHub: a merged or closed PR
stops showing as open; a cached issue that was closed upstream is dropped from
the cache when it was never started (no draft, approval, or build record), or
marked `closed` when it was started — so a started issue stays visible and can
be deleted deliberately with `stead delete contribution ID`.

By default `sync github` caches your open PRs, review requests, and assigned issues from
every repo. `--repo OWNER/NAME` (repeatable) limits one run to those repos;
nothing outside them is written, not even a repo file. `--remember` saves that
list as the store's scope in `stead.json`, so a plain `sync github` (and the
scheduled job) stays inside it. `--all-repos` ignores the saved scope for one
run, and `--all-repos --remember` clears it.

`actor use` remembers who is writing on this computer. Later writes stamp
`actor:` when that file exists. `account` commands manage shared-server sign-ins,
roles (`viewer`/`editor`/`admin`), per-repo `allowed_repos` ACLs, active SQLite
sessions, and lifecycle (`disable`, `password`, `reset`, `delete`). Passwords
are stored only as scrypt hashes in gitignored `private/accounts.json` and are
never printed by `account list`. `audit list` inspects recent sanitized
shared-server `POST` mutations in `private/audit.jsonl`. This computer does not
ask for a password.

Scheduling is under [Capture, rules, hooks, notifications, backups and schedule](#capture-rules-hooks-notifications-backups-and-schedule).

## Factories and models

```bash
python -m stead model show
python -m stead model set --provider openai|anthropic|gemini|grok|openrouter|ollama|lmstudio|custom --name NAME \
    [--base-url URL] [--key KEY] [--key-env ENV] [--review] \
    [--input-price X --output-price Y] [--call-timeout S] [--context TOKENS] \
    [--max-tokens TOKENS] [--prompt-caching|--no-prompt-caching]
python -m stead model add PROFILE --provider P --name NAME [--base-url URL] [--key-env ENV] \
    [--input-price X --output-price Y] [--call-timeout S] [--context TOKENS] \
    [--max-tokens TOKENS] [--prompt-caching|--no-prompt-caching]
python -m stead model profiles
python -m stead model role build|draft|review|address|judge PROFILE|-
python -m stead model remove PROFILE
python -m stead model test [--prompt TEXT] [--timeout N]
python -m stead model bench [--role R] [--suite core|role|all] [--timeout S] [--history | --compare] [--json]
python -m stead model list

python -m stead factory run --factory weekly-contribution-digest [--shadow|--live] [--generate]
python -m stead factory run --factory weekly-project-status --project P [--shadow|--live] [--generate]
python -m stead factory run --factory context-maintenance [--shadow|--live] [--generate]
python -m stead factory run --factory feature-builder --contribution ID [--shadow|--live] [--generate] [--reach REACH]
python -m stead digest [--shadow|--live] [--generate]
python -m stead factory new [--name NAME] [--title "What it drafts"] [--input project|contribution|repo|none] [--template inbound-pr-triage]
python -m stead factory delete --name NAME [--force]
python -m stead factory watch [--build] [--publish] [--merge] [--workers N]
python -m stead factory defaults [--trigger on-demand|watch] [--reach observe|spec|build|ghost|shadow|draft-pr|pr] \
    [--max-builds-per-day N] [--build-minutes N] [--max-tokens-per-build N] \
    [--max-cost-per-build USD] [--max-spend-per-day USD] [--max-spend-per-month USD]
python -m stead factory stop
python -m stead factory start
python -m stead repo set ID [--trigger on-demand|watch] [--reach observe|spec|build|deliver|ghost|shadow|draft-pr|pr|merge] \
    [--path DIR] [--detect-checks] [--set KEY=VALUE ...]

python -m stead eval run [--factory F]
python -m stead eval judge --factory F --case ID [--output PATH] [--prompt-version V] [--runs N]
python -m stead eval status --factory F [--version V]
python -m stead eval replay [--factory F] [--case ID] [--live] [--mode auto|agent|single-shot] [--role ROLE] [--json]
```

`factory run` and `digest` assemble a prompt. They call a model only with
`--generate`, and only the endpoint in Settings. The draft is `output.md`.
Nothing is posted or pushed. `--live` records the run as live. It does not
raise the ceiling and it does not open a pull request. `--reach` is
feature-builder only. It cannot exceed the repo ceiling. Merge is not an
install default. See the [autonomy ladder](concepts.md#one-ladder-one-vocabulary)
for the limits and legacy values, and [Models](models.md) for configuration.

`factory new` writes `FACTORY.md`, `prompts/v1.md`, and one eval (optionally
from a starter `--template`), and indexes the prompt directly (no `stead init`
needed). `factory delete` removes a factory folder; it refuses the four shipped
factories and any run logs (the audit trail) unless `--force`. Both update only
that factory's index rows, so the runs ledger and other factories' production
prompts are preserved.

`factory stop` writes `.stead-stop`; a build and a watched run check it
between steps. `factory start` removes it. `factory defaults` also stores the
daily watched-build budget (`0` means no cap), per-build wall clock, per-build
token/USD caps, and cumulative daily/monthly USD spend caps across all roles.
`repo set --detect-checks` auto-detects a test command from `code_path`;
`repo set --set` edits any repo field, including containment, forge, and tracker settings:

| Field | Effect |
|---|---|
| `checks_isolation: docker\|vm\|podman\|devcontainer` + `checks_image` | Run checks in Docker, gVisor (`vm` + `checks_runtime: runsc`), rootless Podman, or hardened `.devcontainer/devcontainer.json` with no network |
| `worktree_setup:` / `checks_cache_volumes:` | Bootstrap dependencies in build worktrees and mount container cache volumes |
| `forge:` | Forge adapter (`github`, `gitlab`, `forgejo`, or air-gapped `local`) |
| `tracker:` / `tracker_project:` / `tracker_url:` | External issue tracker (`linear`, `jira`, or `none`) for read-only `stead sync tracker` + signed webhook ingestion; add `allow_tracker_comment: true`, `allow_tracker_transition: true`, and `tracker_state_map:` for opt-in comments and status transitions |
| `executor: cli` + `executor_preset:` / `executor_command:` | Pluggable sandboxed CLI executor (`claude-code`, `codex`, `gemini-cli`, `opencode`, `aider`, or custom template) with live NDJSON telemetry, MCP injection, and `stead steer` parity |
| `trust_checks: host` | Accept host checks for merge (explicit) |
| `require_independent_reviewer: true` | Require a reviewer model distinct from the builder model |
| `allow_test_edits: true` | Let the agent write test paths |
| `require_tests: false` | Allow a code build with criteria to finish without adding a test (default on) |
| `allow_smoke_only_tests: true` | Opt out of the `test_quality` hollow-test assertion gate |
| `slop_gate: false` | Turn off the diff-hunk anti-slop gate (default on) |
| `allow_ci_edits: true` | Let the agent write `.github/` and CI config |
| `protected_paths:` | Extra paths the agent may not write (comma list) |
| `merge_without_required_checks: true` | Merge even when the default branch requires nothing |

See [Trust](trust.md) for the full set.

## Capture, rules, hooks, notifications, backups and schedule

```bash
python -m stead capture TEXT [--title T] [--kind K]
python -m stead inbox import PATH
python -m stead inbox list [--kind decision|glossary|rule|note]
python -m stead inbox capture --title T [--body B] [--kind note|decision|glossary|rule]
python -m stead inbox triage NAME --type task|document|meeting [--project P] [--title T]
python -m stead inbox delete NAME

python -m stead improve list
python -m stead improve accept NAME
python -m stead improve edit NAME --change TEXT
python -m stead improve reject NAME [--reason R]

python -m stead slop (--contribution ID | --path FILE | --diff RANGE | --staged) [--github-annotations] [--format text|json|sarif] [--json]
python -m stead slop check (--contribution ID | --path FILE | --diff RANGE | --staged) [--github-annotations] [--format text|json|sarif] [--json]
python -m stead slop rules [--repo ID] [--json]
python -m stead slop add --id ID --pattern REGEX --message MSG [--ext .py,.js] [--advisory] [--json]
python -m stead slop remove --id ID [--json]
python -m stead test-quality [--path FILE | --contribution ID] [--format text|json|sarif] [--json]
python -m stead doctor [--fix] [--dry-run] [--drift] [--repo ID] [--format text|json|sarif] [--json]

python -m stead hooks github-action
python -m stead hooks pre-push
python -m stead hooks install --repo ID [--force]

python -m stead notify show [--json]
python -m stead notify set [--desktop on|off] [--bell on|off] [--webhook-url URL | --clear-webhook] [--webhook-kind generic|slack|discord] [--events LIST]
python -m stead notify test [--json]

python -m stead otel show [--json]
python -m stead otel set [--enable|--disable] [--endpoint URL] [--service-name NAME] [--headers-env ENV] [--include-prompts|--no-include-prompts] [--json]

python -m stead chatops show [--json]
python -m stead chatops set [--enable|--disable] [--json]

python -m stead hook set
python -m stead hook show
python -m stead hook revoke

python -m stead backup [--out PATH] [--no-private] [--encrypt] [--passphrase-env ENV] [--include-private-config] [--json]
python -m stead restore ARCHIVE [--force] [--passphrase-env ENV] [--include-private-config] [--json]

python -m stead schedule show [--project P] [--watch] [--merge]
python -m stead schedule show --interval hourly|daily [--watch] [--merge]
python -m stead schedule install [--project P] [--watch] [--merge]
python -m stead schedule install --interval hourly|daily [--watch] [--merge]
python -m stead schedule uninstall [--job all|weekly|monitor] [--json]
python -m stead schedule --uninstall [--job all|weekly|monitor] [--json]
python -m stead schedule status [--limit N] [--json]
python -m stead schedule record --job weekly|monitor (--ok|--failed) [--summary S] [--error E]

python -m stead integrations raycast [--kind capture|search|all] [--json]
python -m stead integrations bookmarklet [--origin URL] [--json]
```

`capture` drops a quick one-liner note straight into `inbox/` from any shell.
`inbox import` copies a local `.eml`, `.ics`, `.md`, `.txt`, `.vtt`, or `.srt` file into
`inbox/` (WebVTT/SRT meeting transcripts are converted to timestamped speaker Markdown).
`inbox capture` writes a note directly; `inbox list` is read-only;
`inbox triage` files a note into `context/` as a typed object; `inbox delete`
removes one. `improve` lists, edits, accepts, or rejects model-proposed
improvements (eval cases, prompt edits, or code tasks). `slop` checks diff hunks,
git diff ranges (`--diff` / `--staged`), or files, emits optional GitHub Actions
annotations (`--github-annotations`) or SARIF 2.1.0 (`--format sarif`), and manages
custom rules in `context/slop-rules.json`; `test-quality` and `doctor` also support
`--format sarif`. `context bench` evaluates golden retrieval cases in
`context/retrieval-evals.json`.

`hooks` prints a ready-to-commit GitHub Actions workflow (`github-action`),
prints a local `pre-push` git hook running Stead's deterministic gates
(`pre-push`), or installs that pre-push hook directly into a repo's checkout
(`install --repo ID`). `notify` configures and tests outbound OS desktop
notifications, terminal bell, and Slack/Discord/generic webhook alerts for
build/task/spend events. `otel` inspects or configures OpenTelemetry (`gen_ai.*`)
OTLP/HTTP span export in gitignored `stead.json` (with SSRF-validated HTTPS
endpoints, env-referenced headers, and opt-in `--include-prompts`). `chatops`
inspects HTTPS/provider readiness and enables or disables inbound ChatOps
actions (`POST /api/chatops`).

`hook set` prints a token once and `hook revoke` disables it. `POST /hook`
accepts `X-Stead-Hook`, GitHub `X-Hub-Signature-256` HMAC signatures, GitLab
`X-Gitlab-Token`, or Linear `Linear-Signature` HMAC-SHA256 (with replay protection),
captures one inbox note, ingests Linear/Jira issue updates when configured, and never
runs a factory. The hook is off until a token exists.

`backup` creates a checksum-verified zip archive containing Markdown plus an
online SQLite snapshot (`--no-private` excludes `private/`, and `--encrypt`
encrypts the archive with Scrypt + AES-256-GCM using the passphrase in
`--passphrase-env`, requiring `stead[security]`); `restore` verifies checksums
(and decrypts `.zip.enc` archives via `--passphrase-env`) before extracting
(`--force` overwrites existing files).

`schedule show` prints the Friday command for cron, launchd, systemd, or Task Scheduler.
`schedule install` registers local weekly or monitor jobs natively on Windows
(Task Scheduler), macOS (`launchd`), and Linux (`systemd --user` or user `crontab`),
and `schedule uninstall` (or `schedule --uninstall`) removes them cleanly. `integrations`
prints copy-pasteable Raycast quick-capture/search scripts and a browser Web Clipper bookmarklet.

`schedule show --interval hourly|daily` prints the shorter monitor cadence — a
read-only sync followed by `factory watch --build --publish` for enabled specs.
`schedule install --interval` registers it as its own task
(`private/run-monitor.cmd`), separate from the weekly digest job. `schedule status`
and `schedule record` inspect and record offline scheduled-job health in
`private/schedule-health.jsonl`.

## Building, reviewing, publishing, merging & MCP

```bash
python -m stead spec draft --contribution ID [--redraft] [--profile standard|micro]
python -m stead spec draft --all [--profile standard|micro]
python -m stead spec approve --contribution ID [--build [--publish] [--merge] [--resume] [--retry] \
    [--wait] [--wait-minutes N] [--repair-rounds N] [--steps N] [--max-minutes N] \
    [--max-tokens N] [--max-cost USD] [--include-proof]]
python -m stead spec acceptance --contribution ID [--path DIR] [--json]
python -m stead spec reject --contribution ID --reason TEXT [--json]
python -m stead spec split --contribution ID [--max-slices N] [--deterministic] [--dag] [--stack] [--json]
python -m stead stack status [--repo ID] [--json]
python -m stead stack restack --repo ID [--dry-run] [--json]

python -m stead build --contribution ID [--publish] [--merge] [--resume] [--retry] \
    [--wait] [--wait-minutes N] [--steps N] [--repair-rounds N] [--max-minutes N] \
    [--max-tokens N] [--max-cost USD] [--include-proof] [--steer TEXT]
python -m stead steer --contribution ID (--note TEXT [--resume] | --status) [--json]
python -m stead diff --contribution ID [--stat] [--file PATH] [--notes] [--json]
python -m stead review --contribution ID [--require-independent] [--walkthrough|--no-walkthrough] [--json]
python -m stead review-note add --contribution ID --path FILE --line N --body TEXT [--json]
python -m stead review-note list --contribution ID [--unresolved] [--json]
python -m stead review-note clear --contribution ID [--id NOTE_ID] [--json]
python -m stead address --contribution ID [--local] [--no-push] [--json]
python -m stead repair --contribution ID [--no-push] [--flaky-retries N] [--json]
python -m stead lock --contribution ID [--clear] [--force]

python -m stead factory publish --contribution ID [--include-proof]
python -m stead factory merge --contribution ID [--cleanup]
python -m stead factory comment --contribution ID [--pr-url URL]

python -m stead mcp serve [--public-only] [--allow-writes]
python -m stead mcp config --client claude-code|cursor|codex|windsurf|antigravity [--public-only] [--allow-writes] [--json]
python -m stead mcp check [--public-only] [--allow-writes] [--json]
python -m stead mcp export --target agents|skill|claude|gemini|cursor|copilot|windsurf|all [--repo ID] [--out PATH] [--check-drift] [--json]
python -m stead acp serve [--public-only] [--use-model]
python -m stead acp config [--client zed|jetbrains|neovim|generic] [--public-only] [--use-model] [--json]
python -m stead acp check [--public-only] [--json]
```

`spec draft` turns a raw issue into a buildable spec: a new
`feature-spec`-tagged contribution linked to the source issue (which is left
untouched). When the repo has a `code_path` checkout, the drafter runs a bounded
read/search research phase against the real code, sees the repo's derived data
model (SQL/Prisma/ORM schema + declared notes), and must end with a
`## Data source` section; a structurally incomplete draft is re-prompted to
complete it. It refuses to draft from the unedited sync cache stub, from a draft,
or when a draft already exists — pass `--redraft` to replace the existing draft
and clear its approval. The draft must have a `## Acceptance criteria`
checklist and a `## Plan` section, and the deterministic gates warn about a path
whose folder is not in the repo (`stead/cli.py` → "did you mean `ctx/cli.py`?"),
a named symbol that does not exist (or is in the wrong module), a fabricated
table, or a data source claimed to live in config; a `(file:line)` citation in
`## Data source` is verified against the checkout. It also warns when a build
would refuse the draft: more than 8 acceptance criteria, or a description under
25 or over 400 words. `spec approve` refuses such a spec outright, so an
approval always means the spec is ready to build.

`spec draft --all` drafts every open `stead-build`-labelled issue with no draft
yet, in one pass, and never approves: each draft still needs a person's
`spec approve`. The monitor cadence (`schedule show --interval`) runs it after
`sync github`, so the loop becomes sync → draft → approve → build.

`spec approve` records a SHA-256 of the contribution body and prints the body
being approved. A build refuses an unapproved spec, and refuses a spec whose
body changed since approval. The `author` role and the `feature-spec` /
`stead-build` tags are labels; the hash is the gate.

`factory publish` pushes the build branch and opens a pull request. The branch
must not be the default, and it must be ahead of that default. Set `code_path`
with `repo set --path` first. Spec allows a docs-only diff; Build, Deliver, and legacy `draft-pr` allow code.
This command does not merge.

`factory merge` is separate. The repo file must set `reach: deliver` or `reach: merge` explicitly. The pull
request must be open, and the checks must be green. The checks run must be
isolated (`checks_isolation: docker|podman|vm|devcontainer`) or explicitly trusted
(`trust_checks: host`), and the default branch must have required status
checks unless the repo says `merge_without_required_checks: true`. An
independent reviewer pass must approve the diff unless
`merge_without_review: true`. It does not pass `--admin`, and it does not push
the default branch. A factory run does not call it.

`factory comment` posts — or updates — a marked comment on the source issue
linking the PR. It is the only other remote write, and the most gated:
`allow_comment: true` on the repo, `kind: own` only, and the PR URL must be in
the same repo. It runs automatically after `build --publish` when enabled.
A local-only spec whose number is not a real upstream issue is skipped cleanly
(one read-only lookup first): issues and PRs share a number space, so posting
blindly would land on `pull/<N>` instead of an issue.

`build` is the model-driven implementation step. It needs a configured model, a
repo `code_path`, and a buildable, approved spec. Every build runs in its own
`git worktree`, so the user's checkout is never touched: there is no "must be on
the default branch" or "must be clean" precondition, and Stead never runs
`git clean`. The model must first write a plan, then it may list, read (a whole
file, or a line range of a long one), search, edit (replace one exact snippet),
write, delete, and run the configured checks inside the worktree. It cannot
touch `.git`, leave the repo, choose a shell command, or write a protected test
or CI path unless the repo opts in (adding a brand-new test file is allowed).
While it runs, the build prints one progress line per step to stderr and
appends it to a `.progress.log` under `factories/feature-builder/runs/`, so
a second terminal can follow it; the log moves into the run folder at the
end. Checks run with a scrubbed environment, or in a container. Because the build
runs in a fresh worktree, `checks:` must work from a clean clone — untracked
local state (a `.venv`, `node_modules`, `.env`) is absent. Failed checks are
fed back so it can repair them (`--repair-rounds`, default 2). A lock prevents
two builds on one checkout and is reclaimed when its process is gone.
`--max-minutes` bounds the build; `--max-tokens` and `--max-cost` bound spend.
Stead commits on a new `stead/<issue>-<slug>` branch and records the plan,
summary, checks mode, tests touched, characters/tokens sent, and actions under
`factories/feature-builder/runs/`. `--publish` pushes and opens a pull request
when the ceiling allows it. `--wait` polls PR checks before `--merge`, and
`--merge` runs only when the repo explicitly allows Deliver. `--resume` continues a
failed build from its existing branch (the WIP commit a failure left behind).

A spec gets one automatic build attempt per approved content hash. A build that
fails the work (a build-class failure, including a model call timeout) blocks a
re-run until the body is re-approved (a new hash) or you pass `--retry`; an
infrastructure failure (the model was unreachable or a setup/base-suite error)
does not consume the attempt. The spec
must be approved (`spec approve`) and its body unchanged since approval.

A failed build that reached the model also writes a `build-record` with outcome
`failed` and a `reason` code (protocol, gate, checks, budget, tamper, build, or
infrastructure), so the ledger has a denominator and a killed build is never
silent.

On a successful build Stead writes a versioned `build-record` document under
`context/documents/`, marks the contribution merged and closes linked tasks
when it merged, and the next feature-builder bundle for that repo reads the
prior records. The model may `propose` a decision or glossary term; that goes
to `inbox/` for a person to triage, never straight into context. `repo set`
warns when `checks:` names a runner whose config file is unprotected.

## Metrics

```bash
python -m stead metrics [--json] [--repo R] [--since YYYY-MM-DD]
python -m stead metrics mark RECORD_ID --correct true|false [--rule TEXT]
```

`metrics` reports the dogfood ledger from the `build-record` documents: builds,
merged / published / committed / failed, the hand-checked **correct** count kept
apart from the mechanical **committed** count, failure rate, merged share,
merged-after-a-human-edit, repair rounds, checks mode, time, tokens, and cost.
`--repo` limits to one repo, `--since` to records created on/after a date, and
`--json` emits the counters (including `attempts`, `build_failures`,
`infra_failures`) as machine-readable numbers.

`metrics mark` records the hand-checked rubric verdict on one build record, so an
unverified build never reads as a success. `--rule` optionally proposes an
anti-slop rule to the inbox.

## Runs, tasks, maintenance & UI settings

```bash
python -m stead run log --factory F --task REF --prompt-version V \
    [--output TEXT] [--verdict approved|rejected] [--project P] [--mode shadow|live]
python -m stead run verdict --run ID --verdict approved|rejected [--note TEXT] [--remember]
python -m stead run show ID [--json]
python -m stead run file --run ID [--title T]
python -m stead run tasks [--limit N] [--json]
python -m stead run cancel --id TASK_ID
python -m stead prompt list --factory F
python -m stead prompt promote --factory F --version V
python -m stead gc [--factory F] [--older-than DAYS] [--keep-last N] [--no-orphans] [--apply] [--json]
python -m stead settings deployment --mode single|multi
python -m stead settings rotate
python -m stead settings ui [--mode simplified|advanced]
python -m stead settings theme [--mode system|dark|light]
python -m stead settings onboarding [--dismiss|--show]
```

`run verdict` records a human `approved`/`rejected` verdict (with `--remember`
saving a rejection-memory document when rejecting with `--note`); `run show`
prints a run's metadata, prompt, bundle, and draft. `run tasks` lists persisted
background tasks and step/token/cost metrics from `state.db`; `run cancel --id
TASK_ID` signals a running background task to stop and marks it cancelled. `gc`
prunes old `factories/*/runs/` artifacts plus orphaned
`private/{local_reviews,proofs,steer}/` JSON sidecars for deleted contributions
unless `--no-orphans` is set (dry-run by default; never touches `context/`,
active sidecars, or `stead metrics`). `settings` switches deployment mode
(`single`/`multi`), rotates the shared-server bootstrap token, toggles cockpit
`simplified`/`advanced` mode, switches cockpit color theme
(`system`/`dark`/`light`), and shows or dismisses the Cockpit Getting Started
checklist (`onboarding`).

`run file` writes an approved digest or project status into
`context/documents/` as a private document. It refuses a pending or rejected
run, a run whose prompt version is not production, an empty draft, and a
feature-builder run. It never posts, pushes, or merges. Filing the same run
twice is refused.

`prompt promote` marks one version production and retires the previous one.
It refuses until every eval case has a recorded pass for that version (and
enforces a no-regression gate against the current production baseline). Judge
with `--prompt-version` first. Old prompt files are kept.

## Tests

```bash
python -m unittest discover -s tests -b
node --test tests/test_cockpit_js.mjs
```
