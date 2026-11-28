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

On Welcome, choose **This computer**, name a project, and leave GitHub URL blank.
Go to **Tasks**, enter a task, and choose **Add task**. Open the new `.md` file in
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

## Tests

From the repository root:

```bash
python -m unittest discover -s tests
```

## Next

- [Concepts](concepts.md), if you want the model before the screens.
- [Cockpit](cockpit.md), if you are staying in the browser.
- [CLI](cli.md), if you want the commands.
