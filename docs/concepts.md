# Concepts

Rent the model. Keep the files.

Stead is two things in one folder, borrowed from Notion's guidebook and pushed
one step further:

1. A **context system** — projects, tasks, notes, meetings, repos, and the
   issues and pull requests you touch.
2. **Factories** — named pipelines that take an input through plan, build,
   verify, and delivery. A factory can stop at a draft, or with a model
   configured it can write the code, run the checks, and open or merge the
   pull request under a per-repo ceiling.

Nothing here is tied to one vendor. Hermes, Claude Code, Codex, Gemini CLI,
OpenCode, or a human can read the same files directly, connect over MCP 2.0
(`stead mcp`) or ACP (`stead acp`), or consume generated universal instruction
files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, Cursor, Copilot, Windsurf); the
model is rented, not required.

## Notion's model, our twist

| Notion's concept | What Stead keeps | What Stead changes |
|---|---|---|
| Context system | One organized place where people and agents read and write | It is a folder of markdown in git. SQLite is only a rebuildable index |
| Factory | A specific, repeatable, scrutinized workflow | The factory executes: `stead build` plans, edits, checks, and commits |
| Human review | A person watches consequential steps | Every code build requires an approved spec; only Deliver can merge after the merge gates pass |
| Prompt versions and evals | Test prompts before trusting them | Built in: eval cases, recorded passes, and a promote gate |
| Model choice | Intelligence is rented | Any OpenAI-compatible server, Anthropic, Google Gemini, Grok, OpenRouter, Ollama, or LM Studio; no vendor SDK |
| Governance | The work is legible | Git history, run logs, and an explicit ceiling per repo |

Two differences matter most. First, a Stead factory is not only an assembly
step; it is a pipeline that can deliver. Second, autonomy is not one global
switch. It is granted per repo, and the top rung (`deliver` or legacy `merge`) must be written on
that repo file before any run can use it.

## Files are the truth

Every object is one markdown file with a flat YAML frontmatter block. The
schema is in `CONVENTIONS.md`. If you are unsure where a note goes, put it in
`inbox/` and file it later.

`state.db` is a rebuildable index. It is gitignored. `python -m stead init`
rebuilds the Markdown index and preserves the runs ledger and prompt
promotions by default. `init --reset` recreates the database tables. Do not
treat the index as a backup.

## Public and private

| Keep private | Safe to treat as public |
|---|---|
| `context/documents/` | `context/repos/` |
| `context/meetings/` | `context/contributions/` |
| Project and task bodies, when they hold strategy | GitHub URLs, issue numbers, CI, review state |

GitHub sync only reads. It never creates an issue, comments, labels, or pushes.
Private notes are not copied into contribution files or into a digest. The
feature-builder bundle is the deliberate exception: it includes a spec's
related private documents so the build has context. That bundle stays local
and is sent only when you run a model step. See [Trust](trust.md).

A contribution body is a **public spec**. Do not put strategy there. Put that
in a document.

## One ladder, one vocabulary

Stead grants autonomy per repo with two knobs:

- **trigger**: `on-demand` (a person picks a spec) or `watch` (a scheduler may
  pick it up).
- **reach**: the ceiling for one repo.

| reach | What a run may do | Who reviews |
|---|---|---|
| `observe` (default; alias `shadow`) | Plan and build locally. No remote writes. | A person reads the result |
| `spec` | Open a documentation-only pull request; source-code changes cannot be published at this reach. | A person merges |
| `build` (alias `pr`) | Push an isolated branch and open a normal pull request | A person merges |
| `deliver` (alias `merge`) | Open a pull request and merge when the merge gates pass | The merge gates, including independent review by default |

`ghost` still limits a run to local planning and documentation without running
checks. `draft-pr` still opens a draft pull request for a person to promote and
merge.

Merge is never inherited from the install default. The lifecycle
capture → context → spec → build → deliver is the same pipeline described in
prose; it is not a second ladder. See [Trust](trust.md) for the merge gates.

## Glossary

| Term | Meaning |
|---|---|
| **object** | One markdown file with frontmatter: project, task, document, meeting, repo, contribution, actor |
| **contribution** | A cached GitHub issue or PR, or a local public spec. The build target for `feature-builder` |
| **actor** | The human or agent a write is attributed to. A label, not a permission |
| **bundle** | The deterministic context assembled for one factory run, saved as `bundle.md` |
| **run ledger** | The `runs` table plus `factories/<name>/runs/<id>/`. A rebuildable index, not the durable record |
| **write-back** | A delivered build's versioned `build-record` document, status updates, and prior records read by the next bundle |
| **spec approval** | A person approves a spec body; `spec_sha` binds it. Any edit needs re-approval |
| **cockpit** | The local browser UI. Same handlers as the CLI; remote writes need a confirmation |
| **protected path** | A test or CI path the agent may not write without a repo opt-in |

## Relations

Objects point at each other with ids, not with folder guessing.

- A task, document, or meeting has `project:`.
- A contribution has `repo:`.
- A repo created by welcome or onboard has `project:`.
- Any object can declare explicit `related:` links in frontmatter and/or inline
  `[[wikilinks]]` (or `[[target|Label]]`) in its Markdown body; both are
  indexed into the knowledge graph (`stead context graph` and Cockpit's Related
  graph panel).

Ids are stable. Renaming a note in the cockpit changes the title, not the id.

## Factories

A factory is a repeatable pipeline: plan, build, verify, deliver. Each lives
under `factories/<name>/` as a definition, versioned prompts, evals, and run
logs. `stead factory run` assembles a bundle and a prompt. With a model
configured, `stead build` plans, edits the repo checkout, runs the repo's
`checks:`, and commits on an isolated branch; `--publish` opens the pull
request and `--merge` merges when the repo explicitly allows Deliver and the
merge gates pass. An approved
digest or status can be filed with `stead run file --run ID`.

Shadow mode is the default. It drafts locally. It does not push or open a
pull request. See [Factories](factories.md).

## Several writers

Humans and agents share markdown through git, or they share one Docker
server and sign in as themselves. Each clone keeps its own `state.db`. The
container keeps one index for that server. SQLite is not being replaced.
See [Several people and agents](multi-actor.md) and [Deploy](deploy.md).

## What this is not

- Not a hosted website you sign up for. This computer is loopback-only.
  A shared server is a container you run, and each person signs in there.
- Not a model provider. A draft is a file. You choose the endpoint, or you
  hand `prompt.md` to any agent.
- Not an auto-merge bot. `stead factory merge` is an explicit command. A
  factory run does not call it. A red check is refused.
