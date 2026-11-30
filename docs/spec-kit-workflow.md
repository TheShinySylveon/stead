# Spec Kit workflow — Spec-Driven Development inside the cockpit

`feature-builder` is SPEC-DRIVEN and PLANNING-FIRST in every run: no
implementation code is written before the specification, the technical plan and
the dependency-ordered tasks are produced and reviewed. GitHub Spec Kit
(github/spec-kit, MIT) is the tool that formalizes this when present; without
it, the same phases are hand-rolled as plain markdown. Either way the discipline
is identical — `method` selects only the tooling.

## Onboarding a project

One command creates the context project, the repo record (`project:` links
them), and the constitution document. It does not post or push.

```
python -m stead onboard --title "My App" --kind own --method spec-kit \
    --path /path/to/the/code
```

`--path` must be that project's own directory, not this context repo. When
`method` is `spec-kit` and `specify` is on PATH, the command runs
`specify init --here --force --non-interactive --ignore-agent-tools` there.
If `specify` is missing, onboarding still succeeds and the constitution lives
in `context/documents/`. `--method builtin` never runs `specify`; it writes
`constitution.md` in the code directory instead. `--kind oss` records that
`.specify/` stays local and must not be pushed upstream uninvited.

The cockpit has the same form under Projects → Onboard.

The first feature is still a separate spec (issue, `feature-spec` tag,
acceptance criteria) and a shadow `feature-builder` run.

## The flow (every feature)

0. **Gate check** — a flagged spec (missing acceptance criteria / vague / large)
   is decomposed, not built.
1. **Constitution** (once per repo) — code-quality / testing / maintainability /
   dependency principles, grounded in the repo's conventions.
2. **Read + sweep + premise** — issue + all comments, duplicate/overlap sweep,
   validate the premise against current code.
3. **Specify** — the feature specification, seeded from OUR spec + acceptance
   criteria; every criterion appears; ambiguities clarified, never guessed.
4. **Plan** — technical plan (approach, data model, contracts, test strategy,
   risks) + a constitution check. No code yet.
5. **Tasks** — dependency-ordered breakdown, each criterion covered.
6. **Implement** — TDD red-green on an isolated branch (never the default).
7. **Sabotage + quality gates** — revert-and-confirm regression tests, run the
   repo's full gates.
8. **Converge** — re-assess against the spec; repeat implement->converge until
   `Converged`.
9. **Map artifacts** — tasks -> `context/tasks/`, plan + spec ->
   `context/documents/`, constitution -> repo notes; `stead init`. One context.
10. **Deliver** — `observe` / `SHADOW` (artifacts + proposed diff, zero remote writes),
    `spec` (docs-only PR), `build` (`draft-pr` / `pr`: `stead factory publish` opens a pull
    request from an isolated branch), or `deliver` (`merge`: `stead factory merge` is a separate
    command, and only when that repo says `reach: deliver` or `reach: merge` and the checks are
    green).

## Tooling (`method` on the spec)

- `spec-kit` (DEFAULT) — use the `specify` CLI to scaffold `.specify/` and run
  the phases as agent skills: `/speckit-constitution`, `/speckit-specify`,
  `/speckit-plan`, `/speckit-tasks`, `/speckit-implement`, `/speckit-converge`.
- `builtin` — the same phases, hand-rolled as `constitution.md` / `spec.md` /
  `plan.md` / `tasks.md` markdown in the target repo (no CLI).

## Install (external, optional)

```
uv tool install specify-cli      # pinned stable release; needs Python 3.11+ and uv
specify init . --integration claude --non-interactive   # or --integration copilot
```

`specify` is an external tool like `gh`: `ctx` never imports or invokes it, and
the whole system works without it (use `builtin`). `specify init` scaffolds from
bundled assets, so it needs no network.

## Own projects vs OSS repos

- **Own repo:** `specify init` directly in the repo; `.specify/` committed if
  you want the SDD trail visible.
- **OSS repo:** work in a LOCAL clone; `.specify/` stays local; contribute the
  code as a DRAFT PR to upstream under the human gate. Never impose `.specify/`
  on an upstream repo uninvited.

## Safety

SHADOW (default) = zero remote writes. Publish opens a pull request from an
isolated branch when the ceiling allows it. Merge is an explicit command, never
the install default, and it refuses a red check. Never push to the default
branch. Spec Kit's own bug-fix and idea-assessment extensions are optional and
not part of the default flow.
