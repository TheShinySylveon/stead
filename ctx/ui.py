"""Local cockpit: a loopback web UI over the context system.

Stdlib only. Binds to 127.0.0.1. Markdown stays the source of truth; writes
go through the same CLI handlers as the terminal. No LLM, no network beyond
the loopback socket, no remote writes. Factory runs from the UI are
shadow-only.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import importlib
import io
import json
import os
import re
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

from ctx import commands, db, factory, frontmatter, objects
from ctx.tasks import TaskRunner

PKG_DIR = Path(__file__).resolve().parent
PAGE_PATH = PKG_DIR / "cockpit.html"
COCKPIT_DIR = PKG_DIR / "cockpit"
_COCKPIT_INLINES = (
    ("/* INLINE:styles.css */", "styles.css"),
    ("// INLINE:state.js", "state.js"),
    ("// INLINE:palette.js", "palette.js"),
    ("// INLINE:views_core.js", "views_core.js"),
    ("// INLINE:views_pipeline.js", "views_pipeline.js"),
    ("// INLINE:views_spaces.js", "views_spaces.js"),
    ("// INLINE:events_pipeline.js", "events_pipeline.js"),
    ("// INLINE:events_ui.js", "events_ui.js"),
    ("// INLINE:events_forms.js", "events_forms.js"),
)


def render_page() -> str:
    """Assemble the self-contained offline cockpit HTML from local template + assets."""
    html = PAGE_PATH.read_text(encoding="utf-8")
    for marker, filename in _COCKPIT_INLINES:
        if marker in html:
            asset = (COCKPIT_DIR / filename).read_text(encoding="utf-8")
            html = html.replace(marker, asset, 1)
    return html
_RUNNER = TaskRunner()
_STDOUT_LOCK = threading.Lock()
_SERVER_DEPLOYMENT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "stead_server_deployment", default="")
MAX_BODY = 512 * 1024
MAX_NOTE = 200_000
EDITABLE = ("project", "task", "document", "meeting")
REPO_SAFETY_BOOLEANS = (
    "allow_comment", "allow_issue_file", "allow_test_edits", "allow_ci_edits",
    "allow_protected", "allow_smoke_only_tests",
    "merge_without_required_checks", "merge_without_review",
    "require_independent_reviewer",
    "allow_tracker_comment", "allow_tracker_transition",
    "lsp_enabled", "auto_publish", "require_tests", "slop_gate",
)
REPO_DEFAULT_TRUE_BOOLEANS = ("require_tests", "slop_gate")
REPO_SAFETY_TEXT = (
    "checks", "worktree_setup", "checks_isolation", "checks_image", "checks_runtime",
    "trust_checks", "forge", "executor", "executor_command",
    "tracker", "tracker_url", "tracker_project",
    "tracker_in_progress_state", "tracker_done_state",
    "devcontainer_path", "lsp_command",
)
REPO_SAFETY_NUMBERS = ("max_diff_lines",)
REPO_SAFETY_FIELDS = (*REPO_SAFETY_BOOLEANS, *REPO_SAFETY_TEXT, *REPO_SAFETY_NUMBERS, "protected_paths", "checks_cache_volumes")
PROJECT_STATUSES = ("active", "paused", "done")

# What a shadow assemble needs. Unknown factories ask for a project.
FACTORY_NEEDS = {
    factory.DIGEST_FACTORY: "none",
    factory.MAINTENANCE_FACTORY: "none",
    "weekly-project-status": "project",
    factory.FEATURE_BUILDER_FACTORY: "contribution",
}
FACTORY_INPUTS = FACTORY_NEEDS


class UiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _rel(root: Path, path: Path) -> str:
    # Resolve both so Windows 8.3 short names (TEMP = C:\Users\RUNNER~1\...)
    # don't make a resolved path fail `relative_to` against an unresolved root.
    return path.resolve().relative_to(root.resolve()).as_posix()


def add_actor(root: Path, title: str, kind: str = "human") -> dict:
    from ctx.config import ACTOR_KINDS
    title = (title or "").strip()
    if not title or len(title) > 200:
        raise UiError("an actor needs a title")
    if kind not in ACTOR_KINDS:
        raise UiError(f"invalid kind {kind!r}")
    object_id, path = _alloc_actor(root, title)
    today = date.today().isoformat()
    meta = {"id": object_id, "type": "actor", "title": title,
            "created": today, "updated": today, "status": "active", "kind": kind}
    objects.write_object(root, "actor", path, meta, f"# {title}\n")
    return {"ok": True, "id": object_id, "kind": kind}


def _alloc_actor(root: Path, title: str) -> tuple[str, Path]:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "actor"
    folder = root / "context" / "actors"
    folder.mkdir(parents=True, exist_ok=True)
    object_id, n = f"actor-{slug}", 2
    while (folder / f"{object_id.removeprefix('actor-')}.md").exists():
        object_id, n = f"actor-{slug}-{n}", n + 1
    return object_id, folder / f"{object_id.removeprefix('actor-')}.md"


def delete_object(root: Path, otype: str, ref: str, force: bool = False,
                  tasks: TaskRunner | None = None) -> dict:
    """Remove one object file. Git history is the audit trail. A contribution
    can be deleted; its drafted spec (if any) is removed with it. When ``tasks``
    is given (the cockpit), deletion refuses a contribution a background build
    or draft is still working on."""
    if otype not in objects.TYPE_DIRS:
        raise UiError("unknown object type", 404)
    found = objects.find(root, otype, ref)
    if found is None:
        raise UiError(f"{otype} not found: {ref}", 404)
    path, meta, _body = found
    object_id = meta.get("id", path.stem)
    if not force and otype == "project":
        linked = [m.get("id") for t in ("task", "document", "meeting")
                  for _p, m, _b in objects.iter_objects(root, t)
                  if m.get("project") == object_id]
        if linked:
            raise UiError(
                f"{object_id} still has {len(linked)} linked object(s). "
                "Move or delete them first.")
    if not force and otype == "repo":
        linked = [m.get("id") for _p, m, _b in objects.iter_objects(root, "contribution")
                  if m.get("repo") == object_id]
        if linked:
            raise UiError(
                f"{object_id} still has {len(linked)} cached contribution(s). "
                "Delete those first, or use force.")
    removed: list[tuple[Path, str]] = [(path, object_id)]
    if otype == "contribution":
        # Deleting a source issue also removes the spec drafted from it (one
        # level: `spec draft` never drafts from a draft).
        for dpath, dmeta, _dbody in objects.iter_objects(root, "contribution"):
            if str(dmeta.get("drafted_from") or "") == object_id:
                removed.append((dpath, str(dmeta.get("id") or dpath.stem)))
    if tasks is not None:
        active = tasks.active_targets()
        if active & {rid for _rpath, rid in removed}:
            raise UiError(
                "a build or draft is still running on this contribution; "
                "wait for it to finish before deleting it")
    for rpath, _rid in removed:
        objects.remove_object(root, rpath)
    if db.db_path(root).exists():
        table = {"task": "tasks", "repo": "repos", "contribution": "contributions"}.get(otype)
        if table:
            conn = db.connect(root)
            try:
                for _rpath, rid in removed:
                    conn.execute(f"DELETE FROM {table} WHERE id = ?", (rid,))
                conn.commit()
            finally:
                conn.close()
    return {"ok": True, "type": otype, "id": object_id}


def read_inbox(root: Path, name: str) -> dict:
    if not name or name != Path(name).name or name.startswith(".") or name == "README.md":
        raise UiError("inbox file not found", 404)
    folder = (root / "inbox").resolve()
    path = (folder / name).resolve()
    if path.parent != folder or not path.is_file():
        raise UiError("inbox file not found", 404)
    return {"name": path.name, "path": _rel(root, path),
            "body": path.read_text(encoding="utf-8")}


def _slugify(text: str) -> str:
    from ctx.util import slugify
    return slugify(text)


def _https_or_empty(value: str | None, label: str) -> str | None:
    value = (value or "").strip()
    if value and not (value.startswith("https://") or value.startswith("http://localhost")):
        raise UiError(f"{label} must be an https URL")
    return value or None


def _require_project(root: Path, project: str | None) -> str | None:
    project = (project or "").strip()
    if not project:
        return None
    found = objects.find(root, "project", project)
    if found is None:
        raise UiError(f"project not found: {project}")
    return found[1]["id"]


def _alloc(root: Path, otype: str, title: str) -> tuple[str, Path]:
    slug = _slugify(title)
    folder = root / "context" / objects.TYPE_DIRS[otype]
    folder.mkdir(parents=True, exist_ok=True)
    object_id, n = f"{otype}-{slug}", 2
    while (folder / f"{object_id.removeprefix(otype + '-')}.md").exists():
        object_id, n = f"{otype}-{slug}-{n}", n + 1
    return object_id, folder / f"{object_id.removeprefix(otype + '-')}.md"


def _note_body(title: str, body: str) -> str:
    text = body if body is not None else ""
    if len(text) > MAX_NOTE:
        raise UiError("note is too long")
    text = text.strip()
    if not text:
        text = f"# {title}"
    return text if text.endswith("\n") else text + "\n"


def create_object(root: Path, payload: dict) -> dict:
    """Write a new project, document, meeting, or repo. Never a contribution."""
    otype = payload.get("type") or ""
    title = (payload.get("title") or "").strip()
    if otype not in ("project", "document", "meeting", "repo"):
        raise UiError("can create a project, document, meeting, or repo")
    if not title or len(title) > 200:
        raise UiError("needs a title of at most 200 characters")
    if otype == "repo":
        _call(commands.cmd_repo_add, root, title,
              _https_or_empty(payload.get("url"), "url"),
              payload.get("kind") or "oss",
              payload.get("status") or "active",
              None, None,
              (payload.get("notes") or "").strip() or None)
        return {"ok": True, "type": "repo"}
    status = None
    project_id = None
    if otype == "project":
        status = payload.get("status") or "active"
        if status not in PROJECT_STATUSES:
            raise UiError(f"invalid status {status!r}")
    else:
        project_id = _require_project(root, payload.get("project"))
    object_id, path = _alloc(root, otype, title)
    today = date.today().isoformat()
    meta = {"id": object_id, "type": otype, "title": title,
            "created": today, "updated": today}
    if status:
        meta["status"] = status
    if project_id:
        meta["project"] = project_id
    if otype == "document":
        raw_repo = (payload.get("repo") or "").strip()
        if raw_repo:
            found_r = objects.find(root, "repo", raw_repo)
            if found_r is None:
                raise UiError(f"repo not found: {raw_repo}")
            meta["repo"] = found_r[1]["id"]
        vis = (payload.get("visibility") or "").strip().lower()
        if vis:
            if vis not in ("private", "public"):
                raise UiError(f"invalid visibility {vis!r}")
            meta["visibility"] = vis
        raw_tags = payload.get("tags")
        if isinstance(raw_tags, str):
            tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
        elif isinstance(raw_tags, list):
            tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        else:
            tags = []
        if tags:
            meta["tags"] = tags
    if otype == "meeting":
        raw_date = (payload.get("date") or "").strip()
        if raw_date:
            meta["date"] = raw_date
    from ctx.actors import stamp
    stamp(root, meta)
    objects.write_object(root, otype, path, meta, _note_body(title, payload.get("body") or ""))
    return {"ok": True, "id": object_id, "type": otype, "path": _rel(root, path)}


def _content_sha(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _check_concurrency(
    path: Path,
    meta: dict,
    *,
    expected_updated: str = "",
    expected_sha: str = "",
) -> None:
    """Enforce optimistic concurrency when ``expected_updated`` or ``expected_sha`` is provided."""
    exp_upd = (expected_updated or "").strip()
    if exp_upd and str(meta.get("updated") or "").strip() != exp_upd:
        raise UiError("object was modified by another edit; reload and retry", 409)
    exp_sha = (expected_sha or "").strip()
    if exp_sha and _content_sha(path) != exp_sha:
        raise UiError("object was modified by another edit; reload and retry", 409)


def save_body(root: Path, otype: str, ref: str, body: str, *,
              expected_updated: str = "", expected_sha: str = "") -> dict:
    """Replace the body of a private note. Contribution files stay read-only."""
    if otype not in EDITABLE:
        raise UiError("only projects, tasks, documents, and meetings can be edited here")
    if not ref:
        raise UiError("id is required")
    if body is None:
        raise UiError("body is required")
    if len(body) > MAX_NOTE:
        raise UiError("note is too long")
    found = objects.find(root, otype, ref)
    if found is None:
        raise UiError(f"{otype} not found: {ref}", 404)
    path, meta, _old = found
    _check_concurrency(path, meta, expected_updated=expected_updated, expected_sha=expected_sha)
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    text = body if body.endswith("\n") or body == "" else body + "\n"
    objects.write_object(root, otype, path, meta, text)
    if otype == "task" and db.db_path(root).exists():
        conn = db.connect(root)
        try:
            conn.execute("UPDATE tasks SET updated = ? WHERE id = ?",
                         (meta["updated"], meta["id"]))
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True, "id": meta.get("id"), "type": otype,
        "updated": meta["updated"], "content_sha": _content_sha(path),
    }


def set_title(root: Path, otype: str, ref: str, title: str, *,
              expected_updated: str = "", expected_sha: str = "") -> dict:
    """Rename a private object. The id stays put."""
    if otype not in EDITABLE:
        raise UiError("only projects, tasks, documents, and meetings can be renamed here")
    title = (title or "").strip()
    if not title or len(title) > 200:
        raise UiError("needs a title of at most 200 characters")
    found = objects.find(root, otype, ref or "")
    if found is None:
        raise UiError(f"{otype} not found: {ref}", 404)
    path, meta, body = found
    _check_concurrency(path, meta, expected_updated=expected_updated, expected_sha=expected_sha)
    meta["title"] = title
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    objects.write_object(root, otype, path, meta, body)
    if otype == "task" and db.db_path(root).exists():
        conn = db.connect(root)
        try:
            conn.execute("UPDATE tasks SET title = ?, updated = ? WHERE id = ?",
                         (title, meta["updated"], meta["id"]))
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True, "id": meta.get("id"), "title": title,
        "updated": meta["updated"], "content_sha": _content_sha(path),
    }


def _spec_body(title: str, description: str, criteria: str) -> str:
    parts = [f"# {title}", ""]
    if description.strip():
        parts += [description.strip(), ""]
    items = []
    for raw in criteria.splitlines():
        item = raw.strip().removeprefix("- ").strip()
        if not item:
            continue
        if item.startswith("[ ] ") or item.startswith("[x] ") or item.startswith("[X] "):
            items.append(f"- {item}")
        else:
            items.append(f"- [ ] {item}")
    if items:
        parts += ["## Acceptance criteria", "", *items]
    return "\n".join(parts).rstrip() + "\n"


def create_contribution(root: Path, payload: dict) -> dict:
    """Add a local public issue or PR. Does not post it to GitHub."""
    title = (payload.get("title") or "").strip()
    repo = (payload.get("repo") or "").strip()
    if not title or not repo:
        raise UiError("a contribution needs a title and a repo")
    raw_num = payload.get("number")
    if raw_num in (None, "") and (payload.get("kind") or "issue") == "issue":
        number = 0
    else:
        try:
            number = int(raw_num)
        except (TypeError, ValueError) as exc:
            raise UiError("number must be a non-negative integer (0 for local-only issue)") from exc
    if number < 0 or (number == 0 and (payload.get("kind") or "issue") != "issue"):
        raise UiError("number must be a positive integer (or 0 for a local-only issue)")
    if shared_server(root):
        if (payload.get("criteria") or "").strip():
            raise UiError(
                "on a shared server, authoring a build spec is read-only. Write and "
                "approve specs on the machine that runs builds.")
        if (payload.get("role") or "").strip().lower() == "author":
            raise UiError(
                "on a shared server, the author role is read-only. Set it on the "
                "machine that runs builds.")
        if re.search(r"(?im)^##\s+acceptance\s+criteria\b", payload.get("description") or ""):
            raise UiError(
                "on a shared server, authoring a build spec is read-only. Write and "
                "approve specs on the machine that runs builds.")
    kind = payload.get("kind") or "issue"
    method = payload.get("method") or "spec-kit"
    profile = payload.get("profile") or "standard"
    role = payload.get("role") or ("assignee" if shared_server(root) else "author")
    found_repo = objects.find(root, "repo", repo)
    if found_repo is None:
        raise UiError(f"repo not found: {repo}")
    repo_stem = found_repo[1]["id"].removeprefix("repo-")
    if number == 0:
        n = 1
        while (root / "context" / "contributions" / f"{repo_stem}-{kind}-local-{n}.md").exists():
            n += 1
        ref = f"contribution-{repo_stem}-{kind}-local-{n}"
    else:
        ref = f"contribution-{repo_stem}-{kind}-{number}"
    _call(commands.cmd_contribution_add, root, title, repo, kind, number, None,
          role, "open", "none", "none", method, profile=profile)
    description = payload.get("description") or ""
    criteria = payload.get("criteria") or ""
    if description.strip() or criteria.strip():
        found = objects.find(root, "contribution", ref)
        if found is None:
            raise UiError("contribution was added but could not be found")
        path, meta, _body = found
        if criteria.strip():
            tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
            if "feature-spec" not in tags:
                tags.append("feature-spec")
            meta["tags"] = tags
        meta["updated"] = date.today().isoformat()
        from ctx.actors import stamp
        stamp(root, meta)
        path.write_text(frontmatter.dumps(meta, _spec_body(title, description, criteria)),
                        encoding="utf-8")
        if db.db_path(root).exists():
            conn = db.connect(root)
            try:
                db.index_contribution(conn, root, path, meta, meta["updated"])
                conn.commit()
            finally:
                conn.close()
        objects._trigger_wiki_sync(root, "contribution", meta)
    return {"ok": True, "id": ref, "type": "contribution"}


def save_public_body(root: Path, ref: str, body: str, *,
                     expected_updated: str = "", expected_sha: str = "") -> dict:
    """Edit a contribution body. It is public GitHub-cache data, not a private note."""
    if shared_server(root):
        raise UiError(
            "on a shared server, editing a contribution body is read-only. "
            "Edit specs on the machine that runs builds.")
    if not ref:
        raise UiError("id is required")
    if body is None:
        raise UiError("body is required")
    if len(body) > MAX_NOTE:
        raise UiError("note is too long")
    found = objects.find(root, "contribution", ref)
    if found is None:
        raise UiError(f"contribution not found: {ref}", 404)
    path, meta, _old = found
    _check_concurrency(path, meta, expected_updated=expected_updated, expected_sha=expected_sha)
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    text = body if body.endswith("\n") or body == "" else body + "\n"
    objects.write_object(root, "contribution", path, meta, text)
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            db.index_contribution(conn, root, path, meta, meta["updated"])
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True, "id": meta.get("id"),
        "updated": meta["updated"], "content_sha": _content_sha(path),
    }


_SCP_REMOTE_RE = re.compile(r"^(?:[^@\s]+@)?([A-Za-z0-9.-]+):([^/\s][^\s]*)$")
_BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")


def _normalize_git_remote_url(raw_url: str) -> str:
    """Normalize an SSH or HTTPS git remote URL to a clean https:// URL without credentials."""
    from urllib.parse import urlsplit

    raw = (raw_url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return ""
    if raw.startswith("ssh://"):
        try:
            parts = urlsplit(raw)
        except ValueError:
            return ""
        host = (parts.hostname or "").strip()
        path = (parts.path or "").strip("/")
        if not host or not path:
            return ""
        if path.endswith(".git"):
            path = path[:-4]
        return f"https://{host}/{path}" if path else ""
    scp = _SCP_REMOTE_RE.match(raw)
    if scp and "://" not in raw:
        host = scp.group(1)
        path = scp.group(2).strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        return f"https://{host}/{path}" if path else ""
    if raw.startswith("https://"):
        try:
            parts = urlsplit(raw)
            port = f":{parts.port}" if parts.port else ""
        except ValueError:
            return ""
        host = (parts.hostname or "").strip()
        path = (parts.path or "").rstrip("/")
        if path.endswith(".git"):
            path = path[:-4]
        if not host or not path:
            return ""
        candidate = f"https://{host}{port}{path}"
        return "" if any(ch.isspace() for ch in candidate) else candidate
    return ""


def detect_git_remote_metadata(code_dir: Path) -> dict:
    """Best-effort detection of normalized origin HTTPS URL and default branch for a local git checkout."""
    from ctx import safety

    out = {"url": "", "default_branch": ""}
    env = safety.environment({})

    def _git(*args: str) -> str:
        try:
            proc = subprocess.run(
                ["git", "-C", str(code_dir), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
                check=False,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if proc.returncode != 0:
            return ""
        return (proc.stdout or "").strip()

    raw_url = _git("remote", "get-url", "origin")
    if raw_url:
        out["url"] = _normalize_git_remote_url(raw_url)

    branch = _git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if branch.startswith("origin/"):
        branch = branch[len("origin/"):]
    if not branch:
        branch = _git("symbolic-ref", "--short", "HEAD")
    if branch and _BRANCH_NAME_RE.match(branch):
        out["default_branch"] = branch

    return out


def set_repo(root: Path, repo_id: str, payload: dict) -> dict:
    found = objects.find(root, "repo", repo_id or "")
    if found is None:
        raise UiError(f"repo not found: {repo_id}", 404)
    if shared_server(root):
        locked = {"trigger", "reach", "code_path", "default_branch", "checks_env",
                  "auto_publish", "require_tests", "slop_gate", "kind",
                  *REPO_SAFETY_FIELDS}
        touched = locked.intersection(payload)
        if touched:
            raise UiError(
                "on a shared server these repo fields are read-only: "
                + ", ".join(sorted(touched))
                + ". Edit them on the machine that runs builds.")
    path, meta, body = found
    _check_concurrency(
        path, meta,
        expected_updated=str(payload.get("expected_updated") or ""),
        expected_sha=str(payload.get("expected_sha") or ""),
    )
    changed = False
    detected_url = ""
    detected_branch = ""
    prev_code_path = str(meta.get("code_path") or "").strip()
    if payload.get("status"):
        if payload["status"] not in commands.REPO_STATUSES:
            raise UiError(f"invalid status {payload['status']!r}")
        meta["status"] = payload["status"]
        changed = True
    if payload.get("kind"):
        if payload["kind"] not in commands.REPO_KINDS:
            raise UiError(f"invalid kind {payload['kind']!r}")
        meta["kind"] = payload["kind"]
        changed = True
    if payload.get("trigger"):
        from ctx.autonomy import TRIGGERS
        if payload["trigger"] not in TRIGGERS:
            raise UiError(f"invalid trigger {payload['trigger']!r}")
        meta["trigger"] = payload["trigger"]
        changed = True
    if payload.get("reach"):
        from ctx.autonomy import REACHES, normalize_reach
        canonical_reach = normalize_reach(str(payload["reach"]))
        if canonical_reach not in REACHES:
            raise UiError(f"invalid reach {payload['reach']!r}")
        meta["reach"] = canonical_reach
        changed = True
    if "notes" in payload:
        notes = (payload.get("notes") or "").strip()
        if len(notes) > 400:
            raise UiError("notes are too long")
        if notes:
            meta["notes"] = notes
        else:
            meta.pop("notes", None)
        changed = True
    if "url" in payload:
        url = _https_or_empty(payload.get("url"), "url")
        if url:
            meta["url"] = url
        else:
            meta.pop("url", None)
        changed = True
    if "code_path" in payload:
        code_path = (payload.get("code_path") or "").strip()
        if code_path:
            target = Path(code_path).expanduser()
            if not target.is_dir():
                raise UiError(f"code_path is not a directory: {code_path}")
            if target.resolve() == root.resolve():
                raise UiError("code_path must be the project checkout, not this Stead repo")
            meta["code_path"] = str(target)
            detected = detect_git_remote_metadata(target)
            if "url" not in payload and not meta.get("url") and detected.get("url"):
                meta["url"] = detected["url"]
                detected_url = detected["url"]
            if "default_branch" not in payload and not meta.get("default_branch") and detected.get("default_branch"):
                meta["default_branch"] = detected["default_branch"]
                detected_branch = detected["default_branch"]
        else:
            meta.pop("code_path", None)
        changed = True
    if "default_branch" in payload:
        branch = (payload.get("default_branch") or "").strip()
        if branch:
            if not re.match(r"^[A-Za-z0-9._/-]{1,120}$", branch):
                raise UiError("default branch must be a plain branch name")
            meta["default_branch"] = branch
        else:
            meta.pop("default_branch", None)
        changed = True
    for bool_field in REPO_SAFETY_BOOLEANS:
        if bool_field in payload:
            from ctx import safety
            if safety.truthy(payload.get(bool_field)):
                meta[bool_field] = "true"
            elif bool_field in REPO_DEFAULT_TRUE_BOOLEANS:
                meta[bool_field] = "false"
            else:
                meta.pop(bool_field, None)
            changed = True
    for text_field in REPO_SAFETY_TEXT:
        if text_field in payload:
            val = (payload.get(text_field) or "").strip()
            if text_field == "checks_isolation" and val:
                from ctx.isolation import ISOLATION_MODES
                if val not in ISOLATION_MODES:
                    raise UiError(f"invalid checks_isolation {val!r}")
            if text_field == "forge" and val:
                from ctx.forge import FORGES
                val = val.lower()
                if val not in FORGES:
                    raise UiError(f"invalid forge {val!r} (expected one of {', '.join(FORGES)})")
            if text_field == "trust_checks" and val and val != "host":
                raise UiError("trust_checks must be 'host' or empty")
            if text_field == "tracker" and val:
                from ctx.tracker import TRACKER_KINDS
                val = val.lower()
                if val not in TRACKER_KINDS:
                    raise UiError(f"invalid tracker {val!r} (expected linear, jira, or none)")
                if val == "none":
                    val = ""
            if text_field == "tracker_url" and val:
                from ctx.tracker import TrackerError, validate_tracker_url
                try:
                    val = validate_tracker_url(val)
                except TrackerError as exc:
                    raise UiError(str(exc)) from exc
            if text_field == "tracker_project" and val:
                from ctx.tracker import TrackerError, validate_tracker_project
                try:
                    val = validate_tracker_project(val)
                except TrackerError as exc:
                    raise UiError(str(exc)) from exc
            if val:
                meta[text_field] = val
            else:
                meta.pop(text_field, None)
            changed = True
    if "max_diff_lines" in payload:
        from ctx import autonomy
        try:
            parsed_mdl = autonomy.validate_max_diff_lines(payload.get("max_diff_lines"))
        except autonomy.AutonomyError as exc:
            raise UiError(str(exc)) from exc
        if parsed_mdl is not None:
            meta["max_diff_lines"] = str(parsed_mdl)
        else:
            meta.pop("max_diff_lines", None)
        changed = True
    if "protected_paths" in payload:
        raw_pp = payload.get("protected_paths")
        if isinstance(raw_pp, list):
            items = [str(p).strip() for p in raw_pp if str(p).strip()]
        else:
            items = [p.strip() for p in str(raw_pp or "").split(",") if p.strip()]
        if items:
            meta["protected_paths"] = items
        else:
            meta.pop("protected_paths", None)
        changed = True
    if "checks_cache_volumes" in payload:
        from ctx import isolation
        try:
            parsed_cv = isolation.validate_cache_volumes(payload.get("checks_cache_volumes"))
        except isolation.IsolationError as exc:
            raise UiError(str(exc)) from exc
        if parsed_cv:
            meta["checks_cache_volumes"] = [f"{v}:{d}" for v, d in parsed_cv]
        else:
            meta.pop("checks_cache_volumes", None)
        changed = True
    if not changed:
        raise UiError("nothing to set")
    today = date.today().isoformat()
    meta["updated"] = today
    from ctx.actors import stamp
    stamp(root, meta)
    path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            db.index_repo(conn, root, path, meta, today)
            conn.commit()
        finally:
            conn.close()
    imported_docs = 0
    raw_code = str(meta.get("code_path") or "").strip()
    if raw_code and not prev_code_path and Path(raw_code).is_dir():
        try:
            cfg = importlib.import_module("ctx.config").wiki_config(root)
            if cfg.get("auto_sync", True):
                ws_mod = importlib.import_module("ctx.wiki_sync")
                if ws_mod.discover_repo_docs(Path(raw_code), max_files=1):
                    imp = ws_mod.import_wiki(root, repo_ref=meta.get("id", path.stem))
                    imported_docs = int(imp.get("imported_count") or 0)
        except (ImportError, OSError, ValueError):
            imported_docs = 0
    if not imported_docs:
        objects._trigger_wiki_sync(root, "repo", meta)
    warnings: list[str] = []
    if raw_code and Path(raw_code).is_dir():
        from ctx import safety
        warnings = safety.runner_warnings(Path(raw_code), meta)
    res: dict = {"ok": True, "id": meta.get("id")}
    if warnings:
        res["warnings"] = warnings
    if detected_url:
        res["detected_url"] = detected_url
    if detected_branch:
        res["detected_branch"] = detected_branch
    if imported_docs:
        res["imported_docs"] = imported_docs
    return res


def set_project_status(root: Path, project_id: str, status: str, *,
                       expected_updated: str = "", expected_sha: str = "") -> dict:
    if status not in PROJECT_STATUSES:
        raise UiError(f"invalid status {status!r}")
    found = objects.find(root, "project", project_id or "")
    if found is None:
        raise UiError(f"project not found: {project_id}", 404)
    path, meta, body = found
    _check_concurrency(path, meta, expected_updated=expected_updated, expected_sha=expected_sha)
    meta["status"] = status
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    objects.write_object(root, "project", path, meta, body)
    return {
        "ok": True, "id": meta["id"], "status": status,
        "updated": meta["updated"], "content_sha": _content_sha(path),
    }


def _inbox_file(root: Path, name: str) -> Path:
    if not name or name != Path(name).name or name.startswith(".") or name == "README.md":
        raise UiError("inbox file not found", 404)
    folder = (root / "inbox").resolve()
    path = (folder / name).resolve()
    if path.parent != folder or not path.is_file():
        raise UiError("inbox file not found", 404)
    return path


def delete_inbox(root: Path, name: str) -> dict:
    _inbox_file(root, name).unlink()
    return {"ok": True}


def _heading(body: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def _strip_capture_footer(body: str) -> str:
    return re.sub(r"\n*Captured \d{4}-\d{2}-\d{2} from the local cockpit\..*\Z",
                  "", body, flags=re.S).strip()


def triage_inbox(root: Path, name: str, otype: str, project: str | None,
                 title: str | None) -> dict:
    """File an inbox note into context, then remove the inbox copy."""
    if otype not in ("document", "meeting", "task"):
        raise UiError("file an inbox note as a document, meeting, or task — never a contribution")
    item = read_inbox(root, name)
    filed_title = (title or "").strip() or _heading(item["body"]) or Path(name).stem
    body = _strip_capture_footer(item["body"])
    if otype == "task":
        if not (project or "").strip():
            raise UiError("a task needs a project")
        add_task(root, filed_title, project, "to-do")
        matches = [(path, meta) for path, meta, _body in objects.iter_objects(root, "task")
                   if meta.get("title") == filed_title]
        if not matches:
            raise UiError("task was added but could not be found to attach the note")
        path, meta = max(matches, key=lambda item: item[0].stat().st_mtime)
        meta["updated"] = date.today().isoformat()
        from ctx.actors import stamp
        stamp(root, meta)
        objects.write_object(root, "task", path, meta, _note_body(filed_title, body))
        result = {"ok": True, "id": meta["id"], "type": "task"}
    else:
        result = create_object(root, {"type": otype, "title": filed_title,
                                       "project": project, "body": body})
    _inbox_file(root, name).unlink()
    return result


def sync_github(root: Path, offline: bool = False, *, repos: list[str] | None = None,
                digest: bool = False, all_repos: bool = False,
                remember: bool = False, inbound_prs: bool = False) -> dict:
    """Read-only GitHub refresh, or an offline re-index. Never writes remotely."""
    extra = {"inbound_prs": True} if inbound_prs else {}
    _call(commands.cmd_sync_github, root, "@me", 30, bool(offline),
          digest=digest, repos=repos or None, all_repos=all_repos,
          remember=remember, **extra)
    return {"ok": True, "offline": bool(offline), "inbound_prs": bool(inbound_prs)}


def sync_tracker(root: Path, repo: str = "", limit: int = 50) -> dict:
    """Read-only Linear/Jira issue sync for configured repos."""
    require_local_execution(root)
    from ctx.tracker import TrackerError, sync_tracker as run_sync_tracker
    try:
        return run_sync_tracker(root, repo_ref=(repo or "").strip() or None, limit=int(limit or 50))
    except TrackerError as exc:
        raise UiError(str(exc)) from exc


def log_run(root: Path, factory_name: str, task_ref: str, prompt_version: str,
            *, output: str | None = None, verdict: str = "pending",
            project: str | None = None, mode: str = "shadow") -> dict:
    from ctx import commands
    try:
        return commands.log_run(
            root, factory_name, task_ref, prompt_version,
            output=output, verdict=verdict, project=project, mode=mode,
        )
    except ValueError as exc:
        raise UiError(str(exc)) from exc


def file_run(root: Path, run_id: object, title: str | None = None) -> dict:
    from ctx.deliver import DeliveryError, file_run as deliver
    try:
        filed = deliver(root, run_id, title)
    except DeliveryError as exc:
        raise UiError(str(exc)) from exc
    return {"ok": True, "id": filed["id"], "path": _rel(root, filed["path"])}


def new_factory(root: Path, name: str = "", title: str = "",
                input_kind: str = "project", *, template: str = "") -> dict:
    from ctx.scaffold import ScaffoldError, factory_meta, scaffold
    try:
        folder = scaffold(root, name, title, input_kind=input_kind, template=template)
    except ScaffoldError as exc:
        raise UiError(str(exc)) from exc
    db.index_new_factory(root, folder.name)
    meta = factory_meta(root, folder.name)
    return {
        "ok": True,
        "name": folder.name,
        "path": _rel(root, folder),
        "input": str(meta.get("input") or input_kind),
        "template": str(meta.get("template") or template),
    }


def delete_factory(root: Path, name: str, force: bool = False) -> dict:
    """Remove a factory folder. A local, destructive setup change, so it is
    refused on a shared server. Shipped factories and run logs need force."""
    require_local_execution(root)
    from ctx.scaffold import ScaffoldError, delete_factory as remove
    try:
        removed = remove(root, name, force=force)
    except ScaffoldError as exc:
        raise UiError(str(exc)) from exc
    db.forget_factory(root, name)
    return {"ok": True, **removed}


def watch_now(root: Path, build: bool = False, publish: bool = False,
              merge: bool = False, workers: int = 1) -> dict:
    """Watch from the cockpit. Publish/merge are remote writes, so they are
    refused on a shared server."""
    if build:
        require_local_execution(root)
    if publish or merge:
        _refuse_shared_remote(root)
    report = factory.watch_specs(root, build=build, publish=publish, merge=merge,
                                 workers=max(1, min(int(workers or 1), 8)))
    return {"ok": True, **report}


def shared_server(root: Path) -> bool:
    """True when this process is the multi-user deployment."""
    if _SERVER_DEPLOYMENT.get() == "multi":
        return True
    from ctx import config
    if os.environ.get("STEAD_DEPLOYMENT", "").strip() == "multi":
        return True
    try:
        return config.load(root).get("deployment") == "multi"
    except config.ConfigError:
        return False


def require_local_execution(root: Path) -> None:
    """Refuse to run model-written code from a shared server.

    A build executes code on the host, so it stays restricted to the local
    machine that owns the checkout unless explicitly overridden.
    """
    if shared_server(root) and os.environ.get("STEAD_ALLOW_SERVER_BUILD", "").strip() != "1":
        raise UiError(
            "the cockpit does not run builds on a shared server: a build runs "
            "model-written code on the host. Run `python -m stead build` on "
            "the machine that owns the checkout.")


def wiki_action(root: Path, action: str, payload: dict) -> dict:
    from ctx import wiki, wiki_store
    try:
        if action == "move":
            repo = payload.get("repo") or ""
            path = payload.get("path") or ""
            siblings = wiki.siblings(root, repo, path)
            wiki_store.move(root, _repo_id(root, repo), siblings, path,
                            payload.get("direction") or "up")
            return {"ok": True}
        if action == "pin":
            repo = payload.get("repo") or ""
            wiki_store.set_pinned(root, _repo_id(root, repo), payload.get("path") or "",
                                  bool(payload.get("pinned")))
            return {"ok": True}
        if action == "request":
            repo = payload.get("repo") or ""
            found = objects.find(root, "repo", repo)
            if found is None:
                raise UiError(f"repo not found: {repo}")
            meta = found[1]
            created = wiki_store.create_request(
                root, meta.get("id"), meta.get("project") or "",
                payload.get("page") or "", payload.get("text") or "",
                payload.get("title"))
            return {"ok": True, **created}
        if action == "close_request":
            return {"ok": True, **wiki_store.close_request(root, payload.get("id") or "")}
    except (wiki.WikiError, wiki_store.WikiStoreError) as exc:
        raise UiError(str(exc)) from exc
    raise UiError("unknown wiki action", 404)


def _repo_id(root: Path, repo_ref: str) -> str:
    found = objects.find(root, "repo", repo_ref)
    if found is None:
        raise UiError(f"repo not found: {repo_ref}")
    return found[1].get("id", found[0].stem)


def approve_spec(root: Path, ref: str) -> dict:
    if shared_server(root):
        raise UiError(
            "on a shared server, approving a build spec is read-only. Approve it "
            "on the machine that runs builds.")
    from ctx.spec import SpecError, approve, source_changed_note
    warning = ""
    found = objects.find(root, "contribution", ref)
    if found is not None:
        warning = source_changed_note(root, found[1]) or ""
    try:
        approved = approve(root, ref)
    except SpecError as exc:
        raise UiError(str(exc)) from exc
    result = {"ok": True, **approved}
    if warning:
        result["warning"] = warning
    return result


def reject_spec(root: Path, ref: str, reason: str) -> dict:
    from ctx.spec import SpecError, reject
    try:
        return reject(root, ref, reason)
    except SpecError as exc:
        raise UiError(str(exc)) from exc


def _opt_int(payload: dict, key: str) -> int | None:
    raw = payload.get(key)
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise UiError(f"{key} must be a whole number") from exc


def _opt_float(payload: dict, key: str) -> float | None:
    raw = payload.get(key)
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise UiError(f"{key} must be a number") from exc


def _require_confirm(payload: dict, what: str) -> None:
    if not payload.get("confirm"):
        raise UiError(f"{what} writes to GitHub. Confirm before it runs.")


def _refuse_shared_remote(root: Path, what: str = "") -> None:
    if shared_server(root):
        if what:
            raise UiError(f"{what} is not available on a shared server. "
                          "Run it from the machine that owns the checkout.")
        raise UiError("publish, merge, and comment are not available on a "
                      "shared server. Run them from the machine that owns "
                      "the checkout.")


def _repo_auto_publish(root: Path, contribution: str) -> bool:
    """Delegate to the shared autonomy helper so CLI and cockpit resolve
    auto_publish identically."""
    from ctx.autonomy import repo_auto_publish
    return repo_auto_publish(root, contribution)


def build_task(root: Path, contribution: str, max_minutes: int | None,
               max_tokens: int | None, max_cost: float | None,
               max_steps: int | None, tasks: TaskRunner, *,
               resume: bool = False, retry: bool = False,
               publish: bool | None = None, merge: bool = False,
               wait: bool = False, wait_minutes: int | None = None,
               repair_rounds: int | None = None,
               reach: str | None = None,
               include_proof: bool = False,
               steer_note: str = "") -> dict:
    """Build off the request; poll /api/task. The repo's auto_publish setting
    opens a PR after a successful build when its reach allows it."""
    require_local_execution(root)
    from ctx.agent import BUILD_TIMEOUT_FALLBACK, BuildError, build
    from ctx.autonomy import normalize_reach
    from ctx.models import ModelError

    do_publish = _repo_auto_publish(root, contribution) if publish is None else bool(publish)
    if reach and normalize_reach(reach) in ("ghost", "shadow"):
        do_publish = False

    def run(progress):
        kwargs = {
            "publish": do_publish, "merge": bool(merge), "resume": bool(resume),
            "retry": bool(retry), "wait": bool(wait),
            "include_proof": bool(include_proof), "progress": progress,
        }
        if max_minutes:
            kwargs["max_minutes"] = max_minutes
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if max_cost is not None:
            kwargs["max_cost"] = max_cost
        if max_steps:
            kwargs["max_steps"] = max_steps
        if wait_minutes:
            kwargs["wait_minutes"] = wait_minutes
        if repair_rounds is not None:
            kwargs["repair_rounds"] = max(0, repair_rounds)
        if steer_note and steer_note.strip():
            kwargs["steer_note"] = steer_note.strip()
        try:
            return build(root, contribution, **kwargs)
        except (BuildError, ModelError) as exc:
            raise UiError(str(exc)) from exc
        except TimeoutError:
            raise UiError(BUILD_TIMEOUT_FALLBACK) from None
    return {"ok": True, "task": tasks.start("build", contribution, run)}


def steer_build(root: Path, contribution: str, note: str,
                tasks: TaskRunner | None = None, *, resume: bool = False) -> dict:
    """Queue a trusted operator steering note and optionally resume the build."""
    require_local_execution(root)
    from ctx.steer import SteerError, queue_steer
    try:
        res = queue_steer(root, contribution, note)
    except SteerError as exc:
        raise UiError(str(exc)) from exc
    if resume:
        if tasks is None:
            raise UiError("task runner is required to resume a build")
        started = build_task(
            root, res["contribution"], None, None, None, None, tasks, resume=True)
        return {**res, **started}
    return res


def draft_all_specs_task(root: Path, tasks: TaskRunner) -> dict:
    """Auto-draft all open stead-build issues without drafts. Never approves."""
    from ctx.models import ModelError
    from ctx.spec import SpecError, auto_draft

    def run(_progress):
        try:
            return auto_draft(root)
        except (SpecError, ModelError, TimeoutError) as exc:
            raise UiError(str(exc)) from exc
    return {"ok": True, "task": tasks.start("draft-all", "all", run)}


def _contribution_checkout(root: Path, contribution: str) -> Path:
    """Resolve the local checkout a contribution builds in, for lock ops."""
    found = objects.find(root, "contribution", contribution)
    if found is None:
        raise UiError(f"contribution not found: {contribution}")
    _path, spec, _body = found
    repo = objects.find(root, "repo", spec.get("repo") or "")
    if repo is None:
        raise UiError(f"repo not found: {spec.get('repo')!r}")
    _repo_path, repo_meta, _repo_body = repo
    code = Path(repo_meta.get("code_path") or "")
    if not repo_meta.get("code_path") or not code.is_dir():
        raise UiError("set the repo code_path to a local checkout first")
    return code.resolve()


def build_lock(root: Path, contribution: str) -> dict:
    from ctx.agent import lock_info
    found = objects.find(root, "contribution", contribution)
    branch = factory.branch_for(found[1]) if found is not None else ""
    return {"ok": True, **lock_info(_contribution_checkout(root, contribution), branch=branch)}


def build_diff(root: Path, contribution: str, *, file_path: str = "") -> dict:
    if shared_server(root):
        raise UiError(
            "on a shared server, local checkout diffs are unavailable. "
            "Inspect diffs on the machine that runs builds.")
    from ctx.agent import BuildError, build_diff as _build_diff
    try:
        return _build_diff(root, contribution, file_path=file_path or None)
    except BuildError as exc:
        raise UiError(str(exc)) from exc


def clear_build_lock(root: Path, contribution: str, force: bool = False) -> dict:
    from ctx.agent import BuildError, recover_checkout
    try:
        return {"ok": True, **recover_checkout(root, contribution, force=force)}
    except BuildError as exc:
        raise UiError(str(exc)) from exc


def draft_spec_task(root: Path, contribution: str, redraft: bool,
                    tasks: TaskRunner, *, profile: str | None = None) -> dict:
    """Draft a spec off the request; poll /api/task. Never approves."""
    from ctx.models import ModelError
    from ctx.spec import SpecError, draft_spec

    def run(_progress):
        try:
            return draft_spec(root, contribution, redraft=redraft, profile=profile)
        except (SpecError, ModelError, TimeoutError) as exc:
            raise UiError(str(exc)) from exc
    return {"ok": True, "task": tasks.start("draft", contribution, run)}


def review_task(root: Path, contribution: str, tasks: TaskRunner, *,
                require_independent: bool = False,
                walkthrough: bool = True) -> dict:
    """Run the independent reviewer off the request; poll /api/task."""
    from ctx.models import ModelError
    from ctx.review import ReviewError, review as run_review

    def run(_progress):
        try:
            return run_review(root, contribution,
                              require_independent=require_independent,
                              walkthrough=walkthrough)
        except (ReviewError, ModelError, TimeoutError) as exc:
            raise UiError(str(exc)) from exc
    return {"ok": True, "task": tasks.start("review", contribution, run)}


def address_review_task(root: Path, contribution: str, push: bool,
                        tasks: TaskRunner, *, local: bool = False) -> dict:
    """Address a PR's review comments or local review notes off the request; poll /api/task."""
    require_local_execution(root)
    from ctx.agent import BuildError, address_review
    from ctx.models import ModelError
    effective_push = False if local else push

    def run(progress):
        try:
            return address_review(
                root, contribution, push=effective_push, local=local, progress=progress,
            )
        except (BuildError, ModelError, TimeoutError) as exc:
            raise UiError(str(exc)) from exc
    return {"ok": True, "task": tasks.start("address", contribution, run)}


def metrics_mark(root: Path, record: str, correct: bool, rule: str = "") -> dict:
    from ctx.writeback import WritebackError, mark_correct
    try:
        return {"ok": True, **mark_correct(root, record, correct, rule=rule)}
    except WritebackError as exc:
        raise UiError(str(exc)) from exc


def set_stopped(root: Path, stopped: bool) -> dict:
    from ctx import safety
    return {"ok": True, **safety.set_stopped(root, stopped)}


def publish_contribution(root: Path, contribution: str, *, include_proof: bool = False) -> dict:
    _refuse_shared_remote(root)
    from ctx.publish import PublishError, publish
    try:
        result = publish(root, contribution, include_proof=include_proof)
    except PublishError as exc:
        raise UiError(str(exc)) from exc
    # Point the branch's build record at the PR, so the pipeline advances past
    # Built and a second publish is not offered.
    from ctx import writeback
    writeback.mark_published(root, str(result.get("repo") or ""),
                             str(result.get("branch") or ""),
                             str(result.get("url") or ""))
    return {"ok": True, **result}


def merge_contribution(root: Path, contribution: str, *, cleanup: bool = False) -> dict:
    _refuse_shared_remote(root)
    from ctx.merge import MergeError, merge
    try:
        return {"ok": True, **merge(root, contribution, cleanup=cleanup)}
    except MergeError as exc:
        raise UiError(str(exc)) from exc


def comment_contribution(root: Path, contribution: str, pr_url: str) -> dict:
    _refuse_shared_remote(root)
    from ctx import writeback
    if not pr_url:
        # The PR URL is already on the build record after publish; use it
        # instead of asking the person to paste it.
        pr_url = writeback.contribution_pr_url(root, contribution)
    if not pr_url:
        raise UiError("no pull request URL to link; publish first")
    from ctx.comment import CommentError, comment
    try:
        result = comment(root, contribution, pr_url)
    except CommentError as exc:
        raise UiError(str(exc)) from exc
    # Record that the comment step is done, so the pipeline stops offering it.
    # A clean skip (local-only spec, no upstream issue) is done too: there is
    # nothing to comment on, now or later.
    writeback.mark_commented(root, contribution)
    return {"ok": True, **result}


def judge_eval(root: Path, factory_name: str, case_id: str, version: str = "",
               runs: int = 1) -> dict:
    """Judge a stored draft and retain the evidence locally."""
    from ctx.models import ModelError, _factory_dir, _safe_segment, judge
    try:
        safe_factory = _safe_segment(factory_name, "factory")
    except ModelError as exc:
        raise UiError(str(exc)) from exc
    if _factory_dir(root, safe_factory) is None:
        raise UiError(f"unknown factory: {safe_factory}", 404)
    try:
        return judge(root, safe_factory, case_id, None, prompt_version=version, runs=runs)
    except ModelError as exc:
        raise UiError(str(exc)) from exc


def check_evals(root: Path, factory_name: str) -> dict:
    from ctx.models import run_eval_checks
    return run_eval_checks(root, factory_name)


def promote_prompt(root: Path, factory_name: str, version: str) -> dict:
    if shared_server(root):
        raise UiError(
            "on a shared server, prompt promotion is read-only. Promote prompts "
            "on the machine that runs builds.")
    _call(commands.cmd_prompt_promote, root, factory_name, version)
    return {"ok": True, "factory": factory_name, "version": version}


def import_inbox_upload(root: Path, filename: str, data: bytes) -> dict:
    from ctx.inbox_import import InboxImportError, import_bytes
    try:
        written = import_bytes(root, filename, data)
    except InboxImportError as exc:
        raise UiError(str(exc)) from exc
    return {"ok": True, "imported": written}


def rebuild_index(root: Path, *, reset: bool = False) -> dict:
    factory.seed_builtin_factories(root)
    counts = db.init_db(root, reset=reset)
    return {"ok": True, **counts}


def doctor_fix(root: Path, *, dry_run: bool = False, drift: bool = False,
               repo: str = "") -> dict:
    from ctx import doctor
    return doctor.fix(root, dry_run=dry_run, drift=drift, repo=repo or None)


def hook_view(root: Path) -> dict:
    from ctx.config import hook_token
    return {"ok": True, "set": bool(hook_token(root))}


def hook_new(root: Path) -> dict:
    from ctx.config import set_hook_token
    return {"ok": True, "token": set_hook_token(root)}


def hook_revoke(root: Path) -> dict:
    from ctx.config import clear_hook_token
    return {"ok": True, "revoked": clear_hook_token(root), "set": False}


def schedule_view(root: Path, project: str | None = None, *, interval: str | None = None,
                  watch: bool = False, merge: bool = False) -> dict:
    from ctx.schedule import (ScheduleError, monitor_show, show, weekly_command)
    try:
        if interval:
            text = monitor_show(root, interval=interval, watch=watch, merge=merge)
            command = ""
        else:
            text = show(root, project, watch=watch, merge=merge)
            command = weekly_command(root, project, watch=watch, merge=merge)
    except ScheduleError as exc:
        raise UiError(str(exc)) from exc
    return {"ok": True, "text": text, "command": command,
            "platform": "windows" if sys.platform == "win32" else sys.platform}


def schedule_install(root: Path, project: str | None = None, *, interval: str | None = None,
                     watch: bool = False, merge: bool = False) -> dict:
    from ctx.schedule import ScheduleError, install, install_monitor
    try:
        if interval:
            name = install_monitor(root, interval=interval, watch=watch, merge=merge)
        else:
            name = install(root, project=project, watch=watch, merge=merge)
    except ScheduleError as exc:
        raise UiError(str(exc)) from exc
    return {"ok": True, "task": name}


def reset_account(root: Path, name: str) -> dict:
    from ctx.accounts import AccountError, reset
    try:
        shown = reset(root, name)
    except AccountError as exc:
        raise UiError(str(exc)) from exc
    return {"ok": True, "name": (name or "").strip().lower(), "password": shown}


def capture(root: Path, title: str, body: str, source: str = "the local cockpit") -> dict:
    title = (title or "").strip()
    body = (body or "").strip()
    if not title:
        raise UiError("capture needs a title")
    if len(title) > 200 or len(body) > 20_000:
        raise UiError("capture is too long")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "note"
    today = date.today().isoformat()
    folder = root / "inbox"
    folder.mkdir(exist_ok=True)
    path = folder / f"{today}-{slug}.md"
    n = 2
    while path.exists():
        path = folder / f"{today}-{slug}-{n}.md"
        n += 1
    text = (f"# {title}\n\n{body}\n\n"
            f"Captured {today} from {source}. "
            "Triage into context/ — do not leave this here.\n")
    path.write_text(text, encoding="utf-8")
    return {"name": path.name, "path": _rel(root, path)}


def _call(fn, *args, **kwargs) -> None:
    buf = io.StringIO()
    try:
        with _STDOUT_LOCK, contextlib.redirect_stdout(buf):
            fn(*args, **kwargs)
    except SystemExit as exc:
        raise UiError(str(exc) or "request rejected") from exc


def add_task(root: Path, title: str, project: str, status: str = "to-do") -> dict:
    if not (title or "").strip() or not (project or "").strip():
        raise UiError("a task needs a title and a project")
    _call(commands.cmd_task_add, root, title.strip(), project.strip(), status or "to-do")
    return {"ok": True}


def set_task_status(root: Path, task_id: str, status: str) -> dict:
    if not task_id or not status:
        raise UiError("a status change needs an id and a status")
    _call(commands.cmd_task_set, root, task_id, status)
    return {"ok": True}


def set_contribution(root: Path, payload: dict) -> dict:
    ref = payload.get("id")
    if not ref:
        raise UiError("contribution id is required")
    fields = ("state", "ci", "review", "role", "method", "profile")
    updates = {key: payload[key] for key in fields if payload.get(key)}
    has_acceptance = "acceptance" in payload
    has_depends_on = "depends_on" in payload
    if not updates and not has_acceptance and not has_depends_on:
        raise UiError("nothing to set")
    if shared_server(root) and ("role" in updates or has_acceptance):
        raise UiError(
            "on a shared server execution fields (role, acceptance) are read-only. "
            "Set them on the machine that runs builds.")
    _call(commands.cmd_contribution_set, root, ref,
          updates.get("state"), updates.get("ci"), updates.get("review"),
          updates.get("role"), updates.get("method"),
          acceptance=str(payload["acceptance"]) if has_acceptance else None,
          depends_on=payload["depends_on"] if has_depends_on else None,
          profile=updates.get("profile"))
    return {"ok": True}


def _resolve_acceptance_checkout(root: Path, contribution: str,
                                 requested: str) -> Path | None:
    """Resolve an optional checkout override against known repo checkouts/worktrees."""
    wanted = (requested or "").strip()
    if not wanted:
        return None
    norm_wanted = os.path.normcase(os.path.normpath(os.path.expanduser(wanted)))
    candidates: list[Path] = []
    found = objects.find(root, "contribution", contribution)
    if found is not None:
        repo = objects.find(root, "repo", str(found[1].get("repo") or ""))
        if repo is not None:
            raw_code = str(repo[1].get("code_path") or "").strip()
            if raw_code:
                base = Path(raw_code).resolve()
                candidates.append(base)
                try:
                    done = subprocess.run(
                        ["git", "worktree", "list", "--porcelain"],
                        cwd=base, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=10,
                    )
                    if done.returncode == 0:
                        for line in done.stdout.splitlines():
                            if line.startswith("worktree "):
                                candidates.append(Path(line[9:].strip()).resolve())
                except (OSError, subprocess.SubprocessError):
                    pass  # fall back to repo code_path if git worktree listing is unavailable
    for cand in candidates:
        if os.path.normcase(os.path.normpath(str(cand))) == norm_wanted:
            return cand
    raise UiError(
        "checkout override must match the repo's code_path or one of its registered git worktrees.")


def run_spec_acceptance(root: Path, contribution: str, code_path: str = "") -> dict:
    if shared_server(root):
        raise UiError("on a shared server, running acceptance commands is disabled.")
    from ctx.spec import SpecError, run_acceptance
    try:
        override = _resolve_acceptance_checkout(root, contribution, code_path)
        return run_acceptance(root, contribution, code_path=override)
    except SpecError as exc:
        raise UiError(str(exc)) from exc


def _public_run(info: dict) -> dict:
    """Drop the assembled prompt — the page only needs where the draft landed."""
    return {
        "ok": True,
        "run_id": info.get("run_id"),
        "run_dir": info.get("run_dir"),
        "prompt_version": info.get("prompt_version"),
        "mode": "shadow",
        "flags": info.get("flags") or [],
        "generated": bool(info.get("generated")),
        "output_path": info.get("output_path") or "",
        "reach": info.get("reach") or "",
        "ceiling": info.get("ceiling") or "",
        "remote": info.get("remote") or "",
        "repo": info.get("repo") or "",
    }


_REVIEW_VERDICTS = ("approved", "rejected")


def set_run_verdict(root: Path, run_id: object, verdict: str,
                    output: str | None = None, *, remember: bool = False) -> dict:
    """Record a human review on an existing run. Does not create a new row."""
    if verdict not in _REVIEW_VERDICTS:
        raise UiError("verdict must be approved or rejected")
    try:
        rid = int(run_id)
    except (TypeError, ValueError) as exc:
        raise UiError("run id must be a number") from exc
    note = (output or "").strip()
    if len(note) > 4000:
        raise UiError("review note is too long")
    if not db.db_path(root).exists():
        raise UiError("state.db not found — run stead init first", 404)
    conn = db.connect(root)
    try:
        importlib.import_module("ctx.ui_snapshot")._ensure_note_column(conn)
        run_row = conn.execute(
            "SELECT factory, task_ref, project FROM runs WHERE id = ?", (rid,)
        ).fetchone()
        if run_row is None:
            raise UiError(f"run not found: {rid}", 404)
        if note:
            conn.execute("UPDATE runs SET verdict = ?, note = ? WHERE id = ?",
                         (verdict, note, rid))
        else:
            conn.execute("UPDATE runs SET verdict = ?, note = '' WHERE id = ?",
                         (verdict, rid))
        conn.commit()
    finally:
        conn.close()
    res: dict = {"ok": True, "id": rid, "verdict": verdict}
    if remember and verdict == "rejected" and note:
        from ctx.drift import record_rejection_memory
        task_ref = str(run_row["task_ref"] or "").strip()
        proj_id = str(run_row["project"] or "").strip()
        repo_id = ""
        title = f"Rejected run #{rid}: {run_row['factory']} ({task_ref or 'run'})"
        source_ref = task_ref
        if task_ref:
            found_c = objects.find(root, "contribution", task_ref)
            if found_c is not None:
                cmeta = found_c[1]
                repo_id = str(cmeta.get("repo") or "").strip()
                title = f"Rejected: {cmeta.get('title') or task_ref}"
                source_ref = str(cmeta.get("id") or task_ref)
        mem = record_rejection_memory(
            root,
            title=title,
            reason=note,
            repo=repo_id,
            project=proj_id,
            source_ref=source_ref,
        )
        res["document_id"] = mem["document_id"]
        res["path"] = mem["path"]
    return res


def shadow_run(root: Path, payload: dict) -> dict:
    if payload.get("live") or payload.get("mode") == "live":
        raise UiError("the cockpit only assembles shadow runs — no remote writes")
    from ctx.scaffold import factory_meta

    name = payload.get("factory") or ""
    fmeta = factory_meta(root, name)
    needs = str(fmeta.get("input") or FACTORY_NEEDS.get(name, "project"))
    try:
        if name == factory.FEATURE_BUILDER_FACTORY:
            if not payload.get("contribution"):
                raise UiError("feature-builder needs a contribution")
            info = factory.assemble_feature_build(
                root, payload["contribution"], mode="shadow", reach=payload.get("reach") or None)
        elif name == factory.DIGEST_FACTORY:
            info = factory.assemble_digest(root, mode="shadow")
        elif name == factory.MAINTENANCE_FACTORY:
            info = factory.assemble_maintenance(root, mode="shadow")
        elif needs == "repo":
            if not payload.get("repo"):
                raise UiError(f"{name or 'this factory'} needs a repo")
            info = factory.assemble_repo(root, name, payload["repo"], mode="shadow")
        elif needs == "none":
            info = factory.assemble_digest(root, factory=name, mode="shadow")
        else:
            if not payload.get("project"):
                raise UiError(f"{name or 'this factory'} needs a project")
            info = factory.assemble(root, name, payload["project"], mode="shadow")
    except SystemExit as exc:
        raise UiError(str(exc) or "could not assemble a shadow run") from exc
    if payload.get("generate"):
        from ctx.models import ModelError, draft
        try:
            text = draft(root, info["assembled_prompt"])
            info = factory.write_output(root, info, text, source="model")
        except ModelError as exc:
            raise UiError(str(exc)) from exc
    return _public_run(info)


def ensure_index(root: Path) -> None:
    """Seed built-in factories and build state.db when missing. Never rebuild an existing index."""
    from ctx import onboard
    onboard.ensure_workspace_ready(root)


def dispatch(root: Path, method: str, path: str, query: dict,
             payload: dict | None, *, token_ok: bool, port: int | None = None,
             session_actor: str = "",
             session_role: str = "admin",
             session_account: str = "",
             allowed_repos: set[str] | None = None,
             tasks: TaskRunner | None = None,
             tls_enabled: bool = False,
             headers: dict[str, str] | None = None,
             raw_body: bytes | None = None) -> tuple[int, bytes, str]:
    """Handle one cockpit request. Returns (status, body, content-type)."""
    ui_routes = importlib.import_module("ctx.ui_routes")
    return ui_routes.dispatch_request(
        root, method, path, query, payload,
        token_ok=token_ok, port=port, session_actor=session_actor,
        session_role=session_role, session_account=session_account,
        allowed_repos=allowed_repos, tasks=tasks if tasks is not None else _RUNNER,
        tls_enabled=tls_enabled, headers=headers, raw_body=raw_body,
    )


def _json(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


# Backward-compatible re-exports for callers and tests importing from ctx.ui.
_COMPAT_EXPORTS: dict[str, str] = {
    "ADMIN_ONLY_PATHS": "ctx.ui_server",
    "CockpitHandler": "ctx.ui_server",
    "CockpitServer": "ctx.ui_server",
    "LOOPBACK": "ctx.ui_server",
    "MAX_SESSIONS": "ctx.ui_server",
    "RateLimiter": "ctx.ui_server",
    "SESSION_TTL": "ctx.ui_server",
    "_GATE_STYLE": "ctx.ui_server",
    "_gate_page": "ctx.ui_server",
    "check_permission": "ctx.ui_server",
    "make_server": "ctx.ui_server",
    "serve": "ctx.ui_server",
    "_FLOW_ACTIONS": "ctx.ui_snapshot",
    "_accounts": "ctx.ui_snapshot",
    "_active_flow": "ctx.ui_snapshot",
    "_attention": "ctx.ui_snapshot",
    "_build_records": "ctx.ui_snapshot",
    "_comment_eligible": "ctx.ui_snapshot",
    "_contribution_flow": "ctx.ui_snapshot",
    "_current_actor": "ctx.ui_snapshot",
    "_deployment_view": "ctx.ui_snapshot",
    "_ensure_note_column": "ctx.ui_snapshot",
    "_factories": "ctx.ui_snapshot",
    "_factory_defaults": "ctx.ui_snapshot",
    "_flow": "ctx.ui_snapshot",
    "_flow_for": "ctx.ui_snapshot",
    "_hook_set": "ctx.ui_snapshot",
    "_inbox_preview": "ctx.ui_snapshot",
    "_is_authored_spec": "ctx.ui_snapshot",
    "_is_commented": "ctx.ui_snapshot",
    "_list": "ctx.ui_snapshot",
    "_merge_eligible": "ctx.ui_snapshot",
    "_model_providers": "ctx.ui_snapshot",
    "_model_view": "ctx.ui_snapshot",
    "_needs_welcome": "ctx.ui_snapshot",
    "_pipeline_contribs": "ctx.ui_snapshot",
    "_profiles_view": "ctx.ui_snapshot",
    "_project_rollup": "ctx.ui_snapshot",
    "_prompt_status": "ctx.ui_snapshot",
    "_published_flow": "ctx.ui_snapshot",
    "_repo_for": "ctx.ui_snapshot",
    "_runs": "ctx.ui_snapshot",
    "_spec_for_pr": "ctx.ui_snapshot",
    "_summary": "ctx.ui_snapshot",
    "_tags": "ctx.ui_snapshot",
    "_valid_build": "ctx.ui_snapshot",
    "_version": "ctx.ui_snapshot",
    "doctor_report": "ctx.ui_snapshot",
    "list_inbox": "ctx.ui_snapshot",
    "metrics_report": "ctx.ui_snapshot",
    "object_detail": "ctx.ui_snapshot",
    "run_detail": "ctx.ui_snapshot",
    "search_objects": "ctx.ui_snapshot",
    "snapshot": "ctx.ui_snapshot",
    "wiki_view": "ctx.ui_snapshot",
}


def __getattr__(name: str):
    mod_name = _COMPAT_EXPORTS.get(name)
    if mod_name is not None:
        return getattr(importlib.import_module(mod_name), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_COMPAT_EXPORTS))
