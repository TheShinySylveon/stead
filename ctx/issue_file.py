"""Gated remote write: file a local issue contribution upstream on GitHub (#63).

Explicit command only — never runs during sync, digest, or factory assembly.
Requires:
- ``kind: own`` on the linked repo (never files issues on OSS repos automatically)
- ``allow_issue_file: true`` opt-in on the repo
- the contribution is a local ``kind: issue`` without an existing upstream URL
- only the contribution's public title and body are sent (never private notes).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from ctx import db, frontmatter, objects, safety

_ISSUE_URL_RE = re.compile(r"https?://[^/\s]+/([^/\s]+(?:/[^/\s]+)+)/(?:-/)?issues/(\d+)")
_STALE_FILE_LOCK_SECONDS = 3600


class IssueFileError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _file_lock_reclaimable(lock: Path) -> bool:
    try:
        age = time.time() - lock.stat().st_mtime
        raw = lock.read_text(encoding="utf-8").strip()
    except OSError:
        return True
    if age > _STALE_FILE_LOCK_SECONDS:
        return True
    if not raw and age < 5.0:
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return age > 60.0
    if not isinstance(data, dict):
        return True
    if str(data.get("host") or "") != socket.gethostname():
        return False
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):
        return True
    from ctx.agent_git import _pid_alive
    return not _pid_alive(pid)


def _acquire_file_lock(contrib_path: Path) -> Path:
    key = hashlib.sha1(os.path.normcase(str(contrib_path.resolve())).encode("utf-8")).hexdigest()[:16]
    lock = Path(tempfile.gettempdir()) / f"stead-file-issue-{key}.lock"
    for attempt in range(2):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            if attempt == 0 and _file_lock_reclaimable(lock):
                try:
                    lock.unlink(missing_ok=True)
                except OSError:
                    pass  # concurrent process may have already removed the stale lock
                continue
            raise IssueFileError("another process is already filing this issue; try again shortly") from exc
        try:
            os.write(fd, json.dumps({"pid": os.getpid(), "host": socket.gethostname()}).encode("utf-8"))
        finally:
            os.close(fd)
        return lock
    raise IssueFileError("another process is already filing this issue; try again shortly")


def _owner_name(repo_meta: dict) -> str:
    url = (repo_meta.get("url") or "").strip().rstrip("/")
    for prefix in ("https://github.com/", "http://github.com/",
                   "git@github.com:", "github.com/"):
        if url.startswith(prefix):
            rest = url[len(prefix):].rstrip("/")
            if rest.endswith(".git"):
                rest = rest[:-4]
            return rest
    if "://" in url:
        path = urlparse(url).path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        if "/" in path:
            return path
    if ":" in url and "@" in url.split(":", 1)[0]:
        path = url.split(":", 1)[1].strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        if "/" in path:
            return path
    raise IssueFileError(f"cannot read the owner/name from the repo url: {url!r}")


def _run(argv: list[str], cwd: Path) -> str:
    try:
        done = subprocess.run(argv, cwd=cwd, check=True, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise IssueFileError(detail or f"{argv[0]} failed") from exc
    except FileNotFoundError as exc:
        raise IssueFileError("gh CLI is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise IssueFileError("gh issue create timed out") from exc
    return done.stdout or ""


def file_issue(root: Path, contribution_ref: str, *, labels: list[str] | None = None,
               runner=None) -> dict:
    """File a local-only issue contribution upstream on GitHub via ``gh issue create``.

    Updates the local contribution frontmatter with the created ``url`` and
    ``number`` and re-indexes ``state.db``.
    """
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise IssueFileError(f"contribution not found: {contribution_ref}")
    contrib_path, spec, body = found
    if spec.get("kind") != "issue":
        raise IssueFileError("only `kind: issue` contributions can be filed upstream")
    existing_url = str(spec.get("url") or "").strip()
    if _ISSUE_URL_RE.search(existing_url):
        raise IssueFileError(f"this issue is already filed upstream: {existing_url}")

    repo = objects.find(root, "repo", spec.get("repo") or "")
    if repo is None:
        raise IssueFileError(f"repo not found: {spec.get('repo')!r}")
    _repo_path, repo_meta, _repo_body = repo
    if repo_meta.get("kind") != "own":
        raise IssueFileError("filing issues upstream is restricted to `kind: own` repos")
    if not safety.truthy(repo_meta.get("allow_issue_file")):
        raise IssueFileError(
            "filing issues upstream is off for this repo; set `allow_issue_file: true` "
            "on the repo first."
        )
    owner_name = _owner_name(repo_meta)
    title = str(spec.get("title") or "").strip()
    if not title:
        raise IssueFileError("the contribution has no title")
    public_body = (body or "").strip()
    if not public_body:
        raise IssueFileError("the contribution has an empty body")

    cwd = Path(repo_meta.get("code_path") or "")
    if not cwd.is_dir():
        cwd = root

    lock = _acquire_file_lock(contrib_path)
    try:
        # Re-read under lock to guard against concurrent filing races.
        spec, body = frontmatter.parse(contrib_path.read_text(encoding="utf-8"))
        existing_url = str(spec.get("url") or "").strip()
        if _ISSUE_URL_RE.search(existing_url):
            raise IssueFileError(f"this issue is already filed upstream: {existing_url}")

        from ctx import forge
        try:
            adapter = forge.adapter_for_repo(repo_meta)
        except forge.ForgeError as exc:
            raise IssueFileError(str(exc)) from exc
        run = safety.safe_runner(runner or _run)
        try:
            raw = adapter.create_issue(
                cwd,
                repo_slug=owner_name,
                title=title,
                body=public_body,
                labels=[str(lbl).strip() for lbl in (labels or []) if str(lbl).strip()],
                runner=run,
            )
        except forge.ForgeError as exc:
            raise IssueFileError(str(exc)) from exc
        match = _ISSUE_URL_RE.search(raw or "")
        if not match:
            raise IssueFileError(
                f"{adapter.kind} issue create did not return an issue URL: {(raw or '').strip()[:200]}")
        url = match.group(0)
        number = int(match.group(2))

        # Re-read fresh before writing back so edits saved during the forge call are preserved.
        fresh_spec, fresh_body = frontmatter.parse(contrib_path.read_text(encoding="utf-8"))
        fresh_spec["url"] = url
        fresh_spec["number"] = number
        fresh_spec["updated"] = date.today().isoformat()
        contrib_path.write_text(frontmatter.dumps(fresh_spec, fresh_body), encoding="utf-8")
        if db.db_path(root).is_file():
            conn = db.connect(root)
            try:
                db.index_contribution(conn, root, contrib_path, fresh_spec, fresh_spec["updated"], fresh_body)
                conn.commit()
            finally:
                conn.close()
        from ctx import events as events_mod
        try:
            events_mod.record_event(
                root, "issue_filed", target=str(fresh_spec.get("id") or contribution_ref),
                repo=str(fresh_spec.get("repo") or ""),
                summary=f"filed upstream issue #{number}: {title[:120]}",
            )
        except OSError:
            pass  # best-effort event log; issue already filed

        return {
            "filed": True,
            "id": str(fresh_spec.get("id") or contribution_ref),
            "repo": owner_name,
            "number": number,
            "url": url,
        }
    finally:
        try:
            lock.unlink()
        except OSError:
            pass  # best-effort event log; issue already filed  # best-effort lock cleanup
