# Factories

A factory is a repeatable pipeline: plan, build, verify, and deliver. That is
the deliberate divergence from Notion's advisory model: the factory executes,
and the per-repo reach decides how far. Each one lives in `factories/<name>/`:

- `FACTORY.md` — what it is, what it may do, and what it must not do.
- `prompts/vN.md` — versioned instructions. On a fresh index, `stead init`
  seeds the highest version as production. On an existing index, it preserves
  promotions and seeds new versions as testing. Switch with `stead prompt promote`,
  and pull newly shipped prompts/evals safely into an existing workspace with
  `stead upgrade` (or `stead init --update-factories`).
- `evals/*.json` — cases and pass criteria. `stead eval run` checks that the
  files are well-formed. `stead eval judge` can judge one draft repeatedly and
  keeps each verdict locally. `stead eval status` shows pass rates by prompt
  version. `stead prompt promote` enforces a no-regression gate against the
  current production baseline (falling back to requiring passing evidence with
  no recorded failures when no baseline exists) and records each comparison.
- `runs/` — one directory per assembly. Gitignored. Keep these local logs if
  you need the run’s audit trail.

The eval gate is a guardrail, not a proof. A separate judge and repeated runs
make the evidence easier to interpret, but verdicts can still vary. For
feature-builder, `stead eval replay` replays code-pipeline fixtures;
`stead eval replay --live` runs them against the configured model. See
[evals in the CLI reference](cli.md#factories-and-models).

## What a run actually does

`python -m stead factory run` reads local files and writes three things:

- `bundle.md` — the context the workflow is allowed to see.
- `prompt.md` — the production prompt plus that bundle.
- `run.json` — counts, mode, and flags.

That step calls no model and uses no network. Add `--generate` and Stead
sends `prompt.md` to the model you configured, then writes `output.md`.
The draft is not executed, posted, or pushed. See [Models](models.md).

You, or any agent, can still read `prompt.md` and record a verdict:

```bash
python -m stead run log --factory F --task REF --prompt-version vN \
    --output "what happened" --verdict approved
```

The cockpit can assemble the same shadow run and approve or reject it.

## The four factories

### weekly-contribution-digest

A weekly picture of pull requests in flight, reviews waiting on you, claimed
issues, and CI, across the repos in the local cache.

```bash
python -m stead sync github --limit 30
python -m stead digest
```

It drafts. It never posts to GitHub.

### weekly-project-status

A status draft for one of your projects, from its tasks, documents, and
meetings.

```bash
python -m stead factory run --factory weekly-project-status \
    --project project-id --shadow
```

### feature-builder

Turns an enabled feature spec into a build bundle. The spec is a
contribution with `kind: issue`, tagged `feature-spec` (or `stead-build`, the
synced GitHub label), and a `## Acceptance criteria` checklist. A person must
also approve the body with `stead spec approve`; the approval is a hash, so any
edit needs re-approval. The bundle marks everything that is not the approved
spec as untrusted, and includes prior `build-record` documents for the repo.

```bash
python -m stead factory run --factory feature-builder \
    --contribution contribution-id --shadow
```

Every run is planning-first. A thin, vague, or oversized spec is flagged for
decomposition instead of being built: split large specs into dependency-ordered
vertical slices with `python -m stead spec split` (add `--dag --stack` to fan
out a dependency DAG of stacked PR slices, then inspect or topologically rebase
local build branches with `python -m stead stack status` and
`python -m stead stack restack`), or opt small ≤3-file / ≤80-line changes into
`--profile micro`. Rejected specs can record their approach as a private
dead-end memory via `stead spec reject` so later drafts avoid repeating it.
`method` on the spec is `spec-kit` or `builtin`. Both plan before code. Only
the tooling changes. See [Spec Kit](spec-kit-workflow.md).

**Build** (on the Repos spec, or `stead build --contribution ID`) goes one step
further. With a model configured it asks for a plan first, bootstraps the
worktree if `worktree_setup:` is configured (and mounts optional
`checks_cache_volumes` under `checks_isolation: docker | podman | vm | devcontainer`),
gives the builder a multi-language Repo Map (stdlib `ast` + structural
extractors, upgrading automatically when `stead[code]` tree-sitter is
installed) plus optional stdio LSP diagnostics (`pyright-langserver`,
`typescript-language-server`, `gopls`, `rust-analyzer` when present on `PATH`),
lets the model list, read, search (including batched read-only turns of up to 6
actions), edit, patch (with whitespace-resilient fallback), write, and delete
files inside the repo's `code_path`, runs the hollow-test assertion gate
(`test_quality`), diff-hunk anti-slop gate (`slop`), repo `checks:` command,
and optional per-spec `acceptance:` command, feeds failures back for repair,
commits on an isolated branch, and stops.

Alternatively, repos can delegate implementation to an equal-priority streaming
CLI executor (`executor: cli` with presets `claude-code`, `codex`, `gemini-cli`,
`opencode`, or `aider`), which streams live progress, injects temporary Stead
MCP config automatically when enabled, and honors queued mid-build guidance.
While any build is running or paused, an operator can queue mid-build guidance
with `stead steer`. Before publishing, you can inspect the branch diff with
`stead diff`, attach local pre-PR notes (`stead review-note add`), fix them
locally (`stead address --local`), and run an independent review walkthrough
(`stead review`). `--publish` opens the pull request (add `--include-proof` on
`kind: own` repos to attach DLP-scrubbed acceptance proof and walkthrough);
`--wait` waits for its checks; `--merge` requires explicit Deliver reach and
passing merge gates. `--resume` continues a failed build, and `stead repair`
fetches failing CI logs (with local flaky-test retries before spending tokens)
to repair a red PR. The model never chooses a shell command, cannot touch
`.git`, cannot leave the checkout, and cannot write protected test or CI paths
unless the repo opts in. It may `propose` a decision or glossary term to the
inbox. Each build records its plan and summary under
`factories/feature-builder/runs/`, and writes a versioned `build-record`
document under `context/documents/`. On merge it marks the contribution merged
and closes linked tasks; the next bundle reads the prior records.

If CI hasn't registered checks on a new PR yet, **Wait for checks** (CLI:
`--wait`) treats that as pending, not as a passing or failing check. If the
wait times out or detects a failure after publishing, Stead keeps the PR and
its build record. Follow the PR link and check the status on GitHub;
don't rebuild or republish just to see whether CI has finished.

**Stop** (`stead factory stop`) does not interrupt a model request or check
already running. The builder checks the stop file when that operation returns
and before publishing. If a push has already started, check GitHub for the
existing branch or PR before retrying. Use `stead factory start` (or **Start**
in the cockpit) to lift the stop for future builds.

### context-maintenance

A triage note for one checkout: inbox notes waiting, relations that point at a
missing object, objects unchanged for over 30 days, and titles that appear
twice. The draft recommends; it never edits, merges, or deletes.

```bash
python -m stead factory run --factory context-maintenance --shadow
```

## Shadow and the ceiling

Previewing a bundle in the cockpit or using `factory run` on the CLI is local
assembly. **Draft with model** (CLI: `--generate`) writes `output.md` in that
same directory. Neither action builds or publishes. The separate Build and
Publish actions are limited by the repo’s autonomy ceiling.

feature-builder has two knobs, set per repo. The install default cannot be
merge.

| Knob | Values | Default |
|---|---|---|
| trigger | `on-demand`, `watch` | on-demand |
| reach | `observe`, `spec`, `build`, `deliver` (plus legacy values) | observe |

A run may ask for less than the repo ceiling. It may not ask for more.
See the [autonomy ladder](concepts.md#one-ladder-one-vocabulary). An Observe
run (legacy `shadow`) can build locally. A Spec run can publish documentation
only. Legacy `ghost` can produce only a local plan and documentation without
checks or publishing; `draft-pr` publishes a draft rather than a normal PR.
`context-maintenance` drafts a triage note from the inbox, broken relations,
objects older than 30 days, and titles that appear twice. Assembly does not
edit those files.

```bash
python -m stead factory run --factory context-maintenance --shadow
python -m stead factory new --name NAME --title "What it drafts" [--input project|repo|workspace] [--template NAME]
python -m stead factory delete --name NAME [--force]
```

`factory new` scaffolds a custom factory (either blank or from a starter
`--template`, reading a project, repo, or workspace); the cockpit's guided form
does the same and shows the result and next step. `factory delete` removes a factory folder. It refuses the
four shipped factories and any factory with run logs (the audit trail) unless
`--force`. Creating or deleting a factory updates only that factory's index
rows — it does not rebuild the database, so the runs ledger and other factories'
production prompts are preserved.

`stead factory watch` assembles open enabled `feature-spec`/`stead-build` issues
on repos set to watch, and skips flagged specs. With `--build` it also runs the
model build on each one; `--publish` opens the pull request and `--merge` merges
when the repo explicitly allows Deliver and the merge gates pass. A spec whose
branch already exists is skipped.

`stead factory publish` pushes an isolated branch and opens a pull request
at Spec (docs-only diff), Build, Deliver, or legacy `draft-pr`. The branch
must not be the default. Set the repo `code_path` first. Publish does not merge.

`stead factory merge` is a separate command. The repo file must explicitly
allow Deliver (`reach: deliver` or `reach: merge`). The merge gates must pass.
The command does not bypass branch protection or push the default branch. A factory run does not
call it. See
[feature-builder/FACTORY.md](../factories/feature-builder/FACTORY.md).

## Scheduling

`stead schedule` wires the weekly and monitor local jobs natively on
**Windows** (Task Scheduler), **macOS** (`launchd`), and **Linux**
(`systemd --user`, or print a `cron` line with `schedule show`). It is still
just the CLI, so any scheduler can run it.

```bash
python -m stead schedule show                 # print the command and cron/task line
python -m stead schedule show --project P     # add a status draft
python -m stead schedule install              # Windows Task Scheduler, macOS launchd, or Linux systemd --user
python -m stead schedule uninstall            # remove installed weekly/monitor jobs
```

The job runs a read-only GitHub sync, the digest only if the cache changed, the
maintenance draft, and the status of `--project` when you pass one. With
`--watch` it also builds and publishes watched specs; add `--merge` to merge
those a repo allows. Nothing is posted, pushed, or merged outside that reach.

For any other scheduler, use the same shape:

```bash
python -m stead sync github --limit 30 --digest
python -m stead factory run --factory context-maintenance --shadow
```
