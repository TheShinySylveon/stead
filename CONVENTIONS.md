# CONVENTIONS.md — Ontology & Writing Rules

The contract every human and agent follows when reading/writing this system.
Bad context is Enemy No. 1; these rules keep context good.

## Object types

| Type | Folder | Purpose | `status` values |
|---|---|---|---|
| `project` | `context/projects/` | An outcome with a beginning and end | `active`, `paused`, `done` |
| `task` | `context/tasks/` | A unit of work belonging to a project | `to-do`, `doing`, `done`, `blocked` |
| `document` | `context/documents/` | Notes, decisions, specs, research | (optional, free) |
| `meeting` | `context/meetings/` | Meeting notes / transcripts | (optional, free) |
| `repo` | `context/repos/` | A repo/project you work on — own or OSS | `active`, `paused`, `archived` |
| `contribution` | `context/contributions/` | An issue or PR you're involved with (GitHub cache) | uses `state:` instead of `status:` |
| `actor` | `context/actors/` | A human or agent that reads and writes here | `active`, `paused` |

Actors are markdown too (`context/actors/`). Several humans and agents can
share one checkout through git. SQLite stays a per-machine index. See
`docs/multi-actor.md`.

## Frontmatter schema (required)

Every object file starts with a YAML frontmatter block:

```yaml
---
id: task-first-shadow-run          # globally unique, <type>-<slug>
type: task                         # project | task | document | meeting
title: Run first shadow status draft
created: 2026-11-21                # ISO date, never changed after creation
updated: 2026-11-21                # ISO date, bump on every edit
status: to-do                      # required for project and task
project: project-shared-context-rollout   # required for task; recommended for document/meeting
---
```

Optional fields:

- `related:` — inline list of object ids, e.g. `related: [document-architecture-decisions]`
- `tags:` — inline list of free labels.
- `actor:` — id of the human or agent that last wrote the object. Optional.
  Does not change `created` or `id`.
- `source_run:` — the run id a document was filed from. Set by
  `stead run file`. Optional, and never edited by hand.

### Repo fields (`context/repos/`)

```yaml
---
id: repo-example-org-example-repo    # repo-<owner>-<name> slug
type: repo
title: EXAMPLE example-org/example-repo (not a real repo)
created: 2026-11-21
updated: 2026-11-21
status: active                       # active | paused | archived
kind: oss                            # own | oss
url: https://github.com/example-org/example-repo
default_branch: main                 # optional
contributing: https://github.com/example-org/example-repo/blob/main/CONTRIBUTING.md  # optional, url or path
notes: ...                           # optional, short scalar
project: project-shared-context-rollout  # optional; set by stead onboard
trigger: on-demand                   # optional: on-demand | watch. Default on-demand.
code_path: /path/to/the/checkout   # optional local git checkout for publish
reach: observe                       # optional ceiling: observe | spec | build | deliver.
                                     # Legacy values are accepted. deliver is never inherited.
auto_publish: false                  # optional: true lets a successful build open a PR
                                     # when reach permits it (spec is docs-only). Default false.
checks: python -m pytest -q          # optional command `stead build` runs before it commits
checks_isolation: docker             # optional: host (default) | docker | podman | vm | devcontainer
checks_image: python:3.12-slim       # required when checks_isolation is docker, podman, or vm (devcontainer reads .devcontainer/devcontainer.json)
checks_runtime: runsc                # optional OCI runtime (e.g. runsc for gVisor with vm isolation)
checks_cache_volumes: ""             # optional comma-separated container cache volumes
worktree_setup: uv sync --frozen     # optional dependency bootstrap for build worktrees
executor: builtin                    # optional: builtin (default) | cli
executor_preset: claude-code         # optional CLI preset: claude-code | codex | gemini-cli | opencode | aider
executor_command: ""                 # optional custom CLI executor command template (with {prompt_file})
forge: github                        # optional: github | gitlab | forgejo | local
tracker: none                        # optional: none | linear | jira (+ tracker_project, tracker_url)
allow_tracker_comment: false         # optional opt-in: allow `stead tracker comment` on Linear/Jira issues
allow_tracker_transition: false      # optional opt-in: transition issue status via tracker_state_map
tracker_state_map: ""                # optional JSON/mapping of Stead stages -> tracker state names
---
```

### Contribution fields (`context/contributions/`)

```yaml
---
id: contribution-example-org-example-repo-pr-101   # contribution-<repo-slug>-<kind>-<number>
type: contribution
title: "EXAMPLE: Add caching layer to the parser"
created: 2026-11-21
updated: 2026-11-21
repo: repo-example-org-example-repo  # required relation to a repo id
kind: pr                             # issue | pr
number: 101                          # GitHub issue/PR number
url: https://github.com/example-org/example-repo/pull/101
role: author                         # author | assignee | reviewer
state: open                          # open | closed | merged
ci: pass                             # pending | pass | fail | none
review: requested                    # requested | approved | changes | none
method: spec-kit                     # spec-kit (default) | builtin — tooling only
profile: standard                    # optional: standard (default) | micro (<=3 files / <=80 lines)
acceptance: ""                       # optional per-spec acceptance command (bound to spec approval hash)
depends_on: []                       # optional dependency contribution IDs (DAG readiness & spec split --dag)
base_branch: ""                      # optional stacked parent branch (set by spec split --stack, managed by stead stack)
base_slice: ""                       # optional parent slice contribution ID in a stacked spec chain
external_tracker: ""                 # optional external tracker kind for synced issues (linear | jira)
external_key: ""                     # optional external issue key (e.g. ENG-42, PROJ-101)
visibility: public                   # GitHub-derived data is always public
---
```

`stead sync github` owns the GitHub-derived fields (`title`, `url`, `state`, `ci`,
`review`, `updated`); your edits to `role`, `method`, `tags`, `related`,
`created`, and the body are preserved across syncs. A missing `method` is filled
with `spec-kit`; sync never overrides a value you set.

### Buildable feature specs (`feature-builder` factory)

A contribution doubles as a **buildable feature spec** — the input to the
`feature-builder` factory (issue → PR autonomous build) — when ALL of:

- `kind: issue`, linked to a `repo`
- `tags:` includes `feature-spec` or `stead-build` (marks it as an enabled
  build target; the `author` role is a label, not a gate)
- the body contains a feature description followed by a `## Acceptance
  criteria` section with a `- [ ]` checklist — one concrete, testable
  criterion per item — and, after it, a `## Plan` section

```markdown
---
id: contribution-example-org-example-repo-issue-201
type: contribution
title: "EXAMPLE: Add --json output to the list command"
created: 2026-11-21
updated: 2026-11-21
repo: repo-example-org-example-repo
kind: issue
number: 201
url: https://github.com/example-org/example-repo/issues/201
role: author
state: open
ci: none
review: none
visibility: public
tags: [example, seed, feature-spec]
---

# EXAMPLE: Add --json output to the list command

Description of the feature: what, why, scope, constraints. Keep it
substantive (a one-line wish gets flagged, not built).

## Acceptance criteria

- [ ] `list --json` prints a single valid JSON array to stdout
- [ ] Each object contains id, title, and status fields
- [ ] Without the flag, output is unchanged and existing tests pass
```

Author it with `stead contribution add --kind issue --role author ...` then edit
the body (add the description + checklist + `feature-spec` tag), or write the
file by hand and run `stead init`. Optional: `related: [document-...]` links
design notes into the build bundle. Optional: `--method spec-kit|builtin`
(default `spec-kit`).

#### Tooling (`method`) — planning is unconditional

Every `feature-builder` run is **spec-driven and planning-first**. No
implementation is written before a specification, a technical plan, and
dependency-ordered tasks exist and have been reviewed. That discipline does
not depend on `method`. `method` selects only the *tooling*:

- `spec-kit` (**default**, including when the field is omitted) — Spec-Driven
  Development via the external, optional `specify` CLI (GitHub Spec Kit).
  Phases: constitution → specify → plan → tasks → implement (TDD) → converge.
- `builtin` — the same phases, hand-rolled as `constitution.md` / `spec.md` /
  `plan.md` / `tasks.md`. No `specify` CLI.

Factory assembly never imports or invokes `specify` (`stead onboard` may run
`specify init` unless `--no-specify` is passed). Set or change it with
`stead contribution add --method ...` or `stead contribution set ID --method ...`.
Full flow, install, and own-vs-OSS rules: `docs/spec-kit-workflow.md`.
EXAMPLE seed issue 202 sets `method: spec-kit`; issue 201 omits the field and
still resolves to `spec-kit`. Production prompt is `prompts/v2.md` (`stead init`
seeds the highest version; switch with `stead prompt promote`).

The assembler applies **deterministic quality flags** (no LLM):
`missing-acceptance-criteria` (no checklist), `vague-spec` (description under
25 words), `large-spec` (over 8 criteria or 400 description words),
`fabricated-value`, `vague-criterion`, and `vague-plan`. Any flag
means **NEEDS DECOMPOSITION** — an agent must produce a decomposition /
clarification plan, never guess and build.

Preview the build bundle (local assembly only, no remote writes):

```bash
python -m stead factory run --factory feature-builder \
    --contribution contribution-example-org-example-repo-issue-201 --shadow
```

Safety is governed by the [autonomy ladder](docs/concepts.md#one-ladder-one-vocabulary).
Never push to the default branch; never auto-merge by default.

### Supported YAML subset

The stdlib parser (`ctx/frontmatter.py`) intentionally supports only:

- `key: value` scalars (strings; quotes optional, dates stay strings)
- inline lists: `key: [a, b, c]`
- block lists: `key:` followed by `- item` lines
- `#` comments and blank lines

No nested maps, no anchors, no multiline scalars. Keep frontmatter flat — this
is a feature, not a limitation: any tool can parse it.

## Relations

- A task/document/meeting points at its project with `project: <project-id>`.
- A contribution points at its repo with `repo: <repo-id>`.
- Relations reference **ids**, never filenames or titles.
- One primary project per object. Cross-links go in `related:` or as inline
  Obsidian `[[wikilinks]]` (`[[object-id]]` or `[[object-id|alias]]`), which
  are extracted alongside `related:` into the `relations` table.
- Every object has exactly one logical home. Unclassified capture goes to
  `inbox/` and must be triaged (filed into `context/` with full frontmatter),
  not left to rot.

## Public / private split (locked rule)

- **Public:** everything GitHub-derived — `context/repos/` metadata and
  `context/contributions/` (always `visibility: public`). These files mirror
  public GitHub state and may appear in digests shared with others.
- **Private:** your notes, strategy, and decisions — `context/documents/`,
  `context/meetings/`, project/task bodies. Never copy private strategy into a
  contribution file or a digest draft.
- The digest factory reads only the public layer; private context stays local.

## GitHub sync (read-only, offline-capable)

- `python -m stead sync github [--author @me] [--limit N]` shells out to the
  open-source `gh` CLI (stdlib `subprocess`) and caches your open PRs (author),
  review-requested PRs, and assigned issues as contribution markdown files.
- **READ-ONLY:** only `gh search`, `gh pr view`, `gh api user` (GET). The system
  never creates issues/PRs/comments/labels and never pushes. No remote writes.
- Sync is explicit/on-demand. `--offline` skips the network entirely and just
  re-indexes the cached files. `stead init` also rebuilds the index from files
  without gh — the cache is fully offline-capable.
- `gh` missing or not authenticated → clear error message; use `--offline`.
- Seed data marked `EXAMPLE` in title/tags is demonstrative, not real.

## Naming

- Filename: `<slug>.md` where slug is lowercase kebab-case, e.g.
  `context/tasks/first-shadow-run.md`.
- `id` = `<type>-<slug>` (the filename stem prefixed by the type).
- Meeting slugs start with the date: `2026-11-21-kickoff.md`.
- Never rename an `id` after creation (relations would break); change `title`
  instead.

## Body

After frontmatter: a `# Title` heading, then free Markdown. Keep bodies
factual and concise; agents read these verbatim into context bundles.

## How agents write safely

1. Read this file and `AGENTS.md` before writing anything.
2. Prefer the CLI: `python -m stead task add|set`, `repo add|list`,
   `contribution add|list|set` keep markdown and the SQLite index in sync and
   enforce the schema.
3. Creating documents/meetings/projects/repos/contributions by hand is fine —
   use the exact schema above, then run `python -m stead init` to re-index.
4. Bump `updated:` on every edit. Never edit `created:` or `id:`.
5. Do not edit `PLAN.md` (human-owned). Do not delete or rewrite files under
   `factories/*/runs/` (append-only audit trail).
6. Commit with git after meaningful changes; write descriptive messages.

## Operational state (SQLite)

`state.db` is a **rebuildable index**, never the source of truth:

- `tasks`, `repos`, `contributions` — mirror of `context/` frontmatter (rebuilt by `stead init`; contributions upserted by `stead sync github|gitlab|tracker`)
- `objects`, `objects_fts` — unified object mirror and SQLite FTS5 full-text search index (incrementally updated on writes; rebuilt by `stead init`)
- `relations` — cross-repo relation graph table (`project`, `repo`, `related`, and inline `[[wikilinks]]`; queried by `stead context graph`, rebuilt by `stead init`)
- `object_embeddings`, `object_embedding_chunks` — optional hybrid GraphRAG vector index (`stead embeddings index`), storing heading-chunked IEEE 754 `float32` BLOBs (accelerated with `sqlite-vec` when `stead[rag]` is installed)
- `prompt_versions` — testing / production / retired per factory
- `runs` — one row per factory run or manually logged run
- `evals` — loaded from `factories/*/evals/*.json`
- `background_tasks` — persisted long-running build/draft/review/bench task progress & metrics
- `sessions` — shared-server persisted session digests (SHA-256 only, `--deploy` mode)

Knowledge lives in files; if `state.db` is lost, `stead init` restores the markdown index.
