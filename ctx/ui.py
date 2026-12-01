"""Local cockpit: a loopback web UI over the context system.

Stdlib only. Binds to 127.0.0.1. Markdown stays the source of truth; writes
go through the same CLI handlers as the terminal. No LLM, no network beyond
the loopback socket, no remote writes. Factory runs from the UI are
shadow-only.
"""

from __future__ import annotations

import contextlib
import contextvars
import io
import json
import os
import re
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

from ctx import commands, db, factory, frontmatter, objects, task_query
from ctx.tasks import TaskRunner

PKG_DIR = Path(__file__).resolve().parent
PAGE_PATH = PKG_DIR / "cockpit.html"
COCKPIT_DIR = PKG_DIR / "cockpit"
_COCKPIT_INLINES = (
    ("/* INLINE:styles.css */", "styles.css"),
    ("// INLINE:state.js", "state.js"),
    ("// INLINE:palette.js", "palette.js"),
    ("// INLINE:views.js", "views.js"),
    ("// INLINE:events.js", "events.js"),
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
    "allow_protected", "merge_without_required_checks", "merge_without_review",
    "require_independent_reviewer",
)
REPO_SAFETY_TEXT = (
    "checks", "checks_isolation", "checks_image", "checks_runtime", "trust_checks", "forge",
    "executor", "executor_command",
)
REPO_SAFETY_FIELDS = (*REPO_SAFETY_BOOLEANS, *REPO_SAFETY_TEXT, "protected_paths")
PROJECT_STATUSES = ("active", "paused", "done")

# What a shadow assemble needs. Unknown factories ask for a project.
FACTORY_NEEDS = {
    factory.DIGEST_FACTORY: "none",
    factory.MAINTENANCE_FACTORY: "none",
    "weekly-project-status": "project",
    factory.FEATURE_BUILDER_FACTORY: "contribution",
}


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
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "item"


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


def save_body(root: Path, otype: str, ref: str, body: str) -> dict:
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
    return {"ok": True, "id": meta.get("id"), "type": otype}


def set_title(root: Path, otype: str, ref: str, title: str) -> dict:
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
    return {"ok": True, "id": meta.get("id"), "title": title}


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
          role, "open", "none", "none", method)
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
    return {"ok": True, "id": ref, "type": "contribution"}


def save_public_body(root: Path, ref: str, body: str) -> dict:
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
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    text = body if body.endswith("\n") or body == "" else body + "\n"
    path.write_text(frontmatter.dumps(meta, text), encoding="utf-8")
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            db.index_contribution(conn, root, path, meta, meta["updated"])
            conn.commit()
        finally:
            conn.close()
    return {"ok": True, "id": meta.get("id")}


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
    changed = False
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
    if "auto_publish" in payload:
        from ctx import safety
        if safety.truthy(payload.get("auto_publish")):
            meta["auto_publish"] = "true"
        else:
            meta.pop("auto_publish", None)
        changed = True
    for field in ("require_tests", "slop_gate"):
        # Build-quality booleans, default on. Only a stored "false"/"off" turns
        # them off; anything else stores "true". Mirror the CLI `--set`.
        if field in payload:
            from ctx import safety
            if safety.truthy(payload.get(field)):
                meta[field] = "true"
            else:
                meta[field] = "false"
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
            else:
                meta.pop(bool_field, None)
            changed = True
    for text_field in REPO_SAFETY_TEXT:
        if text_field in payload:
            val = (payload.get(text_field) or "").strip()
            if text_field == "checks_isolation" and val and val not in ("host", "docker", "vm", "podman"):
                raise UiError(f"invalid checks_isolation {val!r}")
            if text_field == "forge" and val:
                from ctx.forge import FORGES
                val = val.lower()
                if val not in FORGES:
                    raise UiError(f"invalid forge {val!r} (expected one of {', '.join(FORGES)})")
            if text_field == "trust_checks" and val and val != "host":
                raise UiError("trust_checks must be 'host' or empty")
            if val:
                meta[text_field] = val
            else:
                meta.pop(text_field, None)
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
    warnings: list[str] = []
    raw_code = str(meta.get("code_path") or "").strip()
    if raw_code and Path(raw_code).is_dir():
        from ctx import safety
        warnings = safety.runner_warnings(Path(raw_code), meta)
    res = {"ok": True, "id": meta.get("id")}
    if warnings:
        res["warnings"] = warnings
    return res


def set_project_status(root: Path, project_id: str, status: str) -> dict:
    if status not in PROJECT_STATUSES:
        raise UiError(f"invalid status {status!r}")
    found = objects.find(root, "project", project_id or "")
    if found is None:
        raise UiError(f"project not found: {project_id}", 404)
    path, meta, body = found
    meta["status"] = status
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    objects.write_object(root, "project", path, meta, body)
    return {"ok": True, "id": meta["id"], "status": status}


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
                remember: bool = False) -> dict:
    """Read-only GitHub refresh, or an offline re-index. Never writes remotely."""
    _call(commands.cmd_sync_github, root, "@me", 30, bool(offline),
          digest=digest, repos=repos or None, all_repos=all_repos, remember=remember)
    return {"ok": True, "offline": bool(offline)}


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


def new_factory(root: Path, name: str, title: str) -> dict:
    from ctx.scaffold import ScaffoldError, scaffold
    try:
        folder = scaffold(root, name, title)
    except ScaffoldError as exc:
        raise UiError(str(exc)) from exc
    db.index_new_factory(root, folder.name)
    return {"ok": True, "name": folder.name, "path": _rel(root, folder)}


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


def _opt_int(payload: dict, key: str) -> int | None:
    raw = payload.get(key)
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise UiError(f"{key} must be a whole number")


def _opt_float(payload: dict, key: str) -> float | None:
    raw = payload.get(key)
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise UiError(f"{key} must be a number")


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
               reach: str | None = None) -> dict:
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
            "retry": bool(retry), "wait": bool(wait), "progress": progress,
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
        try:
            return build(root, contribution, **kwargs)
        except (BuildError, ModelError) as exc:
            raise UiError(str(exc)) from exc
        except TimeoutError:
            raise UiError(BUILD_TIMEOUT_FALLBACK) from None
    return {"ok": True, "task": tasks.start("build", contribution, run)}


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


def build_diff(root: Path, contribution: str) -> dict:
    if shared_server(root):
        raise UiError(
            "on a shared server, local checkout diffs are unavailable. "
            "Inspect diffs on the machine that runs builds.")
    from ctx.agent import BuildError, build_diff as _build_diff
    try:
        return _build_diff(root, contribution)
    except BuildError as exc:
        raise UiError(str(exc)) from exc


def clear_build_lock(root: Path, contribution: str, force: bool = False) -> dict:
    from ctx.agent import BuildError, recover_checkout
    try:
        return {"ok": True, **recover_checkout(root, contribution, force=force)}
    except BuildError as exc:
        raise UiError(str(exc)) from exc


def draft_spec_task(root: Path, contribution: str, redraft: bool,
                    tasks: TaskRunner) -> dict:
    """Draft a spec off the request; poll /api/task. Never approves."""
    from ctx.models import ModelError
    from ctx.spec import SpecError, draft_spec

    def run(_progress):
        try:
            return draft_spec(root, contribution, redraft=redraft)
        except (SpecError, ModelError, TimeoutError) as exc:
            raise UiError(str(exc)) from exc
    return {"ok": True, "task": tasks.start("draft", contribution, run)}


def review_task(root: Path, contribution: str, tasks: TaskRunner, *,
                require_independent: bool = False) -> dict:
    """Run the independent reviewer off the request; poll /api/task."""
    from ctx.models import ModelError
    from ctx.review import ReviewError, review as run_review

    def run(_progress):
        try:
            return run_review(root, contribution,
                              require_independent=require_independent)
        except (ReviewError, ModelError, TimeoutError) as exc:
            raise UiError(str(exc)) from exc
    return {"ok": True, "task": tasks.start("review", contribution, run)}


def address_review_task(root: Path, contribution: str, push: bool,
                        tasks: TaskRunner) -> dict:
    """Address a PR's review comments off the request; poll /api/task."""
    require_local_execution(root)
    from ctx.agent import BuildError, address_review
    from ctx.models import ModelError

    def run(progress):
        try:
            return address_review(root, contribution, push=push, progress=progress)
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


def publish_contribution(root: Path, contribution: str) -> dict:
    _refuse_shared_remote(root)
    from ctx.publish import PublishError, publish
    try:
        result = publish(root, contribution)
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


def doctor_fix(root: Path, *, dry_run: bool = False) -> dict:
    from ctx import doctor
    return doctor.fix(root, dry_run=dry_run)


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
    fields = ("state", "ci", "review", "role", "method")
    updates = {key: payload[key] for key in fields if payload.get(key)}
    has_acceptance = "acceptance" in payload
    if not updates and not has_acceptance:
        raise UiError("nothing to set")
    if shared_server(root) and ("role" in updates or has_acceptance):
        raise UiError(
            "on a shared server execution fields (role, acceptance) are read-only. "
            "Set them on the machine that runs builds.")
    _call(commands.cmd_contribution_set, root, ref,
          updates.get("state"), updates.get("ci"), updates.get("review"),
          updates.get("role"), updates.get("method"),
          acceptance=str(payload["acceptance"]) if has_acceptance else None)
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
    }


_REVIEW_VERDICTS = ("approved", "rejected")


def set_run_verdict(root: Path, run_id: object, verdict: str,
                    output: str | None = None) -> dict:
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
        _ensure_note_column(conn)
        if note:
            cur = conn.execute("UPDATE runs SET verdict = ?, note = ? WHERE id = ?",
                               (verdict, note, rid))
        else:
            cur = conn.execute("UPDATE runs SET verdict = ?, note = '' WHERE id = ?",
                               (verdict, rid))
        conn.commit()
        if cur.rowcount != 1:
            raise UiError(f"run not found: {rid}", 404)
    finally:
        conn.close()
    return {"ok": True, "id": rid, "verdict": verdict}


def shadow_run(root: Path, payload: dict) -> dict:
    if payload.get("live") or payload.get("mode") == "live":
        raise UiError("the cockpit only assembles shadow runs — no remote writes")
    name = payload.get("factory") or ""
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
    """Build state.db only when it is missing. Never rebuild an existing index."""
    if not db.db_path(root).exists():
        db.init_db(root)


def dispatch(root: Path, method: str, path: str, query: dict,
             payload: dict | None, *, token_ok: bool, port: int | None = None,
             session_actor: str = "",
             session_role: str = "admin",
             tasks: TaskRunner | None = None,
             tls_enabled: bool = False) -> tuple[int, bytes, str]:
    """Handle one cockpit request. Returns (status, body, content-type)."""
    tasks = tasks or _RUNNER
    try:
        if method == "GET" and path == "/":
            return 200, render_page().encode("utf-8"), "text/html; charset=utf-8"
        if method == "GET" and path == "/api/model/bench/history":
            from ctx.bench import bench_history, compare_profiles
            return 200, _json({
                "ok": True,
                "history": bench_history(root, limit=30),
                "comparison": compare_profiles(root),
            }), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/snapshot":
            return 200, _json(snapshot(root, port=port, session_actor=session_actor,
                                       session_role=session_role,
                                       tls_enabled=tls_enabled)), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/wiki":
            return 200, _json(wiki_view(root, query.get("repo", ""), query.get("page", ""))), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/run":            return 200, _json(run_detail(root, query.get("id", ""))), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/object":
            detail = object_detail(root, query.get("type", ""), query.get("id", ""))
            return 200, _json(detail), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/inbox":
            return 200, _json(read_inbox(root, query.get("name", ""))), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/task":
            task = tasks.get(query.get("id", ""))
            if task is None:
                return 404, _json({"error": "task not found"}), "application/json; charset=utf-8"
            return 200, _json(task), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/tasks/export":
            rows = task_query.task_list_rows(
                root,
                project=query.get("project") or None,
                status=query.get("status") or None,
                sort=query.get("sort", "").lower() in ("1", "true", "yes"),
            )
            return 200, _json(rows), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/metrics":
            return 200, _json(metrics_report(root, query.get("repo", ""), query.get("since", ""))), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/doctor":
            return 200, _json(doctor_report(root)), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/search":
            return 200, _json(search_objects(root, query.get("q", ""), query.get("repo", ""))), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/context/bundle":
            from ctx.bundle import BundleError, assemble_bundle
            try:
                budget = int(query.get("budget", "12000"))
            except ValueError as exc:
                raise UiError("budget must be an integer") from exc
            try:
                res = assemble_bundle(
                    root, query.get("contribution", ""),
                    budget=budget,
                    include_private=query.get("include_private", "").lower() in ("1", "true", "yes"),
                )
            except BundleError as exc:
                raise UiError(str(exc)) from exc
            return 200, _json(res), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/context/timeline":
            from ctx.stead_publish import timeline as build_timeline
            try:
                lim = int(query.get("limit", "50"))
            except ValueError:
                lim = 50
            entries = build_timeline(
                root,
                since=query.get("since", ""),
                repo=query.get("repo", ""),
                kind=query.get("kind", ""),
                limit=lim,
            )
            return 200, _json(entries), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/model/profiles":
            from ctx.models import profiles_view
            return 200, _json(profiles_view(root)), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/tasks":
            return 200, _json({"tasks": tasks.list() if tasks is not None else []}), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/schedule/status":
            from ctx.schedule import job_status
            return 200, _json(job_status(root)), "application/json; charset=utf-8"
        if method == "GET" and path == "/api/build/lock":
            return 200, _json(build_lock(root, query.get("contribution", ""))), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/api/build/diff":
            return 200, _json(build_diff(root, query.get("contribution", ""))), \
                "application/json; charset=utf-8"
        if method == "GET" and path == "/favicon.ico":
            return 204, b"", "image/x-icon"
        if method != "POST":
            raise UiError("not found", 404)
        if not token_ok:
            raise UiError("missing or invalid token", 403)
        payload = payload or {}
        if path == "/api/task":
            result = add_task(root, payload.get("title", ""), payload.get("project", ""),
                              payload.get("status") or "to-do")
        elif path == "/api/task/status":
            result = set_task_status(root, payload.get("id", ""), payload.get("status", ""))
        elif path == "/api/contribution":
            result = set_contribution(root, payload)
        elif path == "/api/contribution/add":
            result = create_contribution(root, payload)
        elif path == "/api/contribution/body":
            if "body" not in payload:
                raise UiError("body is required")
            result = save_public_body(root, payload.get("id") or "", payload.get("body"))
        elif path == "/api/repo":
            result = set_repo(root, payload.get("id") or "", payload)
        elif path == "/api/title":
            result = set_title(root, payload.get("type") or "", payload.get("id") or "",
                               payload.get("title") or "")
        elif path == "/api/capture":
            result = capture(root, payload.get("title", ""), payload.get("body", ""))
        elif path == "/api/factory/run":
            result = shadow_run(root, payload)
        elif path == "/api/run/verdict":
            result = set_run_verdict(root, payload.get("id"), payload.get("verdict") or "",
                                     payload.get("output"))
        elif path == "/api/welcome":
            if shared_server(root):
                raise UiError(
                    "on a shared server, welcome setup is read-only. Configure "
                    "deployment on the host.")
            from ctx.onboard import OnboardError, welcome
            try:
                result = welcome(root, payload.get("title") or "", payload.get("url"))
            except OnboardError as exc:
                raise UiError(str(exc)) from exc
            mode = payload.get("deployment") or "single"
            if mode not in ("single", "multi"):
                raise UiError("deployment must be single or multi")
            from ctx.config import ConfigError, choose
            try:
                chosen = choose(root, mode)
            except ConfigError as exc:
                raise UiError(str(exc)) from exc
            result["deployment"] = chosen["deployment"]
            if chosen.get("access_token"):
                result["access_token"] = chosen["access_token"]
                result["next"] = (
                    "Shared server chosen. Start it with Docker, not by opening "
                    "this computer to the network: set STEAD_ACCESS_TOKEN to the "
                    "token below, then docker compose up --build"
                )
        elif path == "/api/onboard":
            if shared_server(root):
                raise UiError(
                    "on a shared server, onboarding a local checkout is read-only. "
                    "Run `stead onboard` on the machine that runs builds.")
            from ctx.onboard import OnboardError, onboard
            run_specify = (not bool(payload.get("no_specify"))) if "no_specify" in payload else (payload.get("run_specify", True) is not False)
            try:
                result = onboard(
                    root, payload.get("title") or "",
                    kind=payload.get("kind") or "own",
                    url=payload.get("url"),
                    code_path=payload.get("path"),
                    method=payload.get("method") or "spec-kit",
                    integration=payload.get("integration") or "claude",
                    run_specify_init=run_specify,
                )
            except OnboardError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/object":
            result = create_object(root, payload)
        elif path == "/api/object/body":
            if "body" not in payload:
                raise UiError("body is required")
            result = save_body(root, payload.get("type") or "", payload.get("id") or "",
                               payload.get("body"))
        elif path == "/api/project/status":
            result = set_project_status(root, payload.get("id") or "", payload.get("status") or "")
        elif path == "/api/inbox/triage":
            result = triage_inbox(root, payload.get("name") or "", payload.get("type") or "",
                                  payload.get("project"), payload.get("title"))
        elif path == "/api/inbox/delete":
            result = delete_inbox(root, payload.get("name") or "")
        elif path == "/api/improve/accept":
            if shared_server(root):
                raise UiError(
                    "on a shared server, accepting improvements is read-only. "
                    "Apply improvements on the machine that runs builds.")
            from ctx import writeback
            try:
                result = writeback.accept_improvement(root, payload.get("name") or "")
            except writeback.WritebackError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/improve/reject":
            from ctx import writeback
            try:
                result = writeback.reject_improvement(root, payload.get("name") or "",
                                                      payload.get("reason") or "")
            except writeback.WritebackError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/improve/edit":
            from ctx import writeback
            try:
                result = writeback.edit_improvement(root, payload.get("name") or "",
                                                    payload.get("change") or "")
            except writeback.WritebackError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/sync":
            result = sync_github(root, bool(payload.get("offline")),
                                 repos=payload.get("repos"),
                                 digest=bool(payload.get("digest")),
                                 all_repos=bool(payload.get("all_repos")),
                                 remember=bool(payload.get("remember")))
        elif path == "/api/sync/context":
            push = bool(payload.get("push"))
            if push:
                _refuse_shared_remote(root, "sync context push")
                _require_confirm(payload, "sync context push")
            from ctx.context_sync import ContextSyncError, sync_context
            try:
                result = sync_context(
                    root,
                    push=push,
                    message=str(payload.get("message") or ""),
                )
            except ContextSyncError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/factory/defaults":
            if shared_server(root):
                raise UiError(
                    "on a shared server, factory defaults are read-only: they "
                    "set the trigger and autonomy ceiling for every repo without "
                    "explicit values, and a scheduled build on this host would "
                    "execute under them. Set them on the machine that runs builds.")
            from ctx.autonomy import AutonomyError, set_defaults
            try:
                result = set_defaults(
                    root,
                    trigger=payload.get("trigger") or None,
                    reach=payload.get("reach") or None,
                    max_builds_per_day=_opt_int(payload, "max_builds_per_day"),
                    build_minutes=_opt_int(payload, "build_minutes"),
                    max_tokens_per_build=_opt_int(payload, "max_tokens_per_build"),
                    max_cost_per_build_usd=_opt_float(payload, "max_cost_per_build_usd"),
                    max_spend_per_day_usd=_opt_float(payload, "max_spend_per_day_usd"),
                    max_spend_per_month_usd=_opt_float(payload, "max_spend_per_month_usd"),
                )
                result["ok"] = True
            except AutonomyError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/model":
            if shared_server(root):
                raise UiError(
                    "on a shared server, the model endpoint is read-only: "
                    "pointing base_url at another server would send the stored "
                    "key there, and the configured model drives every scheduled "
                    "build on this host. Set it on the machine that runs builds.")
            from ctx.models import ModelError, set_model
            try:
                m_kwargs: dict = {
                    "provider": payload.get("provider") or "",
                    "name": payload.get("name") or "",
                    "base_url": payload.get("base_url") or "",
                    "api_key": payload.get("api_key"),
                    "api_key_env": payload.get("api_key_env") or None,
                    "block": "reviewer" if payload.get("review") else "model",
                    "input_price": _opt_float(payload, "input_price"),
                    "output_price": _opt_float(payload, "output_price"),
                    "call_timeout": _opt_int(payload, "call_timeout"),
                    "context": _opt_int(payload, "context"),
                }
                mt = _opt_int(payload, "max_tokens")
                if mt is not None:
                    m_kwargs["max_tokens"] = mt
                if "prompt_caching" in payload and payload.get("prompt_caching") is not None:
                    m_kwargs["prompt_caching"] = str(payload.get("prompt_caching")).lower() in ("1", "true", "yes", "on")
                result = set_model(root, **m_kwargs)
                result["ok"] = True
            except ModelError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/model/test":
            from ctx.models import ModelError, test_model
            try:
                result = test_model(root, timeout=60)
            except ModelError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/model/bench":
            from ctx.bench import bench_model
            from ctx.models import ModelError
            role = str(payload.get("role") or "build").strip() or "build"
            timeout = _opt_int(payload, "timeout")
            suite = str(payload.get("suite") or "").strip()
            bench_kwargs: dict = {"role": role, "timeout": timeout}
            if suite:
                bench_kwargs["suite"] = suite
            if bool(payload.get("async")) and tasks is not None:
                task_id = tasks.start(
                    "model-bench", role,
                    lambda progress=None: bench_model(root, progress=progress, **bench_kwargs),
                )
                result = {"ok": True, "task": task_id, "task_id": task_id, "async": True}
            else:
                try:
                    result = bench_model(root, **bench_kwargs)
                except ModelError as exc:
                    raise UiError(str(exc)) from exc
        elif path == "/api/model/list":
            from ctx.models import ModelError, list_models
            try:
                result = list_models(root)
                result["ok"] = True
            except ModelError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/model/add":
            if shared_server(root):
                raise UiError(
                    "on a shared server, model profiles are read-only: "
                    "pointing base_url at another server or changing api_key_env "
                    "could leak host secrets or hijack scheduled builds. "
                    "Set them on the machine that runs builds.")
            from ctx.models import ModelError, add_model
            try:
                p_kwargs: dict = {
                    "provider": payload.get("provider") or "",
                    "name": payload.get("name") or "",
                    "base_url": payload.get("base_url") or "",
                    "api_key": payload.get("api_key"),
                    "api_key_env": payload.get("api_key_env") or None,
                    "input_price": _opt_float(payload, "input_price"),
                    "output_price": _opt_float(payload, "output_price"),
                    "call_timeout": _opt_int(payload, "call_timeout"),
                    "context": _opt_int(payload, "context"),
                }
                mt = _opt_int(payload, "max_tokens")
                if mt is not None:
                    p_kwargs["max_tokens"] = mt
                if "prompt_caching" in payload and payload.get("prompt_caching") is not None:
                    p_kwargs["prompt_caching"] = str(payload.get("prompt_caching")).lower() in ("1", "true", "yes", "on")
                result = add_model(root, payload.get("profile") or "", **p_kwargs)
                result["ok"] = True
            except ModelError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/model/remove":
            if shared_server(root):
                raise UiError(
                    "on a shared server, model profiles are read-only. "
                    "Edit them on the machine that runs builds.")
            from ctx.models import ModelError, remove_model
            try:
                result = remove_model(root, payload.get("profile") or "")
                result["ok"] = True
            except ModelError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/model/role":
            if shared_server(root):
                raise UiError(
                    "on a shared server, model role bindings are read-only. "
                    "Edit them on the machine that runs builds.")
            from ctx.models import ModelError, set_role
            try:
                result = set_role(root, payload.get("role") or "",
                                  payload.get("profile") or "")
                result["ok"] = True
            except ModelError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/settings":
            from ctx.config import ConfigError, choose, rotate_token
            try:
                if payload.get("rotate"):
                    token = rotate_token(root)
                    result = {"ok": True, "access_token": token}
                else:
                    target_mode = payload.get("deployment") or "single"
                    if shared_server(root) and target_mode != "multi":
                        raise UiError(
                            "on a shared server, deployment mode cannot be switched "
                            "to single-user from the cockpit.")
                    result = choose(root, target_mode)
                    result["ok"] = True
            except ConfigError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/actor/use":
            from ctx.actors import ActorError, use
            try:
                result = {"ok": True, "actor": use(root, payload.get("id") or "")}
            except ActorError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/account":
            from ctx.accounts import AccountError, add
            try:
                role = (payload.get("role") or "admin").strip().lower()
                shown = add(root, payload.get("name") or "", payload.get("actor") or "", role=role)
            except AccountError as exc:
                raise UiError(str(exc)) from exc
            result = {"ok": True, "name": (payload.get("name") or "").strip().lower(),
                      "role": role, "password": shown}
        elif path == "/api/account/role":
            from ctx.accounts import AccountError, set_role
            try:
                updated = set_role(root, payload.get("name") or "", payload.get("role") or "")
            except AccountError as exc:
                raise UiError(str(exc)) from exc
            result = {"ok": True, **updated}
        elif path == "/api/actor":
            result = add_actor(root, payload.get("title") or "", payload.get("kind") or "human")
        elif path == "/api/run/log":
            result = log_run(
                root,
                payload.get("factory") or "",
                payload.get("task") or "",
                payload.get("prompt_version") or "",
                output=payload.get("output"),
                verdict=payload.get("verdict") or "pending",
                project=payload.get("project") or None,
                mode=payload.get("mode") or "shadow",
            )
        elif path == "/api/task/cancel":
            tid = str(payload.get("id") or "").strip()
            if not tid:
                raise UiError("task id is required")
            snap = tasks.cancel(tid)
            if snap is None:
                raise UiError("task not found", 404)
            result = {"ok": True, "task": snap}
        elif path == "/api/run/file":
            result = file_run(root, payload.get("id"), payload.get("title"))
        elif path == "/api/factory/new":
            result = new_factory(root, payload.get("name") or "", payload.get("title") or "")
        elif path == "/api/factory/delete":
            result = delete_factory(root, payload.get("name") or "",
                                    force=bool(payload.get("force")))
        elif path == "/api/factory/watch":
            want_build = bool(payload.get("build"))
            want_publish = bool(payload.get("publish"))
            want_merge = bool(payload.get("merge"))
            workers = max(1, min(int(_opt_int(payload, "workers") or 1), 8))
            if want_publish or want_merge:
                _require_confirm(payload, "watch publish")
                _refuse_shared_remote(root)
            if want_build and bool(payload.get("async")):
                require_local_execution(root)
                task_id = tasks.start(
                    "watch",
                    f"workers={workers}",
                    lambda _progress=None: watch_now(root, True, publish=want_publish,
                                                     merge=want_merge, workers=workers),
                )
                result = {"ok": True, "task": task_id, "task_id": task_id, "async": True}
            else:
                result = watch_now(root, want_build, publish=want_publish,
                                   merge=want_merge, workers=workers)
        elif path == "/api/context/compact":
            require_local_execution(root)
            from ctx.events import EventError, compact_quarter
            dry_run = bool(payload.get("dry_run", True))
            if not dry_run:
                _require_confirm(payload, "quarterly history compaction")
            try:
                comp_kwargs: dict = {
                    "dry_run": dry_run,
                    "include_private": bool(payload.get("include_private")),
                }
                if payload.get("generate"):
                    comp_kwargs["generate"] = True
                result = compact_quarter(root, str(payload.get("quarter") or ""), **comp_kwargs)
            except EventError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/context/publish":
            require_local_execution(root)
            from ctx.stead_publish import SteadPublishError, publish_stead_dir
            raw_dir = str(payload.get("dir") or "").strip()
            target_dir = Path(raw_dir) if raw_dir else None
            try:
                pub_kwargs: dict = {"target_dir": target_dir}
                if payload.get("dry_run"):
                    pub_kwargs["dry_run"] = True
                result = publish_stead_dir(root, payload.get("repo") or "", **pub_kwargs)
            except SteadPublishError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/eval/run":
            result = check_evals(root, payload.get("factory") or "")
        elif path == "/api/eval/status":
            from ctx.models import ModelError, eval_status
            factory_name = payload.get("factory") or ""
            try:
                result = eval_status(root, factory_name, payload.get("version") or "")
            except ModelError as exc:
                raise UiError(str(exc)) from exc
            checks = check_evals(root, factory_name)
            result["spec_gates"] = checks["spec_gates"]
            result["check_problems"] = checks["problems"]
        elif path == "/api/wiki/action":
            result = wiki_action(root, payload.get("action") or "", payload)
        elif path == "/api/spec/approve":
            contribution = payload.get("contribution") or ""
            want_build = bool(payload.get("build"))
            if want_build:
                if payload.get("publish") or payload.get("merge"):
                    _require_confirm(payload, "build publish/merge")
                    _refuse_shared_remote(root)
                build_opts = (
                    _opt_int(payload, "max_minutes"),
                    _opt_int(payload, "max_tokens"),
                    _opt_float(payload, "max_cost"),
                    _opt_int(payload, "max_steps"),
                    _opt_int(payload, "wait_minutes"),
                    _opt_int(payload, "repair_rounds"),
                )
            result = approve_spec(root, contribution)
            if want_build:
                pub_opt = payload["publish"] if "publish" in payload else None
                started = build_task(
                    root, contribution,
                    build_opts[0], build_opts[1], build_opts[2], build_opts[3], tasks,
                    resume=bool(payload.get("resume")),
                    retry=bool(payload.get("retry")),
                    publish=pub_opt,
                    merge=bool(payload.get("merge")),
                    wait=bool(payload.get("wait")),
                    wait_minutes=build_opts[4],
                    repair_rounds=build_opts[5],
                    reach=payload.get("reach") or None,
                )
                result = {**result, **started}
        elif path == "/api/spec/acceptance":
            result = run_spec_acceptance(
                root, payload.get("contribution") or "",
                code_path=str(payload.get("path") or ""),
            )
        elif path == "/api/build":
            if payload.get("publish") or payload.get("merge"):
                _require_confirm(payload, "build publish/merge")
                _refuse_shared_remote(root)
            pub_opt = payload["publish"] if "publish" in payload else None
            result = build_task(
                root, payload.get("contribution") or "",
                _opt_int(payload, "max_minutes"),
                _opt_int(payload, "max_tokens"),
                _opt_float(payload, "max_cost"),
                _opt_int(payload, "max_steps"), tasks,
                resume=bool(payload.get("resume")),
                retry=bool(payload.get("retry")),
                publish=pub_opt,
                merge=bool(payload.get("merge")),
                wait=bool(payload.get("wait")),
                wait_minutes=_opt_int(payload, "wait_minutes"),
                repair_rounds=_opt_int(payload, "repair_rounds"),
                reach=payload.get("reach") or None,
            )
        elif path == "/api/repo/detect-checks":
            require_local_execution(root)
            from ctx import safety as _safety
            found = objects.find(root, "repo", payload.get("repo") or "")
            if found is None:
                raise UiError("repo not found", 404)
            _rpath, rmeta, _rbody = found
            raw_code = str(payload.get("code_path") or rmeta.get("code_path") or "").strip()
            result = _safety.detect_checks(Path(raw_code)) if raw_code else {
                "detected": False, "command": "", "stack": "",
                "reason": "set code_path first",
            }
        elif path == "/api/repair":
            require_local_execution(root)
            push = (not bool(payload.get("no_push"))) if "no_push" in payload else bool(payload.get("push", True))
            if push:
                _require_confirm(payload, "CI repair push")
                _refuse_shared_remote(root)
            contribution = payload.get("contribution") or ""
            from ctx.repair import RepairError, repair_ci
            if tasks is not None:
                def _run_repair(progress):
                    return repair_ci(root, contribution, push=push, progress=progress)
                tid = tasks.start("repair", contribution, _run_repair)
                result = {"ok": True, "task": tid}
            else:
                try:
                    result = repair_ci(root, contribution, push=push)
                except RepairError as exc:
                    raise UiError(str(exc)) from exc
        elif path == "/api/build/lock/remove":
            if shared_server(root):
                raise UiError(
                    "on a shared server, build locks are read-only. "
                    "Manage locks on the machine that runs builds.")
            result = clear_build_lock(root, payload.get("contribution") or "",
                                      force=bool(payload.get("force")))
        elif path == "/api/eval/judge":
            factory_name = payload.get("factory") or ""
            case_id = payload.get("case") or ""
            version = payload.get("version") or ""
            runs = payload.get("runs", 1)
            if bool(payload.get("async")) and tasks is not None:
                task_id = tasks.start(
                    "eval-judge", f"{factory_name}:{case_id}",
                    lambda _progress=None: judge_eval(root, factory_name, case_id, version, runs),
                )
                result = {"ok": True, "task": task_id, "task_id": task_id, "async": True}
            else:
                result = judge_eval(root, factory_name, case_id, version, runs)
        elif path == "/api/eval/replay":
            require_local_execution(root)
            from ctx.models import ModelError
            from ctx.pipeline_eval import PipelineEvalError, run_pipeline_evals
            factory_name = payload.get("factory") or "feature-builder"
            case_id = payload.get("case") or ""
            live = bool(payload.get("live"))
            role = str(payload.get("role") or "build")
            mode = str(payload.get("mode") or "auto")
            if bool(payload.get("async")) and tasks is not None:
                task_id = tasks.start(
                    "eval-replay", factory_name,
                    lambda progress=None: run_pipeline_evals(
                        root, factory_name, case_id=case_id, live=live, role=role,
                        mode=mode, progress=progress,
                    ),
                )
                result = {"ok": True, "task": task_id, "task_id": task_id, "async": True}
            else:
                try:
                    result = run_pipeline_evals(
                        root, factory_name, case_id=case_id, live=live, role=role, mode=mode,
                    )
                except (PipelineEvalError, ModelError) as exc:
                    raise UiError(str(exc)) from exc
        elif path == "/api/object/delete":
            result = delete_object(root, payload.get("type") or "",
                                   payload.get("id") or "", bool(payload.get("force")),
                                   tasks=tasks)
        elif path == "/api/prompt/promote":
            result = promote_prompt(root, payload.get("factory") or "",
                                    payload.get("version") or "")
        elif path == "/api/settings/ui":
            from ctx.config import ConfigError, save_ui_mode
            try:
                saved = save_ui_mode(root, str(payload.get("mode") or ""))
            except ConfigError as exc:
                raise UiError(str(exc)) from exc
            result = {"ok": True, "mode": saved}
        elif path == "/api/init":
            result = rebuild_index(root, reset=bool(payload.get("reset")))
        elif path == "/api/doctor/fix":
            result = doctor_fix(root, dry_run=bool(payload.get("dry_run")))
        elif path == "/api/gc":
            require_local_execution(root)
            from ctx.gc import GcError, collect_runs
            dry_run = bool(payload.get("dry_run", True))
            if not dry_run:
                _require_confirm(payload, "run-log pruning")
            older_than = _opt_int(payload, "older_than_days")
            keep_last = _opt_int(payload, "keep_last")
            try:
                result = collect_runs(
                    root,
                    older_than_days=30 if older_than is None else older_than,
                    keep_last=20 if keep_last is None else keep_last,
                    factory=str(payload.get("factory") or ""),
                    dry_run=dry_run,
                )
            except GcError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/backup":
            require_local_execution(root)
            from ctx.backup import BackupError, create_backup
            raw_out = str(payload.get("out") or "").strip()
            try:
                result = create_backup(
                    root,
                    out_path=Path(raw_out) if raw_out else None,
                    include_private=bool(payload.get("include_private", True)),
                )
            except BackupError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/hook":
            if payload.get("revoke"):
                result = hook_revoke(root)
            elif payload.get("create"):
                result = hook_new(root)
            else:
                result = hook_view(root)
        elif path == "/api/schedule":
            interval = payload.get("interval") or None
            watch = bool(payload.get("watch")) or bool(interval)
            merge = bool(payload.get("merge"))
            if payload.get("install"):
                if shared_server(root):
                    raise UiError(
                        "on a shared server, installing scheduled host jobs is "
                        "read-only. Install schedules on the machine that runs builds.")
                result = schedule_install(root, payload.get("project") or None,
                                          interval=interval, watch=watch, merge=merge)
            else:
                result = schedule_view(root, payload.get("project") or None,
                                       interval=interval, watch=watch, merge=merge)
        elif path == "/api/account/reset":
            result = reset_account(root, payload.get("name") or "")
        elif path == "/api/spec/draft":
            result = draft_spec_task(root, payload.get("contribution") or "",
                                     bool(payload.get("redraft")), tasks)
        elif path == "/api/spec/draft-all":
            result = draft_all_specs_task(root, tasks)
        elif path == "/api/review":
            result = review_task(root, payload.get("contribution") or "", tasks,
                                 require_independent=bool(payload.get("require_independent")))
        elif path == "/api/review/address":
            push = not bool(payload.get("no_push"))
            if push:
                _refuse_shared_remote(root, "address review push")
                _require_confirm(payload, "address review push")
            result = address_review_task(root, payload.get("contribution") or "",
                                         push, tasks)
        elif path == "/api/metrics/mark":
            result = metrics_mark(root, payload.get("record") or "",
                                  str(payload.get("correct")).lower() == "true",
                                  rule=payload.get("rule") or "")
        elif path == "/api/factory/stop":
            if shared_server(root):
                raise UiError("on a shared server, the build stop switch is read-only.")
            result = set_stopped(root, True)
        elif path == "/api/factory/start":
            if shared_server(root):
                raise UiError("on a shared server, the build stop switch is read-only.")
            result = set_stopped(root, False)
        elif path == "/api/factory/publish":
            _require_confirm(payload, "publish")
            result = publish_contribution(root, payload.get("contribution") or "")
        elif path == "/api/contribution/file":
            _require_confirm(payload, "file_issue")
            _refuse_shared_remote(root)
            from ctx.issue_file import IssueFileError, file_issue
            try:
                labels = payload.get("labels") if isinstance(payload.get("labels"), list) else []
                result = file_issue(root, payload.get("contribution") or "", labels=labels)
            except IssueFileError as exc:
                raise UiError(str(exc)) from exc
        elif path == "/api/factory/merge":
            _require_confirm(payload, "merge")
            result = merge_contribution(root, payload.get("contribution") or "",
                                        cleanup=bool(payload.get("cleanup")))
        elif path == "/api/factory/comment":
            _require_confirm(payload, "comment")
            result = comment_contribution(root, payload.get("contribution") or "",
                                          payload.get("pr_url") or "")
        else:
            raise UiError("not found", 404)
        return 200, _json(result), "application/json; charset=utf-8"
    except UiError as exc:
        return exc.status, _json({"error": str(exc)}), "application/json; charset=utf-8"


def _json(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


# Backward-compatible re-exports for callers and tests importing from ctx.ui.
from ctx.ui_server import (  # noqa: E402, F401
    ADMIN_ONLY_PATHS,
    CockpitHandler,
    CockpitServer,
    LOOPBACK,
    MAX_SESSIONS,
    RateLimiter,
    SESSION_TTL,
    _GATE_STYLE,
    _gate_page,
    check_permission,
    make_server,
    serve,
)
from ctx.ui_snapshot import (  # noqa: E402, F401
    _FLOW_ACTIONS,
    _accounts,
    _active_flow,
    _attention,
    _build_records,
    _comment_eligible,
    _contribution_flow,
    _current_actor,
    _deployment_view,
    _ensure_note_column,
    _factories,
    _factory_defaults,
    _flow,
    _flow_for,
    _hook_set,
    _inbox_preview,
    _is_authored_spec,
    _is_commented,
    _list,
    _merge_eligible,
    _model_providers,
    _model_view,
    _needs_welcome,
    _pipeline_contribs,
    _profiles_view,
    _project_rollup,
    _prompt_status,
    _published_flow,
    _repo_for,
    _runs,
    _spec_for_pr,
    _summary,
    _tags,
    _valid_build,
    _version,
    doctor_report,
    list_inbox,
    metrics_report,
    object_detail,
    run_detail,
    search_objects,
    snapshot,
    wiki_view,
)
