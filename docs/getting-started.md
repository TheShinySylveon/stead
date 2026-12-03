# Getting started

Stead is a local app. The command is `stead`. You clone it, run it, and it
keeps your notes on this machine. This computer does not ask you to sign in.
It does not call a model unless you ask for a draft.

## Requirements

- Python 3.11 or newer (CI tests 3.11, 3.12, 3.13, and 3.14 on Linux and Windows;
  Stead runs natively on **macOS**, Linux, and Windows). Base `stead` requires
  only the Python standard library with zero third-party runtime dependencies;
  optional capability extras (`stead[rag]`, `stead[code]`, `stead[security]`,
  `stead[live]`, `stead[all]`) unlock enhanced local features with stdlib
  fallbacks when omitted.
- Git, if you want history. The app does not require a remote.
- Optional: the [GitHub CLI](https://cli.github.com) (`gh`), signed in, for a
  read-only cache of GitHub issues and pull requests, or for allowed GitHub delivery actions.
- Optional: the [GitLab CLI](https://gitlab.com/gitlab-org/cli) (`glab`), signed in,
  for read-only GitLab issue/MR caching (`stead sync gitlab`) and GitLab delivery/repair actions.
- Optional: the Forgejo CLI (`tea`) for Forgejo delivery actions, or `STEAD_LINEAR_API_KEY` / `STEAD_JIRA_TOKEN` for Linear/Jira issue sync (`stead sync tracker`, read-only by default; comments, state transitions, and webhooks are explicit opt-ins).
- Optional: Docker, rootless Podman, or a repo `.devcontainer/devcontainer.json` for isolated checks (`checks_isolation: docker | podman | vm | devcontainer`), or Docker when several people share one server. The multi-arch image
  is `ghcr.io/theshinysylveon/stead`. See [Deploy](deploy.md).
- Optional: [uv](https://docs.astral.sh/uv/) and `specify-cli`, if you later
  want Spec Kit scaffolding in a code repository. The app works without them.

Check Python:

```bash
python3 --version
```

On Windows, `python` is often the same interpreter.

## Install

You can install Stead from **PyPI** or a **GitHub Release wheel** (shipped factories are bundled inside the wheel, so `stead` works from any directory), via **Homebrew** on macOS, or by **cloning the repository** directly.

### Option A: Install a release package (`pipx` / `uv tool` / `pip`)

Install from PyPI once published, or download `stead-*.whl` from [GitHub Releases](https://github.com/TheShinySylveon/stead/releases) (verify with `SHA256SUMS.txt` if desired) with zero third-party dependencies:

```bash
pipx install stead
# or from a downloaded release wheel:
pipx install ./stead-0.1.1-py3-none-any.whl
# or: uv tool install ./stead-0.1.1-py3-none-any.whl
# or: python3 -m pip install --no-deps ./stead-0.1.1-py3-none-any.whl

mkdir -p "$HOME/Stead Workspace"
stead workspace use "$HOME/Stead Workspace"
stead ui
```

Day-0 commands (`stead ui`, `stead welcome`, `stead onboard`, and `stead demo`)
auto-bootstrap an empty workspace directory by seeding built-in `factories/` and
creating `state.db` automatically — you do not need to run `stead init` first.
`stead workspace use <dir>` (or `stead welcome --title "My Project" --save-default`)
saves your default workspace root so later commands do not need `--root` on every
invocation. To try Stead immediately in a self-contained disposable workspace with
sample data and no network, run `stead ui --demo` (or manage it standalone with
`stead demo seed`, `stead demo status`, and `stead demo clear`).

#### Optional capability extras

Base `stead` works offline using only the Python standard library and falls back
cleanly when extras are absent. Install optional capability packs when you want
native acceleration or cryptographic features:

| Extra | Packages | Unlocks |
|---|---|---|
| `stead[rag]` | `sqlite-vec`, `fastembed` | Local SQLite vector index and offline semantic embeddings |
| `stead[code]` | `tree-sitter`, `tree-sitter-language-pack` | Tree-sitter AST multi-language symbol extraction and repo maps |
| `stead[security]` | `cryptography` | AES-256-GCM `--encrypt` backups and Discord Ed25519 ChatOps verification |
| `stead[live]` | `watchfiles`, `websockets` | Event-driven file watching and outbound `wss://` Socket Mode |
| `stead[all]` | All four packs above | Full optional capability bundle |

```bash
pip install "stead[all]"
# or pick one pack, e.g.:
pip install "stead[security]"
```

### Option B: Install on macOS with Homebrew

From a checkout of this repository, you can install Stead into an isolated
virtualenv using the bundled formula (`deploy/homebrew/stead.rb`):

```bash
brew install --formula ./deploy/homebrew/stead.rb
mkdir -p "$HOME/Stead Workspace"
stead --root "$HOME/Stead Workspace" init
stead workspace use "$HOME/Stead Workspace"
stead ui
```

### Option C: Run from a git clone

Keep the app in `stead` and your data in a separate folder, `Stead Workspace`.
Choose a new, empty workspace folder. If you already have data inside a Stead
checkout, see [Copy an existing workspace](#copy-an-existing-workspace) first.

**Windows PowerShell** (use `python` in place of `py -3` if that is your
Python 3.11+ command):

```powershell
Set-Location $HOME
git clone https://github.com/TheShinySylveon/stead.git stead
New-Item -ItemType Directory -Path "$HOME\Stead Workspace"
Set-Location "$HOME\stead"
py -3 -m stead --root "$HOME\Stead Workspace" init
py -3 -m stead workspace use "$HOME\Stead Workspace"
py -3 -m stead ui
```

**macOS & Linux:**

```bash
cd "$HOME"
git clone https://github.com/TheShinySylveon/stead.git stead
mkdir -p "$HOME/Stead Workspace"
cd "$HOME/stead"
python3 -m stead --root "$HOME/Stead Workspace" init
python3 -m stead workspace use "$HOME/Stead Workspace"
python3 -m stead ui
```

Run `init` once for a new workspace to create the index and copy the built-in
factories. Run the launch command from the app checkout. Put `--root` **before** `ui`
or any other subcommand (or save your default once with `stead workspace use`).
Leaving out `--root` without a saved default or `STEAD_ROOT` uses the nearest
workspace or current directory instead. If your launcher, app path,
or workspace name differs, keep using the values that worked for you.

The browser opens at **http://127.0.0.1:8765/** by default (`--port N` changes
it). A new workspace shows Welcome. See [First run](first-run.md) for details
and [Deploy](deploy.md) for shared-server instructions.

### Check that your first task is saved

On **Welcome to Stead**, enter a **Project title**, leave the **GitHub URL**
blank, keep **Just me on this computer** selected, and click **Create workspace**.
Click **Open cockpit** on the 3-step setup summary (linking a repo or configuring
a model is optional). Stead opens in **Simplified** view (5 core views); click
**All views (Advanced)** in the sidebar, go to **Tasks**, enter a task, and click
**Add task**. Open the new `.md` file under `context/tasks/` inside
**Stead Workspace**, not the app checkout. Restart using the same launch
command and check that the task is still there. You don't need a GitHub login,
a model, Docker, or a network connection after cloning for this walkthrough.

For a terminal-only walkthrough in a brand-new folder, skip `ui` and `init` —
`welcome` auto-bootstraps `state.db` and built-in factories automatically
(Linux/macOS example):

```bash
python3 -m stead --root "$HOME/Stead Workspace" welcome --title "My Project" --save-default
python3 -m stead task add --title "Try Stead" --project project-my-project
python3 -m stead task list --project project-my-project
```

### Back up before upgrading

Stop the cockpit, builds, and scheduled jobs. Create a verified zip backup with
`stead --root "$HOME/Stead Workspace" backup` (or an AES-256-GCM encrypted
archive with `stead[security]` installed:
`stead --root "$HOME/Stead Workspace" backup --encrypt --passphrase-env STEAD_BACKUP_PASSPHRASE`),
or make a private copy of the whole workspace, including hidden files — it can
contain credentials and model prompts. A clone of the app alone is not a backup
of your data.

Update or replace the app checkout (or wheel), then run `stead --root "$HOME/Stead Workspace" upgrade`
(preview with `--dry-run`) to pull newly shipped factory prompts and evals
safely without touching your existing prompt promotions or run logs. Launch
with the same `--root` and check that your tasks and notes are present before
resuming jobs. To roll back after a failed upgrade, restore with
`stead --root <dir> restore <archive.zip>` (add `--passphrase-env STEAD_BACKUP_PASSPHRASE`
for an encrypted `.zip.enc` archive) or use the previous app version with
the backup copy as `--root`, leaving the original data untouched.

### Copy an existing workspace

If you used to launch without `--root`, your data is in the directory from
which you launched Stead. Nothing will move automatically.

1. Stop Stead, builds, and scheduled jobs. Make a private backup of the old
   directory, including untracked and hidden files. Keep the old directory
   unchanged so you can return to it.
2. Create a new, empty data folder **outside** the app checkout. Copy
   `context/`, `inbox/`, `factories/` (including runs and eval results), and
   any `stead.json` and `private/` from the old workspace. Only copy items
   that exist. To preserve database-only history such as recorded runs and
   verdicts, copy `state.db` and any `state.db-wal` and `state.db-shm` files
   together from the stopped workspace. You can omit those files for a
   Markdown-only copy, but that won't carry database-only history. Do not
   copy the app source or `.git` into the new data directory.
3. Launch the cockpit with `--root` pointing to the new folder. Confirm that
   your tasks and notes are present, and use that same root with the CLI.
   Review repo paths, external credentials, and scheduled jobs separately:
   the copy does not change their locations or commands. Do not resume jobs
   until they target the intended workspace. If anything is missing, stop
   and return to the old workspace rather than deleting it.

`state.db` indexes Markdown and also holds operational records. If you only
need to rebuild the Markdown index, run `init` with the same `--root`; keep
a backup and don't use `--reset` for a routine upgrade.

## What you get

| Path | What it is |
|---|---|
| `context/` | Your notes. Empty until the first run. Includes `actors/` once you add people or agents. |
| `inbox/` | Unsorted capture. File it into `context/` or delete it. |
| `examples/context/` | Samples. Not part of your data. |
| `factories/` | The four workflows: digest, project status, feature builder, context maintenance. |
| `ctx/` | The implementation package. The command is `stead`. |
| `private/` | Gitignored. Shared-server account hashes, mutation audit log, spend/bench/schedule ledgers, and local review/proof/steer sidecars. |
| `docs/` | These pages. |

## Report a problem from the Alpha walkthrough

Use [GitHub Issues](https://github.com/TheShinySylveon/stead/issues) for a
report you can share publicly. Include the tag or commit, OS and Python
version, the step that failed, and what you expected instead. If you can,
reproduce it with a made-up project and task. For a draft PR problem, include
whether GitHub already shows the PR and its current check status; share a link
only if the repository is public and safe to identify.

Don't attach your data directory, `stead.json`, `state.db`, factory run
files, or raw logs. These can contain credentials, notes, or model prompts.
Remove private repo names, titles, usernames, and paths from any message or
screenshot. If you can't share a useful public report, contact the person who
invited you and ask for a private route before sending anything.

For the first-run check, record how long it took to save and reopen the task,
whether someone had to help, and the first step where you got stuck. If you
try the optional factory, note any time you had to intervene and whether
Stead was useful enough to try on a second issue.

## Tests

From the repository root:

```bash
python -m unittest discover -s tests -b
node --test tests/test_cockpit_js.mjs
```

## Next

- [Concepts](concepts.md), if you want the model before the screens.
- [Cockpit](cockpit.md), if you are staying in the browser.
- [CLI](cli.md), if you want the commands.
- [MCP Server](mcp.md), if you want to connect external coding agents via MCP (`stead mcp`) or ACP (`stead acp`).
