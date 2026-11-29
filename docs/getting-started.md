# Getting started

Stead is a local app. The command is `stead`. You clone it, run it, and it
keeps your notes on this machine. This computer does not ask you to sign in.
It does not call a model unless you ask for a draft.

## Requirements

- Python 3.11 or newer. The standard library is enough. There is no `pip install`.
- Git, if you want history. The app does not require a remote.
- Optional: the [GitHub CLI](https://cli.github.com) (`gh`), signed in, if you
  want a read-only cache of your issues and pull requests, or if a repo is
  allowed to open or merge a pull request.
- Optional: Docker, if several people will use one shared server. The image
  is `ghcr.io/theshinysylveon/stead`. See [Deploy](deploy.md).
- Optional: [uv](https://docs.astral.sh/uv/) and `specify-cli`, if you later
  want Spec Kit scaffolding in a code repository. The app works without them.

Check Python:

```bash
python3 --version
```

On Windows, `python` is often the same interpreter.

## Install

```bash
git clone https://github.com/TheShinySylveon/stead.git
cd stead
python -m stead ui
```

That opens a browser on **http://127.0.0.1:8765/** (port 8765 by default;
`--port N` changes it). A fresh checkout has an empty `context/`
folder. The page asks for a project title, an optional GitHub URL, and whether this
copy is for this computer or a shared Docker server. Details:
[First run](first-run.md) and [Deploy](deploy.md).

Without a browser:

```bash
python -m stead welcome --title "My Project"
```

### Check that your first task is saved

On **Welcome to Stead**, enter a **Project title**, leave the **GitHub URL**
blank, keep **Just me on this computer** selected, and click **Create workspace**.
Click **Continue on this computer** if shown. Go to **Tasks**, enter a task, and
click **Add task**. Open the new `.md` file in
`context/tasks/` in a text editor. Restart Stead from the same directory and
check that the task is still there. You don't need a GitHub login, a model,
Docker, or a network connection after cloning for this walkthrough.

The equivalent CLI path on a fresh checkout is:

```bash
python -m stead welcome --title "My Project"
python -m stead task add --title "Try Stead" --project project-my-project
python -m stead task list --project project-my-project
```

### Back up before upgrading

By default, Stead writes data under the directory where you started it. In
this walkthrough that's the cloned checkout, not a system application folder.
Start it from that same directory each time.

Before upgrading, stop the cockpit and any builds, then make a private copy of
that checkout, including untracked files. A Git clone alone won't back up your
untracked notes, `stead.json`, or factory run files. Treat the backup as private:
configuration can contain credentials and run files can contain model prompts.
Upgrade the original checkout to the intended release only after making the
backup. If Git reports local changes it cannot preserve, stop rather than
forcing the checkout. To roll back, start Stead from the backup copy instead.

`state.db` is a rebuildable index. If you need to replace it, keep a backup and
run `python -m stead init` in the restored checkout to index the Markdown. The
index is not a substitute for your notes or factory run files.

## What you get

| Path | What it is |
|---|---|
| `context/` | Your notes. Empty until the first run. Includes `actors/` once you add people or agents. |
| `inbox/` | Unsorted capture. File it into `context/` or delete it. |
| `examples/context/` | Samples. Not part of your data. |
| `factories/` | The four workflows: digest, project status, feature builder, context maintenance. |
| `ctx/` | The implementation package. The command is `stead`. |
| `private/` | Gitignored. Shared-server account hashes. Created on the first `account add`. |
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
python -m unittest discover -s tests
```

## Next

- [Concepts](concepts.md), if you want the model before the screens.
- [Cockpit](cockpit.md), if you are staying in the browser.
- [CLI](cli.md), if you want the commands.
