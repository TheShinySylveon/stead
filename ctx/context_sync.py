"""Multi-device context git sync (`stead sync context`).

Stdlib-only helper that safely commits local edits under ``context/`` and
``inbox/``, rebases against the configured git remote when an upstream tracking
branch exists, re-indexes ``state.db``, and optionally pushes.

Zero secret leakage: only paths under ``context/`` and ``inbox/`` are ever
staged or committed (never ``private/``, ``state.db``, ``stead.json``,
``.env``, or arbitrary repo files), and every candidate path is checked against
``ctx.safety.secret_by``.
"""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

from ctx import db, safety

SYNC_DIRS = ("context", "inbox")


class ContextSyncError(Exception):
    """Raised when context git sync cannot complete safely."""


def _default_runner(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise ContextSyncError(f"failed to run {cmd[0]}: {exc}") from exc


def _git(args: list[str], root: Path, runner) -> subprocess.CompletedProcess[str]:
    return runner(["git", "-c", "core.quotePath=false", *args], root)


def _err_text(res: subprocess.CompletedProcess[str]) -> str:
    return (res.stderr or res.stdout or "").strip()


def _split_nul(text: str) -> list[str]:
    return [part.replace("\\", "/") for part in text.split("\0") if part]


def _is_allowed_path(rel: str) -> bool:
    norm = rel.replace("\\", "/").lstrip("/")
    return any(norm == d or norm.startswith(f"{d}/") for d in SYNC_DIRS)


def _in_progress_op(root: Path, runner) -> str | None:
    res = _git(["rev-parse", "--git-dir"], root, runner)
    if res.returncode != 0:
        return None
    raw = res.stdout.strip()
    if not raw:
        return None
    git_dir = Path(raw)
    if not git_dir.is_absolute():
        git_dir = (root / git_dir).resolve()
    if (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists():
        return "rebase"
    if (git_dir / "MERGE_HEAD").exists():
        return "merge"
    if (git_dir / "CHERRY_PICK_HEAD").exists():
        return "cherry-pick"
    return None


def _sync_targets(root: Path, runner) -> list[str]:
    targets = [d for d in SYNC_DIRS if (root / d).exists()]
    tracked = _git(["ls-files", "-z", "--", *SYNC_DIRS], root, runner)
    if tracked.returncode == 0:
        for rel in _split_nul(tracked.stdout):
            top = rel.split("/", 1)[0]
            if top in SYNC_DIRS and top not in targets:
                targets.append(top)
    return targets


def _conflicted_files(root: Path, runner) -> list[str]:
    res = _git(["diff", "--name-only", "-z", "--diff-filter=U"], root, runner)
    if res.returncode != 0:
        return []
    return _split_nul(res.stdout)


def sync_context(
    root: Path,
    *,
    push: bool = False,
    message: str = "",
    runner=None,
) -> dict:
    """Commit local ``context/`` + ``inbox/`` changes, pull --rebase, and optionally push.

    Returns::
        {
            "ok": True,
            "committed": bool,
            "commit": str,
            "files": list[str],
            "pulled": bool,
            "pushed": bool,
            "remote": bool,
        }
    """
    run = runner or _default_runner
    root = Path(root).resolve()

    inside = _git(["rev-parse", "--is-inside-work-tree"], root, run)
    if inside.returncode != 0 or inside.stdout.strip().lower() != "true":
        raise ContextSyncError(
            f"{root} is not a git repository. Initialize git before running `stead sync context`."
        )

    in_progress = _in_progress_op(root, run)
    if in_progress is not None:
        raise ContextSyncError(
            f"a git {in_progress} is already in progress; finish or abort it "
            "before running `stead sync context`."
        )

    targets = _sync_targets(root, run)
    staged_files: list[str] = []
    committed = False
    commit_sha = ""

    if targets:
        added = _git(["add", "-A", "--", *targets], root, run)
        if added.returncode != 0:
            raise ContextSyncError(f"git add failed: {_err_text(added)}")

        staged = _git(
            ["diff", "--cached", "--name-only", "-z", "--relative", "--", *targets],
            root,
            run,
        )
        if staged.returncode != 0:
            raise ContextSyncError(f"git diff --cached failed: {_err_text(staged)}")

        staged_files = _split_nul(staged.stdout)

        # Enforce zero secret leakage before committing.
        for rel in staged_files:
            if not _is_allowed_path(rel):
                _git(["reset", "--", *targets], root, run)
                raise ContextSyncError(
                    f"refusing to commit path outside context/ and inbox/: {rel}"
                )
            matched = safety.secret_by(rel)
            if matched is not None:
                _git(["reset", "--", *targets], root, run)
                raise ContextSyncError(
                    f"refusing to commit secret-like path {rel!r} (matched {matched})"
                )

        if staged_files:
            commit_msg = (message or "").strip() or (
                f"stead: sync context ({date.today().isoformat()})"
            )
            commit_targets = sorted({p.split("/", 1)[0] for p in staged_files})
            res = _git(["commit", "-m", commit_msg, "--", *commit_targets], root, run)
            if res.returncode != 0:
                raise ContextSyncError(f"git commit failed: {_err_text(res)}")
            committed = True
            rev = _git(["rev-parse", "--short", "HEAD"], root, run)
            commit_sha = rev.stdout.strip() if rev.returncode == 0 else ""

    # Check if origin remote and upstream tracking branch exist.
    has_origin = _git(["remote", "get-url", "origin"], root, run).returncode == 0
    has_upstream = (
        has_origin
        and _git(
            ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            root,
            run,
        ).returncode == 0
    )

    pulled = False
    pushed = False

    if has_upstream:
        pull = _git(["pull", "--rebase", "--autostash"], root, run)
        if pull.returncode != 0:
            conflicts = _conflicted_files(root, run)
            if _in_progress_op(root, run) == "rebase":
                _git(["rebase", "--abort"], root, run)
            if conflicts:
                joined = ", ".join(conflicts)
                raise ContextSyncError(
                    f"rebase conflict in: {joined}. Rebase was aborted; "
                    "resolve the conflict manually and re-run `stead sync context`."
                )
            raise ContextSyncError(
                f"git pull --rebase failed: {_err_text(pull)}"
            )
        # Even when pull exits 0, autostash pop can leave unresolved conflicts.
        post_conflicts = _conflicted_files(root, run)
        if post_conflicts:
            joined = ", ".join(post_conflicts)
            raise ContextSyncError(
                f"unresolved conflict after pull (autostash) in: {joined}. "
                "Resolve the conflict manually and re-run `stead sync context`."
            )
        pulled = True

    # Always rebuild state.db so local-only and pulled markdown are indexed.
    db.init_db(root)

    if has_upstream and push:
        pushed_res = _git(["push"], root, run)
        if pushed_res.returncode != 0:
            raise ContextSyncError(f"git push failed: {_err_text(pushed_res)}")
        pushed = True

    return {
        "ok": True,
        "committed": committed,
        "commit": commit_sha,
        "files": staged_files,
        "pulled": pulled,
        "pushed": pushed,
        "remote": has_upstream,
    }
