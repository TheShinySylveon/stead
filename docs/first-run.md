# First run

An empty workspace has no projects, so Stead shows Welcome instead of the
normal cockpit. Follow [Install](getting-started.md#install) to create a
workspace outside the app checkout. Use the same workspace for the cockpit
and terminal commands. In a clone, run `python -m stead` from the checkout
and pass `--root`; with the installed `stead` command, run from the workspace
or pass `--root` explicitly. If you already have a workspace, use its existing
root rather than creating a new one.

## In the browser

On this computer the server binds to `127.0.0.1` only. The Welcome wizard walks
through three optional steps:

1. **Create workspace (or Explore demo workspace):**
   - Enter a project title, optional GitHub/GitLab URL, and choose **Just me on this computer** (loopback, no login) or **Shared team server** (Docker deployment with an access token shown once with a 1-click Copy button).
   - Keep **Remember this folder as my default workspace** checked (unchecked automatically if you launched inside the Stead source checkout) so future CLI commands find your workspace without `--root`.
   - Or click **Explore demo workspace** to seed a self-contained offline sample (project, repo, ADR, glossary, tasks, feature spec, and inbox note) you can clear anytime without touching your own notes.
   - Or expand **Already have a Stead workspace?** (local mode) to open an existing Stead workspace folder in place (1-click recent workspaces or path — auto-initializing `state.db` if freshly cloned, with no server restart) or upload and restore a plain/encrypted Stead backup `.zip` archive (`POST /api/restore/upload`).
   - Local mode detects available tools (`git`, `gh`, `glab`, `docker`, `podman`), CLI coding agents (`claude`, `codex`, `gemini`, `opencode`, `aider`), and loopback model servers (Ollama / LM Studio) in the background with zero external network requests.
2. **Link a local repo & detect checks (optional):** paste a local checkout path inline to link `code_path`, auto-detect your git remote URL, default branch, and test command, and automatically import any existing `wiki/`, `docs/`, `ARCHITECTURE.md`, and `GLOSSARY.md` into your Stead wiki — or skip straight into the cockpit.
3. **Connect an agent or model (optional):** bind your repo to a detected CLI coding agent in one click, copy a ready-to-paste MCP/ACP config snippet (Claude Code, Cursor, Codex, Zed), pick a detected local Ollama/LM Studio model, configure an API provider (`openai`, `anthropic`, `gemini`, `grok`, `openrouter`, `custom`) with a live test, or skip and use Stead completely offline.

Inside the cockpit, a dismissible **Getting started** checklist tracks workspace progress and links directly to Pipeline, Wiki, IDE MCP setup, and Model settings. You can also save the current workspace as your default in **Settings → Server & People → Workspace & onboarding** (or via `stead workspace use --create <dir>`), so future CLI commands auto-discover it without repeating `--root`.

**Create workspace** writes these files under your workspace directory:

- `context/projects/<slug>.md` — the project.
- `context/repos/<slug>.md` — a repo record linked to that project.
- `context/documents/<slug>-constitution.md` — a short planning baseline.
  Spec Kit is not run.
- `context/wiki/<slug>/Home.md` & `Overview.md` (plus `context/wiki/Home.md`) —
  auto-updating Obsidian-compatible Markdown wiki pages for the project.
- `stead.json` — only if you chose Shared server. It is gitignored. It holds
  the access token. Do not commit it.

For a local workspace, click **Open cockpit now** on Step 2 (or **Skip — open
cockpit** / **Open cockpit →** on Step 3). **Link a local repo** and **Connect an
agent or model** are optional. Nothing was posted.

The same step from a terminal (`welcome` auto-bootstraps `state.db` and built-in
factories automatically; Linux/macOS examples):

```bash
python3 -m stead --root "$HOME/Stead Workspace" welcome --title "My Project" --save-default
python3 -m stead --root "$HOME/Stead Workspace" welcome --title "My Project" --url https://github.com/owner/name
```

For a shared server, see [Deploy](deploy.md) before using `--deployment multi`.

`--deployment` is `single` (default) or `multi`. Multi prints the access
token once and tells you to start Docker. After the first
`stead account add`, people sign in by name. The token is no longer the
login. See [Deploy](deploy.md).

`python -m stead` with no command prints the two entry points.

## What first run does not do

- It does not run `specify init`.
- It does not clone a repository.
- It does not push, open an issue, or open a pull request.
- It does not call a language model.
- It does not open a public port, even if you chose Shared server.

Those belong to later steps.

## Windows: save a task and reopen it

In PowerShell, from the Stead checkout, run `git --version` and
`py -3 --version` to check your setup. You need Python 3.11 or newer.
If `py` is missing or selects an older version, try `python --version`.
If it opens Microsoft Store instead of printing a version, install a supported
Python first. Stead itself needs no package install.

For a new workspace, `stead ui` auto-bootstraps `state.db` and built-in factories
automatically (no manual `init` needed). Use one of these launch commands,
according to which version check worked:

```powershell
py -3 -m stead --root "$HOME\Stead Workspace" ui
```

```powershell
python -m stead --root "$HOME\Stead Workspace" ui
```

Leave PowerShell open. Stead opens the browser; if it doesn't, open the address
printed in PowerShell. If Stead says the port is in use or unavailable, retry
with a different port, for example:

```powershell
py -3 -m stead --root "$HOME\Stead Workspace" ui --port 8766
```

```powershell
python -m stead --root "$HOME\Stead Workspace" ui --port 8766
```

Use the newly printed address. Changing ports doesn't move your notes.

1. On **Welcome to Stead**, enter a **Project title**, leave the **GitHub or GitLab URL**
   blank, keep **Just me on this computer** selected, and click
   **Create workspace**. Click **Open cockpit now** on Step 2.
2. Click **All views (Advanced)** in the sidebar, then go to **Tasks**. In the
   **Add a new task…** field, type `Check saved task`, select your project, and
   click **Add task**. Confirm the task appears. Its
   Markdown is at `context\tasks\check-saved-task.md` inside **Stead Workspace**,
   not the app checkout.
3. Press **Ctrl+C** in the PowerShell window running Stead. Once the prompt
   returns, repeat the command that worked, including any alternate port.
   If Ctrl+C doesn't return the prompt, close only that PowerShell window,
   open a new one, and return to the same checkout before restarting.
4. Open or refresh the printed address and go to **Tasks**. Expect the regular
   navigation, not Welcome, and the task you saved. If you see Welcome, check
   that the command still points to your existing `--root` rather than
   recreating the project.

## After the first project

| Want | Where |
|---|---|
| Another project, with a constitution and optional Spec Kit | All views (Advanced) → Projects → Onboard, or `stead onboard` |
| A project with no repo | Projects → Add project |
| Switch this computer / shared server, rotate the token, add a sign-in, add actors | Settings |
| The Spec Kit rules | [Spec Kit](spec-kit-workflow.md) |

```bash
python3 -m stead --root "$HOME/Stead Workspace" onboard --title "My App" --kind own --method spec-kit \
    --path /path/to/the/code
```

`--path` must be that project's directory, not this Stead checkout.
`--kind oss` records that `.specify/` stays local and must not be pushed
upstream. `--method builtin` never runs `specify`.

## If you already have projects

Welcome is only shown when `context/projects/` has no markdown files.
