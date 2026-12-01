# FACTORY: feature-builder

The **third factory**: issue → pull request under a per-repo autonomy ceiling. You author a feature spec for your own project (or an OSS
repo); a pluggable coding agent (Hermes, Claude Code, Codex — anything that
reads `prompt.md`) implements it under the discipline encoded in the prompt.

Like every factory here, feature-builder itself is **deterministic and
LLM-free**: `stead factory run --factory feature-builder --contribution ID`
only assembles a build context bundle + prompt from local files. It writes no
code, calls no LLM, uses no network, and performs **no remote writes in any
mode**. The coding happens later, outside the factory, under the autonomy
ladder below.

## Knobs

Two settings, not one ladder everyone climbs. The ceiling is per repo.

- **trigger:** `on-demand` (default) or `watch`. Watch may assemble open
  authored issues tagged `feature-spec` when a scheduler runs
  `stead factory watch`. Flagged specs and on-demand repos are skipped.
- **reach:** `observe` (default), `spec`, `build`, or `deliver`. A run may ask
  for less, never more. Deliver must be set explicitly on the repo; it cannot
  be an install default.

## Autonomy ladder

1. **Observe** (`shadow`): assemble a bundle or build and check an isolated
   local branch. No remote writes.
2. **Spec**: publish only a documentation diff. Source-code changes are refused.
3. **Build** (`pr`): publish code on an isolated branch and open a pull request.
   A person merges it.
4. **Deliver** (`merge`): merge only after the [merge gates](../../docs/trust.md)
   pass. Never bypass branch protection or push the default branch.

Legacy `ghost` limits work to a local plan and docs with no checks or publishing;
`draft-pr` publishes a draft pull request for a human to review and merge.
`stead factory publish` never merges. `stead factory merge` is separate; a
plain `factory run` never calls either command.

## Hard safety rules (every rung, every mode)

- **Never push to main / the default branch directly.** All work happens on
  an isolated feature branch cut from the default branch.
- **Never auto-merge by default.** Deliver is the explicit, gated exception.
- **Human review gate before anything consequential.** Shadow output is a
  draft; a draft PR is a request for review, not a delivery.
- **Vague or large specs are flagged for decomposition, never guessed.** The
  assembler deterministically flags specs with no `## Acceptance criteria`
  checklist (`missing-acceptance-criteria`), a thin description (`vague-spec`),
  excessive scope (`large-spec`), fabricated values (`fabricated-value`),
  unverifiable criteria (`vague-criterion`), or a plan naming no real file
  (`vague-plan`). A flagged spec gets a decomposition/clarification plan, not code.
- **Honest CI reporting.** Never claim green without checking the actual
  checks; report pending/fail truthfully.
- The factory assembly itself: no LLM, no network, no subprocess, no remote
  state changes — provably local-file-only.

## Buildable spec convention

A build target is a `contribution` with `kind: issue`, linked to a `repo`,
tagged `feature-spec` (or `stead-build`, the synced GitHub label), whose body
contains the feature description plus a `## Acceptance criteria` checklist
(`- [ ]` items) and, after it, a `## Plan` section. See CONVENTIONS.md →
"Buildable feature specs". Author it with `stead spec draft --contribution ID`
(from a synced issue) or `stead contribution add` (then edit the body), or by
hand + `stead init`.

## Spec-driven, planning-first (every run)

No implementation code is written before the specification, the technical
plan, and the dependency-ordered tasks are produced and reviewed. That is
unconditional. The spec's `method` field selects only the tooling:

- `spec-kit` (default, including when omitted) — Spec-Driven Development via
  the external, optional `specify` CLI. Phases: constitution → specify →
  plan → tasks → implement (TDD) → converge.
- `builtin` — the same phases, hand-rolled as markdown. No `specify` CLI.

Assembly never imports or invokes `specify` (optional `stead onboard` may run `specify init` when on PATH unless `--no-specify` is passed). Assembly stays deterministic,
local, and network-free for both. Full flow, install, and own-vs-OSS rules:
`docs/spec-kit-workflow.md`. Production prompt is `prompts/v2.md`.

## Trigger

- **On demand (default):**
  `python -m stead factory run --factory feature-builder --contribution <spec-id>`
  Optional `--reach` cannot exceed the repo ceiling.
- **Watch:** `python -m stead factory watch` assembles open enabled issues
  tagged `feature-spec` (or `stead-build`) whose repo `trigger` is `watch` and
  whose spec flags
  are clear. Scheduler-agnostic: any cron / Task Scheduler / Hermes job can
  invoke that command. It does not push.

## Inputs (all local files — no network at assembly time)

1. The spec contribution (`context/contributions/`): title, body, acceptance
   criteria checklist, url, number.
2. Its repo's conventions (`context/repos/`): url, default_branch,
   contributing, notes, kind (own|oss), status.
3. `related:` documents (`context/documents/`) referenced by the spec.
4. Every other cached contribution in the same repo — the local input for
   the duplicate/overlap sweep (the agent also sweeps live GitHub read-only).

## Stages

1. **Author** the spec (human): description + acceptance criteria +
   `feature-spec` tag.
2. **Assemble** (`stead factory run --factory feature-builder --contribution ID`):
   deterministic bundle + prompt + run.json + runs row; spec-quality flags
   computed. **No LLM call, no network, no remote writes.**
3. **Generate** (pluggable coding agent): reads `prompt.md`; follows the
   issue-to-PR discipline (read issue + comments → duplicate sweep → validate
   premise → criterion→test map → TDD red-green on an isolated branch →
   sabotage-test → quality gates → shadow plan/diff or draft PR → honest CI
   report).
4. **Review** (human, mandatory): plan/diff in shadow; the PR in PR modes.
   Before any merge or ready-to-merge handoff, inspect live human and bot
   feedback on the PR, fix and verify actionable findings on the current head
   or document a no-change decision agreed to by a reviewer or maintainer, and
   reply and resolve threads where possible. Green CI or a completed bot review
   does not clear findings. Hold the merge if feedback is pending, unresolved,
   or cannot be verified. See `AGENTS.md` for the full policy; merge authority
   still follows the repo's reach ceiling.
5. **Record**: `stead run log --factory feature-builder --task <spec-id>
   --prompt-version <v> --output <summary> --verdict approved|rejected`.

## Outputs

- `runs/<timestamp>-<spec-slug>/bundle.md` — deterministic build context bundle
- `runs/<timestamp>-<spec-slug>/prompt.md` — assembled prompt (the emit)
- `runs/<timestamp>-<spec-slug>/run.json` — run metadata (flags, counts, mode)
- `runs` row in state.db (verdict starts `pending`)
- After review: plan/diff (shadow) or a draft PR (draft-PR mode) + verdict

## Tools

Python 3.11+ standard library only (`python -m stead`). External open-source
tools used by the *generation* step (not by assembly): `git` (branching,
audit), `gh` or `glab` (forge operations, depending on the repo; local Git
needs neither), and optionally `specify` (Spec Kit CLI used for onboarding).
Factory assembly never invokes `specify`. No provider is hardwired; no API key is required
by this repo.

## Risk level & incremental rollout

**High-consequence factory, shadow-first, hard gates.** Unlike the digest
(draft text only), this factory's downstream output is code. That is why the
autonomy ladder is explicit and Observe is the default. Review real runs and
eval results before raising a repo’s ceiling; raising it is an explicit human
decision, not an agent’s judgment.

## Scrutiny

- Prompts are versioned (`prompts/v1.md`, ...); `stead prompt list` shows
  testing/production/retired. Promote only after evals pass (`stead prompt
  promote`); old production is retired, never deleted.
- Evals live in `evals/*.json` (loaded into state.db by `stead init`): clear
  spec → full criterion→test mapping; vague spec → needs-decomposition;
  duplicate work → surfaced, not silently rebuilt.
- Review run logs; fix **real observed failures**, not imagined ones.