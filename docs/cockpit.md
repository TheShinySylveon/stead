# Cockpit

The cockpit is a browser page served by Stead. The command is `stead`.

```bash
python -m stead ui
python -m stead ui --no-browser --port 8765
```

The cockpit lives at **http://127.0.0.1:8765/** by default. `stead ui` prints
the URL at startup. Change the port with `--port N`, or a `port` field in
gitignored `stead.json`.

On this computer the server refuses any address except loopback
(`127.0.0.1`, `localhost`, `::1`). A shared server is the Docker image, or
`stead ui --deploy`. It starts if a person account exists, or if
`STEAD_ACCESS_TOKEN` is set and no account exists yet. See [Deploy](deploy.md).

The page has no external fonts or scripts. It works offline and serves a Web App Manifest (`/manifest.webmanifest`) for installable offline PWA use — linked dynamically by Cockpit JS on boot so the rendered HTML contains zero external `<link href=` tags.

Each section has a `#hash` route (for example `#repos`, `#tasks`, or `#wiki/<repo>/<page>`), so the back
button, browser history, and shared URLs land on the right view or wiki page.

### Simplified vs. Advanced view

By default the cockpit opens in **Simplified** mode, showing the 5 core workflow
views (**Pipeline & Repos**, **Wiki**, **Inbox**, **Factories**, **Settings**).
Click **All views (Advanced)** at the bottom of the sidebar (or run
`stead settings ui --mode advanced`) to show all 10 views (adding **Home**,
**Tasks**, **Projects**, **Library**, and **Improvements**).

### Color theme (`system`, `dark`, `light`)

The cockpit supports **System** (follows your browser's `prefers-color-scheme`),
**Dark**, and **Light** themes. Switch themes from the cockpit theme selector
(or via `stead settings theme --mode system|dark|light`); the choice is saved in
`stead.json` and mirrored across browser sessions.

### Command Palette (`Ctrl+K`), Quick Capture (`n`), and keyboard chords

- **Command Palette (`Ctrl+K`)**: Press `Ctrl+K` (or click **Jump**) to search
  views (with descriptive summaries), quick actions (*Sync Markdown wiki*,
  *Toggle color theme*, *Switch to Simplified/Advanced view*, *Quick capture*),
  and objects with ranked/fuzzy matching and debounced full-text FTS5 body
  search (`/api/search`). In Simplified mode, hidden views are filtered out
  automatically.
- **Quick Capture (`n`)**: Press `n` (or click **`+ Capture`** in the top bar)
  from any view to drop a note straight into `inbox/` with a `Kind` selector
  (`Note`, `Decision`, `Glossary`, `Rule`), or switch Destination to `Task` /
  `Document` (which dynamically swaps `Kind` for `Project`), matching
  `stead capture --kind` and `stead inbox capture --kind`. Press `Ctrl+Enter`
  to submit from either Quick Capture or the Inbox form.
- **Navigation chords & help (`g`, `?`)**: Use Linear-style `g` navigation
  chords (`g h` Home, `g p` Pipeline & Repos, `g w` Wiki, `g i` Inbox,
  `g t` Tasks, `g f` Factories, `g s` Settings), press `/` to focus search, or
  press `?` to open the keyboard shortcut modal.

Writes go through the same rules as the CLI. Markdown stays the source of
truth. The page calls a model only through explicitly selected model actions, such as
**Draft with model**, **Build**, model tests or benchmarks, and review. Cockpit builds, drafts, reviews, repairs,
and watched builds run in the background with live SSE progress (`Last-Event-ID`
reconnect with backoff, falling back to polling), persist recent progress lines
in `state.db`, and appear under **Factories → Background jobs** with per-task
**Cancel** controls. Publish, merge, and issue comments are explicit,
confirmation-gated steps (and refused on a shared server).

## First visit

If `context/projects/` is empty, you get a 3-step Welcome screen instead of the
normal navigation: (1) create your first workspace (title, optional URL, local
or shared server) — or expand **Already have a Stead workspace?** in local mode
to open an existing Stead workspace folder (1-click recent workspaces or path,
live-switching the running cockpit via `POST /api/workspace/open`) or upload and
restore a Stead backup `.zip` archive (`POST /api/restore/upload`) — followed by
optional shortcuts to (2) link a local repo & auto-detect checks/import existing
docs or (3) configure an agent or model profile. See [First run](first-run.md).

## Pages

| Page | What you can do |
|---|---|
| Home | What needs you, projects, recent factory runs, and the Global timeline (with `Global (.stead/ mounts)` toggle and JSON export). Open a run to read its draft, prompt, and bundle. Approve or reject, with a review note that is kept apart from the draft. File an approved digest or status as a document. |
| Tasks | Add a task, drag it between status columns or change its status with the card controls, and export the task list as JSON. The title opens the note. |
| Projects | Onboard a later project (repo + constitution, optional Spec Kit). Or add a project with no repo. Change a project's status. |
| Library | Add and edit documents and meetings, filter by clickable `#tag` chips, and rename them without changing the id. |
| Pipeline & Repos | Add a repo. Clickable Trust Strip telemetry pills (**Open specs**, **Needs you**, **Model spend**) jump directly to the Pipeline, Attention queue, or Factory spend settings. Sync GitHub or configured Linear/Jira trackers read-only (`Sync Tracker`), or re-index offline. Open linked repos directly in `VS Code`, `Cursor`, or `Zed` (`zed://`). Configure repo settings in a deduplicated drawer with native switch toggles and 4 collapsible sections (*Checks & sandbox*, *Build executor & LSP*, *Issue tracker*, *Write & merge guardrails*). Add a local issue or feature spec (`standard` or `micro` profile), split large specs into `depends_on` slices (including `--dag` and `--stack` stacked PR flows with `Stack status` / `Restack` via `/api/stack` & `stead stack status|restack`), open the interactive **Context Bundle Inspector** drawer (`8k`/`12k`/`24k`/`50k` presets, private-doc toggle, `<progress>` utilization meter, Tier chips, rendered + raw Markdown), inspect branch diffs in Unified or Side-by-side (Split) view with walkthrough-linked file jumps, **Collapse viewed** / **Expand all**, and local pre-PR review notes, queue live mid-build steering notes with **Steering read receipts** (`Steer queued` → `Steer applied`, matching `stead steer --status`), monitor live `<progress>` token/cost/step burn meters on running cards, and run `Review` walkthroughs with proof-of-work. On a shared server, trigger, reach, code_path, and the checks/protected-path/tracker fields are read-only. |
| Wiki | A Confluence-style space per repo and project, backed by auto-updating Obsidian-compatible Markdown wiki pages under `context/wiki/<slug>/` (plus `context/wiki/Home.md`). Adding a project generates `Home.md` and `Overview.md` immediately; onboarding or linking an existing repo automatically imports its existing `wiki/`, `docs/`, `ARCHITECTURE.md`, and `GLOSSARY.md` (opt-out via `--no-import-docs`), and **Create or import an existing wiki** (`stead wiki create` / `stead wiki import`) imports any external Markdown wiki or Obsidian folder with conflict protection. `Architecture.md` (via repo map), `Specs.md`, `Decisions.md`, `Glossary.md`, `Tasks.md`, `Documents.md`, and `History.md` appear and refresh automatically as items become relevant while preserving human notes outside `<!-- stead:wiki:start/end -->` markers. Uses a compact primary toolbar (**Sync wiki**, **Open in Obsidian** deep-link, **Focus**, anchored **More ▾** action popover, **Change repo**), collapsible mobile page tree (`<= 960px`), **Auto-sync** toggle, optional external **Obsidian vault mirror** (`Stead Wiki/`), opt-in **Enrich with model** (`Narrative.md`), Arrange (reorder/pin), Request a change, and wiki search (`Global (.stead/ mounts)`). |
| Inbox | Drop a note with a `Kind` selector (`Note`, `Decision`, `Glossary`, `Rule` — or press `n` / `+ Capture` anywhere and submit with `Ctrl+Enter`), or use the top-mounted **Import a file** dropzone for local `.eml`, `.ics`, `.md`, `.txt`, `.vtt`, or `.srt` files (meeting transcripts convert automatically to timestamped speaker Markdown). File items as documents, meetings, or tasks (remembering your last-used triage project), or delete them. |
| Factories | What a factory is and what each one reads, in plain language. Assemble a shadow run; check Draft with model to write `output.md`. Watch now assembles; Watch and build plans, edits, checks, and commits locally. Guided New factory (a custom factory reads a project). Delete a factory (shipped factories and run logs need force). Check evals shows pass rates for the selected prompt version; set Runs beside a case before clicking Judge. Promote prompt uses that version’s recorded evidence. feature-builder's Draft → Approve → Build → Publish lives on Repos. A shared server refuses any build. |
| Improvements | Review, edit, accept, or reject proposed changes to evals, prompts, and code tasks. |
| Settings | **Workspace & onboarding** (default workspace root, recent workspaces, and optional capability pack readiness for `stead[rag]`/`[code]`/`[security]`/`[live]`), **Server & People** (accounts, roles `viewer`/`editor`/`admin`, enable/disable/delete, per-repo ACLs, self-service password change, active SQLite sessions list & revoke/revoke-all, and admin-only mutation audit log), **Notifications** (OS desktop, terminal bell, SSRF-guarded HTTPS webhooks), **OpenTelemetry (`gen_ai.*` OTLP/HTTP)** export configuration (`/api/otel`, `/api/otel/config`, `stead otel`), **ChatOps** enable/disable toggle & HTTPS/provider readiness (`/api/chatops/status`, `/api/chatops/config`, `stead chatops`), **Semantic search (optional embeddings)**, **CI & Git Hooks** (GitHub Actions workflow snippet and `pre-push` hook installer), **Desktop Quick-Capture** integrations (Raycast capture/search scripts and Web Clipper bookmarklet), **Workspace backup & restore** (verified SHA-256 zip and AES-256-GCM encrypted backups, archive listing, and local restore via `/api/backup`, `/api/restore`, or `stead backup`/`stead restore`), Theme (`system`/`dark`/`light`) and view mode (`simplified`/`advanced`), IDE & MCP Server config generator, self-test, and repo write/drift export (`/api/mcp/export`), Models (named profiles, role bindings, bench, call timeout), install factory defaults (build minutes & spend caps), build kill switch, build ledger metrics, weekly/monitor schedules, Doctor (with drift check, SARIF 2.1.0 export & safe fixes), Context git sync, External `.stead/` Mounts, custom anti-slop rules (plus repo git-diff/staged checks & SARIF 2.1.0 export across slop, test-quality, and doctor), GC (with orphaned private sidecar sweep), quarterly compaction, and bundled factory upgrades. |

Opening a project, task, document, or meeting shows the note, reader actions
(**Copy .md**, **Download .md**, **Print / PDF**), clickable inline
`[[wikilinks]]`, a **Write / Split / Preview** Markdown editor, and a
**Related graph** panel traversing incoming and outgoing cross-repo relations
with an interactive inline SVG Knowledge Graph node-link diagram. Pipeline specs
with `depends_on` links render a topological Bézier SVG DAG with clickable nodes.
Saving updates the body and the `updated` date, and uses optimistic concurrency
(`expected_updated` / `409 Conflict`) so concurrent edits in another tab or by
another user do not silently overwrite each other. It does not change `created`
or `id`. Escape closes the reader. A project also shows a rollup: task counts,
linked documents and meetings, and its recent runs.

Every project, task, document, meeting, repo, actor, and contribution can be
deleted from the reader. Git history keeps the old text. A project with linked
objects, or a repo with cached contributions, asks before forcing. Deleting a
contribution also removes the spec drafted from it.

"Needs you" lists one row per object. An object with two reasons shows two
chips, and counts once.

A contribution expands inline as a **public spec**. The file can be shared;
private notes belong in Library. Expanding a card on the Repos tab shows the
spec, the current stage, and the next action — Draft, Approve, Build, or
Publish — all in one pane. **Approve** records a hash of the current body; any
later edit needs re-approval. **Build options** (minutes / tokens / USD / reach)
bound the build; an explicit `0` turns the token or cost limit off. **Bundle** opens the interactive **Context Bundle Inspector** drawer (`8k`/`12k`/`24k`/`50k` presets, private-doc toggle, `<progress>` utilization meter, Tier chips, Copy bundle, and rendered + raw Markdown),
**Diff** opens a collapsible, refreshable branch diff explorer with full
**Unified** and **Side-by-side (Split)** parity — syntax highlighting in both
views, intra-line `<mark>` word diffs, inline `+` local pre-PR review notes in
both views, per-file **Viewed** checkboxes, **Collapse viewed** / **Expand all**,
and `VS Code` / `Cursor` / `Zed` (`zed://`) deep-links — and **Review** runs the
independent reviewer (once a branch exists) with clickable walkthrough file chips
that jump directly to the matching diff group. Active Pipeline cards show an
inline **Cancel** button, a live `<progress>` token/cost/step burn meter, and
auto-reattach to live SSE progress streams across page reloads. Secondary
**Settings** panels are grouped into collapsible disclosure cards with live
status badges so primary configuration stays scannable. Builds, drafts, and
reviews stream their progress into an inline log. On a shared server, approval,
the author role, and authoring a spec with acceptance criteria are read-only.

## GitHub sync

Repos → Sync GitHub runs `gh` read-only and refreshes the local cache.
Re-index offline does the same with no network. Neither button creates a
remote issue or pull request.

Sync also reconciles cached state: a merged or closed PR stops showing as open,
and a cached issue closed upstream is dropped when it was never started (no
draft, approval, or build record) or marked closed when it was — so started
issues stay visible and can be deleted from their reader.

## Factory runs

Preview bundle (assemble shadow) writes `bundle.md`, `prompt.md`, and `run.json`
under `factories/<name>/runs/`. Those directories are gitignored. Hand
`prompt.md` to any agent. Come back and approve or reject the run on Home.
**Open run** shows the draft, the prompt, and the bundle. Home lists the newest
runs, with
a control to show the full history.

**Publish** opens a pull request from an isolated branch, and **Merge** merges
only when that repo explicitly allows Deliver (`reach: deliver` or
`reach: merge`) and the merge gates pass. Both are
confirmation-gated buttons on the spec, and also CLI commands (`stead factory
publish`, `stead factory merge`). The cockpit never pushes the default branch;
on a shared server these remote writes are refused.

An approved digest or status can be filed as a private document with the
**File as document** button on Home, or `stead run file --run ID`.

## Stopping it

Ctrl+C in the terminal that started `stead ui`.
