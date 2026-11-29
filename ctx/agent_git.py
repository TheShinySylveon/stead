"""Worktree, checkout lock lifecycle, and git porcelain/diff helpers for builds.

Separated from ``ctx/agent.py`` to isolate git/lock containment and recovery
mechanics from the model-driven build loop.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from ctx import factory, objects, safety

STALE_LOCK_SECONDS = 6 * 3600
LOCK_NAME = ".stead-build.lock"
DIFF_MAX_BYTES = 200 * 1024


def _agent():
    from ctx import agent
    return agent


def lock_path(code: Path) -> Path:
    # Canonicalize so one checkout always maps to one lock: Windows 8.3 short
    # names (C:\Users\RUNNER~1\...) and the long form are the same directory but
    # hash differently as raw strings, which would let a second build slip past
    # a held lock (and leave a "dead" lock unreclaimed).
    key = os.path.normcase(str(Path(code).resolve()))
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"stead-build-{digest}.lock"


def _lock(code: Path) -> Path:
    """Take the per-checkout lock. Reclaims it when the owner is gone."""
    BuildError = _agent().BuildError
    path = lock_path(code)
    for attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            if attempt == 0 and _reclaimable(path):
                _unlock(path)
                continue
            raise BuildError(
                f"another build holds the lock for this checkout ({path}). "
                "Remove it if no build is running.") from exc
        try:
            os.write(fd, json.dumps({
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "started": datetime.now(timezone.utc).isoformat(),
            }).encode("utf-8"))
        finally:
            os.close(fd)
        return path
    raise BuildError(f"could not take the build lock ({path})")


def _reclaimable(path: Path) -> bool:
    """A lock is stale when its process is gone, or it is hours old."""
    try:
        age = time.time() - path.stat().st_mtime
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return True
    if age > STALE_LOCK_SECONDS:
        return True
    if not raw and age < 5.0:
        # Another process just created the lock and has not flushed its PID yet.
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            pid = int(raw)
        except ValueError:
            return True
        data = {"pid": pid, "host": socket.gethostname()}
    if not isinstance(data, dict):
        return True
    if str(data.get("host") or "") != socket.gethostname():
        return False
    try:
        pid = int(data.get("pid"))
    except (TypeError, ValueError):
        return True
    return not _pid_alive(pid)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            # ERROR_ACCESS_DENIED (5): process exists under another privilege level.
            return ctypes.get_last_error() == 5
        try:
            exit_code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == 259  # STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _unlock(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass  # lock file already removed or inaccessible during best-effort unlock


def lock_info(code: Path) -> dict:
    """Describe the per-checkout build lock, if any, without touching it."""
    path = lock_path(code)
    info = {"exists": False, "path": str(path)}
    if not path.exists():
        return info
    info["exists"] = True
    info["reclaimable"] = _reclaimable(path)
    try:
        info["age_seconds"] = round(time.time() - path.stat().st_mtime, 1)
    except OSError:
        info["age_seconds"] = None
    try:
        raw = path.read_text(encoding="utf-8").strip()
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        data = None
    if isinstance(data, dict):
        info["pid"] = data.get("pid")
        info["host"] = data.get("host")
        info["started"] = data.get("started")
    return info


def clear_lock(code: Path, *, force: bool = False) -> dict:
    """Remove the per-checkout build lock.

    Refuses without ``force`` when the lock looks like a live build on this
    host, so a person must confirm no build is running before clearing it.
    Reports a failed removal instead of pretending it succeeded: only an
    already-missing lock file is harmless."""
    BuildError = _agent().BuildError
    path = lock_path(code)
    info = lock_info(code)
    if not info["exists"]:
        info["removed"] = False
        return info
    if not force and not info["reclaimable"]:
        raise BuildError(
            f"a build appears to be running on this checkout (pid "
            f"{info.get('pid')}, host {info.get('host')}). If no build is "
            "running, remove the lock anyway.")
    try:
        path.unlink()
    except FileNotFoundError:
        pass  # already gone — harmless
    except OSError as exc:
        raise BuildError(
            f"could not remove the build lock ({path}): {exc}",
            reason="infrastructure") from exc
    info["removed"] = True
    return info


def recover_checkout(root: Path, contribution_ref: str, *,
                     force: bool = False, runner=None) -> dict:
    """Clear a stale per-checkout lock and reclaim what a killed build of the
    same contribution left behind (the started marker and its worktree).

    ``force`` confirms no build is running, so a live-looking PID — possibly
    reused by an unrelated process after the build was killed — does not block
    recovery. Returns the lock's post-recovery description."""
    BuildError = _agent().BuildError
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise BuildError(f"contribution not found: {contribution_ref}",
                         reason="precondition")
    _path, spec, body = found
    repo = objects.find(root, "repo", spec.get("repo") or "")
    if repo is None:
        raise BuildError(f"repo not found: {spec.get('repo')!r}",
                         reason="precondition")
    _repo_path, repo_meta, _repo_body = repo
    code = Path(repo_meta.get("code_path") or "")
    if not repo_meta.get("code_path") or not code.is_dir():
        raise BuildError("set the repo code_path to a local checkout before "
                         "building", reason="precondition")
    anchor = code.resolve()
    base_run = runner or _git_run
    result = clear_lock(anchor, force=force)
    _reclaim_stale_started(safety.safe_runner(base_run), anchor, root, spec,
                           body, force=force)
    return result


def _retired_branch(run, anchor: Path, branch: str) -> str:
    """A unique `stead/failed/...` name for a retired build branch. The stamp has
    second resolution, so two retirements in the same second would collide; the
    counter keeps each name unique."""
    base = f"stead/failed/{branch.removeprefix('stead/')}-{_agent()._stamp()}"
    candidate = base
    n = 2
    while _git(run, anchor, ["branch", "--list", candidate]).strip():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _marker_path(root: Path, body: str) -> Path:
    from ctx import spec as spec_approval
    digest = spec_approval.body_hash(body)
    folder = root / "factories" / "feature-builder" / "runs"
    return folder / f".build-started-{digest[:16]}.json"


def _write_started(root: Path, spec: dict, body: str, *, worktree: str = "") -> None:
    """A "started" marker, removed on normal exit. A hard kill — Task Scheduler
    or Task Manager, which skips exception handlers and finally — leaves it
    behind; the next run reclaims it as an infrastructure failure record and
    removes the worktree it records."""
    try:
        path = _marker_path(root, body)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "started": datetime.now(timezone.utc).isoformat(),
            "contribution": spec.get("id"),
            "worktree": worktree,
        }), encoding="utf-8")
    except OSError:
        pass  # a missing marker only means a hard kill cannot be detected


def _clear_started(root: Path, body: str) -> None:
    try:
        _marker_path(root, body).unlink()
    except OSError:
        pass  # marker already removed or missing


def _reclaim_stale_started(run, anchor: Path, root: Path, spec: dict,
                           body: str, *, force: bool = False) -> None:
    """Turn a stale started marker into an infrastructure failure record.

    Only a hard kill leaves the marker (normal failure and success both clear
    it). The dead process may also have left its worktree registered with the
    branch checked out — remove it so the spec is not stuck. If the recorded
    PID is still alive, a build of this spec is genuinely in progress and the
    marker is left alone, unless ``force`` (a person has confirmed no build is
    running, so an alive PID is a reused one)."""
    BuildError = _agent().BuildError
    path = _marker_path(root, body)
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pid = int(data.get("pid") or 0)
    except (OSError, json.JSONDecodeError, ValueError):
        _clear_started(root, body)
        return
    if not force and _pid_alive(pid):
        return
    wt = data.get("worktree")
    if wt:
        try:
            _git(run, anchor, ["worktree", "remove", "--force", str(wt)])
        except (BuildError, OSError):
            pass  # the stale worktree is already gone or unremovable
    try:
        _git(run, anchor, ["worktree", "prune"])
    except (BuildError, OSError):
        pass  # worktree prune is best-effort cleanup
    from ctx import writeback
    try:
        writeback.record_failure(
            root, str(data.get("contribution") or spec.get("id") or ""),
            BuildError("the previous build was killed before it could record a result"),
            branch=branch_for(spec), reason="infrastructure")
    except writeback.WritebackError:
        pass  # the reclaim still clears the stale lock
    _clear_started(root, body)


def _porcelain(run, code: Path) -> list[tuple[str, str]]:
    """(path, XY) from `git status --porcelain -z -uall`. Null fields keep
    non-ASCII and quoted paths intact, unlike the line parser."""
    raw = _git(run, code, ["status", "--porcelain", "-z", "-uall"])
    fields = raw.split("\0")
    entries: list[tuple[str, str]] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        entries.append((path, status))
        if status[0] in "RC" or status[1] in "RC":
            i += 1  # a rename/copy is followed by its original path
    return entries


def _porcelain_paths(run, code: Path) -> list[str]:
    return [path for path, _status in _porcelain(run, code)]


def _dirty_paths(run, code: Path) -> list[str]:
    """Changed paths that matter for a clean-checkout check. Build caches and
    the Stead lock are ignored, as they are at the commit step."""
    ignore_dirs = _agent().IGNORE_DIRS
    dirty: list[str] = []
    for path in _porcelain_paths(run, code):
        parts = Path(path).parts
        if any(p.casefold() in ignore_dirs or p.casefold() == LOCK_NAME for p in parts):
            continue
        dirty.append(path)
    return dirty


def _side_effects(run, code: Path, expected: set[str],
                  repo_meta: dict) -> tuple[list[str], list[str]]:
    """Changes beyond the model's own writes. Returns (fatal, untracked
    leftovers). A tracked change, or any change to a protected/secret path, is
    fatal. An untracked leftover (a coverage file, say) is not work: the
    caller removes it and records it instead of failing the build."""
    ignore_dirs = _agent().IGNORE_DIRS
    fatal: list[str] = []
    leftovers: list[str] = []
    for path, status in _porcelain(run, code):
        if path in expected:
            continue
        parts = Path(path).parts
        if any(p.casefold() in ignore_dirs or p.casefold() == LOCK_NAME for p in parts):
            continue
        if status == "??" and not (safety.protected_by(path, repo_meta)
                                   or safety.secret_by(path)):
            leftovers.append(path)
        else:
            fatal.append(path)
    return fatal, leftovers


def _remove_path(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        pass  # best-effort removal of stray build leftover


def _tracked_files(run, code: Path) -> set[str]:
    return {line.strip().strip('"')
            for line in _git(run, code, ["-c", "core.quotePath=false", "ls-files"]).splitlines()
            if line.strip()}


def _range_changes(run, code: Path, base: str) -> tuple[list[str], list[str]]:
    """The committed range from the base commit: (changed, deleted) paths."""
    changed: list[str] = []
    deleted: list[str] = []
    raw = _git(run, code, ["-c", "core.quotePath=false", "diff", "--name-status", base, "HEAD"])
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        if status.startswith("D"):
            deleted.append(parts[-1].strip())
        elif status.startswith("R") and len(parts) >= 3:
            deleted.append(parts[1].strip())
            changed.append(parts[-1].strip())
        else:
            changed.append(parts[-1].strip())
    return sorted(set(changed)), sorted(set(deleted))


def _staged_changes(run, code: Path) -> tuple[list[str], list[str]]:
    """The real diff about to be committed: (changed, deleted) paths."""
    changed: list[str] = []
    deleted: list[str] = []
    raw = _git(run, code, ["-c", "core.quotePath=false", "diff", "--cached", "--name-status", "HEAD"])
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        if status.startswith("D"):
            deleted.append(parts[-1].strip())
        elif status.startswith("R") and len(parts) >= 3:
            deleted.append(parts[1].strip())
            changed.append(parts[-1].strip())
        else:
            changed.append(parts[-1].strip())
    return sorted(set(changed)), sorted(set(deleted))


def _resolved_rel(target: Path, code: Path) -> str:
    """The path after symlinks: protection matches the real target, not the
    name the model gave (a symlinked directory must not sidestep tests/**)."""
    try:
        return target.resolve().relative_to(code.resolve()).as_posix()
    except ValueError:
        raise _agent().BuildError(f"path leaves the repository: {target}")


def _cleanup_failure(run, anchor: Path, code: Path, branch: str, default: str,
                     files: dict, deleted: list, git_before: dict,
                     on_branch: bool, model_worked: bool,
                     reason: str = "build") -> None:
    """Best-effort after a failed build.

    The build ran in its own worktree, so the user's checkout is never touched
    and no `git clean` ever runs. When the model actually ran (a build-class or
    infrastructure failure after a reply), its work is committed as WIP on the
    build branch (never pushed). A precondition/infrastructure failure before
    any reply, or a tampered build, carries nothing forward: its empty branch is
    removed so the spec stays eligible. Never masks the original error.
    """
    BuildError = _agent().BuildError
    if not on_branch:
        return
    try:
        if git_before:
            after = safety.git_state_snapshot(code)
            # Undo only a change that matters; a person's own branch tracking
            # or identity setting made during the build is left alone.
            if safety.git_state_changes(git_before, after):
                safety.git_state_restore(code, git_before, after)
    except (BuildError, OSError):
        pass  # a failed restore is best-effort; it must not mask the original
    keep = model_worked and reason != "tamper"
    if keep:
        # Quarantine the model's own work so --resume can continue from it.
        try:
            owned = set(files) | set(deleted)
            tracked = _tracked_files(run, code)
            stage = sorted(p for p in owned if (code / p).exists() or p in tracked)
            if stage:
                _git(run, code, ["add", "-A", "--", *stage])
            if _git(run, code, ["diff", "--cached", "--name-only"]).strip():
                _git(run, code, ["commit", "-m", f"WIP: failed build on {branch}"])
        except (BuildError, OSError):
            pass  # quarantining is best-effort; the failure record already exists
    try:
        _git(run, anchor, ["worktree", "remove", "--force", str(code)])
    except (BuildError, OSError):
        pass  # teardown must not mask the original failure
    if not keep:
        # Nothing should carry forward: drop the branch if it has no commits
        # (a tamper that committed is also discarded).
        try:
            ahead = _git(run, anchor, ["rev-list", "--count",
                                       f"{default}..{branch}"]).strip()
            if reason == "tamper" or ahead == "0":
                _git(run, anchor, ["branch", "-D", branch])
        except (BuildError, OSError):
            pass  # an unremovable branch leaves the spec eligible, not broken


def branch_for(spec: dict) -> str:
    """The isolated branch a build for this spec uses (shared with
    publish/merge/review, which resolve it without a checkout)."""
    return factory.branch_for(spec)


def build_diff(root: Path, contribution_ref: str, *,
               max_bytes: int = DIFF_MAX_BYTES, runner=None) -> dict:
    """Return the committed local git diff for a contribution's build branch.

    Read-only: runs ``git diff --no-color --stat`` and ``git diff --no-color``
    using merge-base triple-dot syntax (``<default>...<branch>``) with checkout
    hooks disabled. Streams the patch with a bounded read up to ``max_bytes``
    (UTF-8 bytes) and sets ``truncated`` when capped.
    """
    BuildError = _agent().BuildError
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise BuildError(f"contribution not found: {contribution_ref}",
                         reason="precondition")
    _path, spec, _body = found
    repo = objects.find(root, "repo", spec.get("repo") or "")
    if repo is None:
        raise BuildError(f"repo not found: {spec.get('repo')!r}",
                         reason="precondition")
    _repo_path, repo_meta, _repo_body = repo
    code = Path(repo_meta.get("code_path") or "")
    if not repo_meta.get("code_path") or not code.is_dir():
        raise BuildError("set the repo code_path to a local checkout first",
                         reason="precondition")
    anchor = code.resolve()
    default = (repo_meta.get("default_branch") or "main").strip() or "main"
    branch = branch_for(spec)
    run = safety.safe_runner(runner or _git_run)
    if not _git(run, anchor, ["branch", "--list", branch]).strip():
        raise BuildError(
            f"build branch {branch} does not exist locally. Run `stead build` first.",
            reason="precondition")
    diff_range = f"{default}...{branch}"
    stat = _git(run, anchor, ["diff", "--no-color", "--stat", diff_range]).rstrip()
    limit = max(0, int(max_bytes))
    patch_args = ["diff", "--no-color", diff_range]
    if runner is not None:
        raw_diff = _git(run, anchor, patch_args)
        encoded = raw_diff.encode("utf-8")
        truncated = len(encoded) > limit
        raw_bytes = encoded[:limit] if truncated else encoded
    else:
        raw_bytes, truncated = _git_run_bounded(["git", *patch_args], anchor, limit)
    if truncated:
        diff = raw_bytes.decode("utf-8", errors="ignore")
        if "\n" in diff:
            diff = diff.rsplit("\n", 1)[0] + "\n"
    else:
        diff = raw_bytes.decode("utf-8", errors="replace")
    return {
        "ok": True,
        "branch": branch,
        "base": default,
        "stat": stat,
        "diff": diff,
        "truncated": truncated,
    }


def _git_run_bounded(argv: list[str], cwd: Path, limit: int) -> tuple[bytes, bool]:
    """Run git with hooks disabled and read at most ``limit`` bytes from stdout."""
    BuildError = _agent().BuildError
    with safety.hooks_disabled() as folder:
        cmd = safety.disable_hooks(argv, folder)
        try:
            proc = subprocess.Popen(
                cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise BuildError(f"{argv[0]} is not installed") from exc
        buf = bytearray()
        truncated = False
        stderr_bytes = b""
        try:
            assert proc.stdout is not None and proc.stderr is not None
            target = limit + 1
            while len(buf) < target:
                chunk = proc.stdout.read(min(8192, target - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
            if len(buf) > limit:
                truncated = True
                del buf[limit:]
                proc.stdout.close()
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                proc.stderr.close()
            else:
                stderr_bytes = proc.stderr.read()
                proc.stdout.close()
                proc.stderr.close()
                rc = proc.wait()
                if rc != 0:
                    detail = (stderr_bytes or bytes(buf)).decode(
                        "utf-8", errors="replace").strip()
                    raise BuildError(detail or f"{argv[0]} failed")
        except Exception:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            raise
        return bytes(buf), truncated


def _git(run, code: Path, args: list[str]) -> str:
    return run(["git", *args], code)


def _git_run(argv: list[str], cwd: Path, capture: bool = False):
    BuildError = _agent().BuildError
    try:
        done = subprocess.run(argv, cwd=cwd, check=True, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise BuildError(detail or f"{argv[0]} failed") from exc
    except FileNotFoundError as exc:
        raise BuildError(f"{argv[0]} is not installed") from exc
    return done.stdout or ""
