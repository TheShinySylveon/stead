# CLI

Run from the repository root. Python standard library only.

```bash
python -m stead
python -m stead version
python -m stead --help
python -m stead <command> --help
```

Run the Python module from the app checkout. `--root` is the data folder,
not the location of the app. For a new local setup, [create a separate
workspace](getting-started.md#install) and pass its absolute path before the
subcommand, for example `python3 -m stead --root "$HOME/Stead Workspace" ui`.
Use that same root for other commands such as `init` and `task list`. If you
omit `--root`, the current directory is used, as before. The commands below
omit the flag for brevity.

## First run and setup

```bash
python -m stead ui [--no-browser] [--port N] [--deploy]
python -m stead welcome --title "My Project" [--url URL] [--deployment single|multi]
python -m stead init
```

`ui` opens the cockpit at **http://127.0.0.1:8765/** — port **8765** by
default, printed at startup. `--port N` changes it; `stead.json` can also
set `port`. On an empty checkout it shows Welcome. Without
`--deploy` it stays on loopback, even if `stead.json` says multi.
`--deploy` is the shared server. It refuses to start unless an account
exists, or `STEAD_ACCESS_TOKEN` is set for a server that has no accounts yet.
Prefer Docker. See [Deploy](deploy.md).

`welcome` creates one project and a repo record. It does not run Spec Kit.
`--deployment multi` prints an access token once and tells you how to start
the container. It does not open the port on this computer.

`init` rebuilds `state.db`. If there are no projects, it prints the welcome
commands.

`python -m stead doctor [--fix] [--drift]` lints the markdown store without touching it (unless `--fix` repairs mechanical frontmatter drift): broken frontmatter, missing required fields, duplicate ids, dates that are not dates, `project:` / `repo:` relations that point at nothing, and with `--drift`, dead local code paths, missing symbols, or broken supersession chains. It exits 1 when there are errors. Add `--json` for a machine-readable report.

Full project plus constitution, optional `specify init`:

```bash
python -m stead onboard --title "My App" --kind own|oss \
    [--url URL] [--path DIR] [--method spec-kit|builtin] \
    [--integration claude|copilot|gemini|codex|generic] [--no-specify]
```

See [Spec Kit](spec-kit-workflow.md).

## Tasks, repos, contributions

```bash
python -m stead task add --title T --project P [--status to-do|doing|done|blocked]
python -m stead task list [--project P] [--status S] [--sort]
python -m stead task set ID --status S

python -m stead repo add --title T [--url URL] [--kind own|oss] \
    [--status active|paused|archived]
python -m stead repo list [--kind own|oss] [--json]

python -m stead contribution add --title T --repo REPO --kind issue|pr --number N \
    [--role author|assignee|reviewer] [--state open|closed|merged] \
    [--ci pending|pass|fail|none] [--review requested|approved|changes|none] \
    [--method spec-kit|builtin]
python -m stead contribution list [--repo R] [--kind issue|pr] [--role R] \
    [--state S] [--json] [--count]
python -m stead contribution set ID [--state S] [--ci C] [--review R] \
    [--role R] [--method spec-kit|builtin]

python -m stead delete TYPE ID [--force]
```

The `list` commands read the SQLite index and are read-only. `task list --sort`
orders by title then status; `repo list --json` and `contribution list --json`
emit a machine-readable array instead of the table. `contribution list` filters
by `--repo`, `--kind`, `--role`, and `--state`; `--count` prints only the number
of matching contributions (a bare integer, or a JSON number with `--json`) and
still respects those filters. The default table output is unchanged.

`method` chooses tooling for feature-builder. It does not turn planning off.
Omitted, it is `spec-kit`.

`delete` removes one object file and its index row. Git history keeps the old
text. It covers projects, tasks, documents, meetings, repos, actors, and
contributions — deleting a contribution also removes the spec drafted from it.
A project with linked objects, or a repo with cached contributions, is refused
unless `--force`.

## Context search, bundles, publish, mounts, timeline & compaction

```bash
python -m stead context search QUERY [--repo ID] [--repos R1,R2] [--global] [--json]
python -m stead context graph ID [--depth N] [--json]
python -m stead context bundle --contribution ID [--budget CHARS] [--include-private] [--json]
python -m stead context publish --repo ID [--dir PATH]
python -m stead context mount --repo ID --path DIR [--json]
python -m stead context unmount --repo ID [--json]
python -m stead context mounts [--json]
python -m stead context timeline [--since YYYY-MM-DD] [--repo ID] [--repos R1,R2] [--kind TYPE] [--limit N] [--global] [--json]
python -m stead context compact --quarter YYYY-QN [--apply] [--include-private]
```

`context search` is read-only: when `state.db` exists, it ranks matches via
SQLite FTS5 BM25 (kept incrementally up to date on writes) and merges exact
substring matches; without `state.db` it falls back to a markdown scan. Pass
`--repos` for federated multi-repo queries and `--global` to include mounted
peer `.stead/` directories (`context mount` / `unmount` / `mounts`).
`context bundle` assembles a two-tier, character-budgeted (`--budget CHARS`), provenance- and
staleness-tagged slice (mandatory spec/repo/glossary + FTS5-ranked related docs).
`context publish` exports public specs, opted-in docs, `repo.md`, public
`glossary.md`, and repo-filtered public `history/events.jsonl` into `.stead/`
with manifest-based pruning. `context timeline` merges context objects, factory
runs, `history/events.jsonl`, and (with `--global`) mounted peer `.stead/`
events; `context compact` summarizes one quarter's events into `history/YYYY-QN.md`
(dry-run by default).

## People, status, and GitHub

```bash
python -m stead actor add --title "Ada" --kind human|agent
python -m stead actor list
python -m stead actor use actor-ada
python -m stead account add --name ada --actor actor-ada
python -m stead account list
python -m stead account reset --name ada

python -m stead status PROJECT
python -m stead sync github [--author @me] [--limit N] [--digest]
python -m stead sync github --repo OWNER/NAME [--repo ...] [--remember]
python -m stead sync github --all-repos [--remember]
python -m stead sync github --offline
python -m stead sync tracker [--repo ID] [--limit N] [--json]
python -m stead sync context [--push] [--message TEXT] [--json]
```

`sync github` is read-only. It uses `gh`. `--offline` only re-indexes files
already on disk. `--digest` assembles the digest only when the cache changed.
It still does not post. `sync tracker` performs read-only issue sync for repos
configured with `tracker: linear` or `tracker: jira` (reading credentials from
env vars `STEAD_LINEAR_API_KEY` / `STEAD_JIRA_TOKEN`, never from config).

Sync also reconciles cached state against live GitHub: a merged or closed PR
stops showing as open; a cached issue that was closed upstream is dropped from
the cache when it was never started (no draft, approval, or build record), or
marked `closed` when it was started — so a started issue stays visible and can
be deleted deliberately with `stead delete contribution ID`.

By default it caches your open PRs, review requests, and assigned issues from
every repo. `--repo OWNER/NAME` (repeatable) limits one run to those repos;
nothing outside them is written, not even a repo file. `--remember` saves that
list as the store's scope in `stead.json`, so a plain `sync github` (and the
scheduled job) stays inside it. `--all-repos` ignores the saved scope for one
run, and `--all-repos --remember` clears it.

`actor use` remembers who is writing on this computer. Later writes stamp
`actor:` when that file exists. `account add` is a shared-server sign-in for
one actor. The password is printed once and stored as a hash in gitignored
`private/accounts.json`. `account list` never prints it. This computer does
not ask for that password.

Scheduling is under [Capture and schedule](#capture-and-schedule).

## Factories and models

```bash
python -m stead model show
python -m stead model set --provider openai|anthropic|grok|openrouter|ollama|custom --name NAME [--base-url URL] [--key KEY] [--call-timeout SECONDS]
python -m stead model test [--prompt TEXT] [--timeout N]
python -m stead model list

python -m stead factory run --factory weekly-contribution-digest [--shadow|--live] [--generate]
python -m stead factory run --factory weekly-project-status --project P [--shadow|--live] [--generate]
python -m stead factory run --factory context-maintenance [--shadow|--live] [--generate]
python -m stead factory run --factory feature-builder --contribution ID [--shadow|--live] [--generate] [--reach REACH]
python -m stead digest [--generate]
python -m stead factory new --name NAME --title "What it drafts"
python -m stead factory delete --name NAME [--force]
python -m stead factory watch [--build] [--publish] [--merge] [--workers N]
python -m stead factory defaults [--trigger on-demand|watch] [--reach observe|spec|build|ghost|shadow|draft-pr|pr] \
    [--max-builds-per-day N] [--build-minutes N]
python -m stead factory stop
python -m stead factory start
python -m stead repo set ID [--trigger on-demand|watch] [--reach observe|spec|build|deliver|ghost|shadow|draft-pr|pr|merge] \
    [--path DIR] [--set KEY=VALUE ...]

python -m stead eval run [--factory F]
python -m stead eval judge --factory F --case ID [--output PATH] [--prompt-version V] [--runs N]
python -m stead eval status --factory F [--version V]
python -m stead eval replay [--factory F] [--case ID] [--json] [--live] [--role ROLE]
```

`factory run` and `digest` assemble a prompt. They call a model only with
`--generate`, and only the endpoint in Settings. The draft is `output.md`.
Nothing is posted or pushed. `--live` records the run as live. It does not
raise the ceiling and it does not open a pull request. `--reach` is
feature-builder only. It cannot exceed the repo ceiling. Merge is not an
install default. See the [autonomy ladder](concepts.md#one-ladder-one-vocabulary)
for the limits and legacy values, and [Models](models.md) for configuration.

`factory new` writes `FACTORY.md`, `prompts/v1.md`, and one eval, and indexes the
prompt directly (no `stead init` needed). A custom factory reads a project.
`factory delete` removes a factory folder; it refuses the four shipped factories
and any run logs (the audit trail) unless `--force`. Both update only that
factory's index rows, so the runs ledger and other factories' production prompts
are preserved.

`factory stop` writes `.stead-stop`; a build and a watched run check it
between steps. `factory start` removes it. `factory defaults` also stores the
daily watched-build budget (`0` means no cap) and the per-build wall clock.
`repo set --set` edits any repo field; the containment fields are:

| Field | Effect |
|---|---|
| `checks_isolation: docker` + `checks_image` | Run checks in a container with no network |
| `trust_checks: host` | Accept host checks for merge (explicit) |
| `allow_test_edits: true` | Let the agent write test paths |
| `require_tests: false` | Allow a code build with criteria to finish without adding a test (default on) |
| `slop_gate: false` | Turn off the anti-slop gate on new files (default on) |
| `allow_ci_edits: true` | Let the agent write `.github/` and CI config |
| `protected_paths:` | Extra paths the agent may not write (comma list) |
| `merge_without_required_checks: true` | Merge even when the default branch requires nothing |

See [Trust](trust.md) for the full set.

## Capture and schedule

```bash
python -m stead inbox import PATH
python -m stead inbox list [--kind decision|glossary|note]
python -m stead hook set
python -m stead hook show
python -m stead schedule show [--project P] [--watch] [--merge]
python -m stead schedule show --interval hourly|daily [--watch] [--merge]
python -m stead schedule install [--project P] [--watch] [--merge]
python -m stead schedule install --interval hourly|daily [--watch] [--merge]
```

`inbox import` copies a local `.eml`, `.ics`, `.md`, or `.txt` file into
`inbox/`. It does not write `context/`. `inbox list` is read-only: it lists
each note in `inbox/` with its file name, kind, and title, and `--kind` limits
it to one kind. A missing or empty inbox prints a clear message. Nothing is
moved, edited, or deleted. `hook set` prints a token once.
`POST /hook` with header `X-Stead-Hook` captures one inbox note and does not
run a factory. The hook is off until that token exists.

`schedule show` prints the Friday command for cron or Task Scheduler.
`schedule install` creates the current user's Windows task. It writes
`private/run-weekly.cmd` and registers that short path, because Task Scheduler
rejects a command over 261 characters. The job runs a read-only sync, a local
digest if the cache changed, a maintenance draft, and the status of
`--project` when you pass one. It does not push or merge. The generated command
changes into the Stead code folder and passes `--root "<store>"` to each
`stead` call, so the store and the code can be different folders — as they must
be for a dogfood run.

`schedule show --interval hourly|daily` prints the shorter monitor cadence — a
read-only sync followed by `factory watch --build --publish` for enabled specs.
`schedule install --interval` registers it as its own task
(`private/run-monitor.cmd`), separate from the weekly digest job. Manual-only
does not satisfy the monitor requirement; land the attempt-gate and kill fixes
before turning on an hourly task.

## Publishing and merging

```bash
python -m stead spec draft --contribution ID [--redraft]
python -m stead spec draft --all
python -m stead spec approve --contribution ID
python -m stead spec reject --contribution ID --reason TEXT
python -m stead spec split --contribution ID [--max-slices N] [--deterministic]
python -m stead factory publish --contribution ID
python -m stead factory merge --contribution ID
python -m stead factory comment --contribution ID --pr-url URL
python -m stead build --contribution ID [--publish] [--merge] [--resume] [--retry] \
    [--wait] [--steps N] [--repair-rounds N] [--max-minutes N] \
    [--max-tokens N] [--max-cost USD] [--steer TEXT]
python -m stead steer --contribution ID --note TEXT [--resume]
python -m stead review --contribution ID [--require-independent]
python -m stead review-note add --contribution ID --body TEXT [--path FILE --line N]
python -m stead address --contribution ID [--local] [--no-push] [--json]
python -m stead slop check --contribution ID|--path FILE
python -m stead slop rules [--repo ID]
python -m stead mcp [serve|config|check] [--public-only] [--allow-writes]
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
isolated (`checks_isolation: docker`) or explicitly trusted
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
    [--output TEXT] [--verdict approved|rejected]
python -m stead run file --run ID [--title T]
python -m stead run tasks [--limit N] [--json]
python -m stead run cancel --id TASK_ID
python -m stead prompt list --factory F
python -m stead prompt promote --factory F --version V
python -m stead gc [--factory F] [--older-than DAYS] [--keep-last N] [--no-orphans] [--apply]
python -m stead schedule status [--json]
python -m stead repair --contribution ID [--no-push]
python -m stead settings ui --mode simplified|advanced
python -m stead model bench [--role R] [--history | --compare] [--json]
python -m stead eval replay [--factory F] [--case ID] [--live --role R] [--json]
python -m stead spec approve --contribution ID [--build [--publish --merge --wait ...]]
python -m stead factory watch [--build] [--workers N]
python -m stead repo set ID --detect-checks
```

`run tasks` lists persisted background tasks and step/token/cost metrics from
`state.db`; `run cancel --id TASK_ID` signals a running background task to stop
and marks it cancelled. `gc` prunes old `factories/*/runs/` artifacts plus
orphaned `private/{local_reviews,proofs,steer}/` JSON sidecars for deleted
contributions unless `--no-orphans` is set (dry-run by default; never touches
`context/`, active sidecars, or `stead metrics`). `schedule status`
reports offline scheduled-job health (`private/schedule-health.jsonl`). `repair`
fetches failing CI logs via the repo's forge adapter (GitHub or GitLab) and runs
a resumable repair build.

`run file` writes an approved digest or project status into
`context/documents/` as a private document. It refuses a pending or rejected
run, a run whose prompt version is not production, an empty draft, and a
feature-builder run. It never posts, pushes, or merges. Filing the same run
twice is refused.

`prompt promote` marks one version production and retires the previous one.
It refuses until every eval case has a recorded pass for that version. Judge
with `--prompt-version` first. Old prompt files are kept.

## Tests

```bash
python -m unittest discover -s tests -b
node --test tests/test_cockpit_js.mjs
```
