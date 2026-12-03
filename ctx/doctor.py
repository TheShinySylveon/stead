"""Lint the context store. Hand edits should fail loudly, not silently.

The frontmatter reader is a flat YAML subset with no schema. `stead doctor`
checks the parts a reader would otherwise discover at the worst moment: a
malformed block, a missing id, a relation that points at nothing, a duplicate
id, a date that is not a date.
"""

from __future__ import annotations

from datetime import date
import importlib.util
from pathlib import Path
import re
import sqlite3

from ctx import frontmatter, plan_paths
from ctx.objects import TYPE_DIRS

REQUIRED = ("id", "type", "title", "created", "updated")
STATUSES = {
    "task": {"to-do", "doing", "done", "blocked"},
    "project": {"active", "paused", "done"},
    "document": {"active", "draft", "superseded", "rejected"},
    "repo": {"active", "paused", "archived"},
    "contribution": {"open", "closed", "merged"},
}
REQUIRED_RELATIONS = {"task": ("project",), "contribution": ("repo",)}
OPTIONAL_RELATIONS = {"document": ("project",), "meeting": ("project",)}
_OPTIONAL_EXTRAS: dict[str, tuple[str, ...]] = {
    "rag": ("sqlite_vec", "fastembed"),
    "code": ("tree_sitter", "tree_sitter_language_pack"),
    "security": ("cryptography",),
    "live": ("websockets", "watchfiles"),
}


def optional_capabilities() -> dict[str, dict]:
    """Check which optional ``stead[...]`` capability extras are installed."""
    caps: dict[str, dict] = {}
    for extra, modules in _OPTIONAL_EXTRAS.items():
        packages = {mod: importlib.util.find_spec(mod) is not None for mod in modules}
        caps[extra] = {
            "available": all(packages.values()),
            "packages": packages,
            "install": f"pip install 'stead[{extra}]'",
        }
    return caps


def run(root: Path, *, drift: bool = False, repo: str | None = None) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    ids: dict[str, Path] = {}
    known: dict[str, Path] = {}
    id_cache: dict[str, set[str]] = {}
    contrib_edges: dict[str, list[str]] = {}
    contrib_paths: dict[str, str] = {}
    checked = 0
    for otype, folder_name in TYPE_DIRS.items():
        folder = root / "context" / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            checked += 1
            relative = path.relative_to(root).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
                meta, body = frontmatter.parse(text)
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                errors.append(_issue(relative, f"cannot read frontmatter: {exc}"))
                continue
            if not meta:
                errors.append(_issue(relative, "no frontmatter block", otype))
                continue
            identifier = str(meta.get("id") or "")
            for key in REQUIRED:
                if not str(meta.get(key) or "").strip():
                    errors.append(_issue(relative, f"missing {key}", otype, identifier))
            if meta.get("type") and meta.get("type") != otype:
                errors.append(_issue(
                    relative, f"type is {meta.get('type')!r}, folder is {otype!r}", otype, identifier))
            if identifier:
                if identifier in ids:
                    errors.append(_issue(
                        relative, f"duplicate id {identifier} (also {ids[identifier]})", otype, identifier))
                ids[identifier] = path
                known[identifier] = path
            for key in ("created", "updated"):
                value = str(meta.get(key) or "")
                if value and not _is_date(value):
                    errors.append(_issue(relative, f"{key} is not an ISO date: {value!r}", otype, identifier))
            status_key = "state" if otype == "contribution" else "status"
            status = meta.get(status_key)
            if status and otype in STATUSES and status not in STATUSES[otype]:
                warnings.append(_issue(relative, f"unusual {status_key} {status!r}", otype, identifier))
            for relation in REQUIRED_RELATIONS.get(otype, ()):
                target = str(meta.get(relation) or "")
                if not target:
                    errors.append(_issue(relative, f"missing {relation} relation", otype, identifier))
                elif target not in id_cache.setdefault(relation, _all_ids(root, relation)):
                    errors.append(_issue(
                        relative, f"{relation} points at missing object {target!r}", otype, identifier))
            for relation in OPTIONAL_RELATIONS.get(otype, ()):
                target = str(meta.get(relation) or "")
                if target and target not in id_cache.setdefault(relation, _all_ids(root, relation)):
                    errors.append(_issue(
                        relative, f"{relation} points at missing object {target!r}", otype, identifier))
            if not body.strip():
                warnings.append(_issue(relative, "empty body", otype, identifier))
            if otype == "contribution":
                body_sha = str(meta.get("body_sha") or "")
                upstream = str(meta.get("upstream_body_sha") or "")
                if body_sha and upstream and body_sha != upstream:
                    warnings.append(_issue(
                        relative, "the synced issue changed after it was stored "
                                  "(body_sha != upstream_body_sha)", otype, identifier))
                raw_tags = meta.get("tags") or []
                if isinstance(raw_tags, str):
                    raw_tags = [raw_tags]
                tag_set = {str(t).lower() for t in raw_tags}
                if tag_set & {"stead-build", "feature-spec"}:
                    raw_profile = str(meta.get("profile") or "").strip()
                    profile = (raw_profile or "standard").lower()
                    if raw_profile and profile not in {"standard", "micro"}:
                        warnings.append(_issue(
                            relative, f"unusual profile {raw_profile!r}", otype, identifier))
                    spec_sha = str(meta.get("spec_sha") or "")
                    if not spec_sha:
                        warnings.append(_issue(relative, "no spec_sha (unapproved)", otype, identifier))
                    elif spec_sha != _body_hash(body, str(meta.get("acceptance") or ""), profile=profile):
                        warnings.append(_issue(
                            relative, "body changed (spec_sha mismatch)", otype, identifier))
                deps = plan_paths.normalize_depends_on(meta.get("depends_on"))
                if deps:
                    known_contribs = id_cache.setdefault("contribution", _all_ids(root, "contribution"))
                    for dep_id in deps:
                        if dep_id not in known_contribs:
                            errors.append(_issue(
                                relative,
                                f"depends_on points at missing contribution {dep_id!r}",
                                otype,
                                identifier,
                            ))
                    if identifier:
                        contrib_edges[identifier] = deps
                        contrib_paths[identifier] = relative
            if otype == "repo":
                from ctx import safety
                preflight = safety.check_isolation_preflight(meta)
                for msg in preflight["issues"]:
                    warnings.append(_issue(relative, msg, otype, identifier))
                raw_code = str(meta.get("code_path") or "").strip()
                if raw_code and Path(raw_code).is_dir():
                    for msg in safety.runner_warnings(Path(raw_code), meta):
                        warnings.append(_issue(relative, msg, otype, identifier))
    remaining_edges = {k: list(v) for k, v in contrib_edges.items()}
    while remaining_edges:
        cycle = plan_paths.detect_dependency_cycle(remaining_edges)
        if cycle is None:
            break
        anchor = cycle[0]
        errors.append(_issue(
            contrib_paths.get(anchor, "context/contributions"),
            f"dependency cycle in depends_on: {' -> '.join(cycle)}",
            "contribution",
            anchor,
        ))
        cycle_nodes = set(cycle)
        remaining_edges = {
            k: [d for d in v if d not in cycle_nodes]
            for k, v in remaining_edges.items()
            if k not in cycle_nodes
        }
    report: dict = {
        "checked": checked,
        "errors": errors,
        "warnings": warnings,
        "optional_capabilities": optional_capabilities(),
    }
    if drift:
        from ctx import drift as drift_mod
        drift_items = drift_mod.check_drift(root, repo_id=repo)
        report["drift"] = drift_items
        for item in drift_items:
            warn = {
                "path": item["path"],
                "message": f"[{item['kind']}] {item['message']}",
                "kind": item["kind"],
            }
            if item.get("repo"):
                warn["repo"] = item["repo"]
            warnings.append(warn)
    return report


def _all_ids(root: Path, otype: str) -> set[str]:
    folder = root / "context" / TYPE_DIRS.get(otype, "")
    if not folder.is_dir():
        return set()
    found = set()
    for path in folder.glob("*.md"):
        try:
            meta, _body = frontmatter.parse(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if meta.get("id"):
            found.add(str(meta["id"]))
    return found


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value[:10])
    except ValueError:
        return False
    return len(value) == 10


def _issue(path: str, message: str, otype: str = "", obj_id: str = "") -> dict:
    item = {"path": path, "message": message}
    if otype:
        item["type"] = otype
    if obj_id:
        item["id"] = obj_id
    return item


def _body_hash(body: str, acceptance: str = "", *, profile: str = "standard") -> str:
    """The approval hash `spec_sha` stores. Delegates to `ctx.spec.body_hash`
    so doctor flags exactly what approval would flag."""
    from ctx.spec import body_hash
    return body_hash(body, acceptance, profile=profile)


def _infer_title(body: str, path: Path) -> str:
    """Derive a title from the first Markdown H1 heading, or fall back to filename stem."""
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            heading = re.sub(r"\s+#+\s*$", "", stripped[2:].strip()).strip()
            if heading:
                return heading
    return path.stem


def _patch_frontmatter(raw_text: str, updates: dict[str, str]) -> str:
    """Patch only the frontmatter block in place, preserving comments, key order,
    line endings, and exact body bytes."""
    lines = raw_text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return raw_text
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    eol = "\r\n" if lines[0].endswith("\r\n") else "\n"

    fm_lines = list(lines[1:end])
    remaining = dict(updates)
    for idx, raw in enumerate(fm_lines):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            continue
        if ":" not in stripped:
            continue
        key, _, _val = stripped.partition(":")
        key = key.strip()
        if key in remaining:
            fm_lines[idx] = f"{key}: {frontmatter._fmt_scalar(remaining.pop(key))}{eol}"

    for key, val in remaining.items():
        fm_lines.append(f"{key}: {frontmatter._fmt_scalar(val)}{eol}")

    return "".join([lines[0], *fm_lines, *lines[end:]])


def fix(root: Path, *, dry_run: bool = False, drift: bool = False,
        repo: str | None = None) -> dict:
    """Safely repair mechanical frontmatter/index drift without altering semantic content.

    Only fills:
    - missing or blank ``updated:`` -> today's ISO date
    - missing ``type:`` -> singular type from the object's parent folder
    - missing ``title:`` -> first ``# Heading`` or filename stem
    - rebuilds ``state.db`` via ``db.init_db(root)`` (preserving runs) when missing
      or when any markdown file was repaired (and not ``dry_run``).

    Never alters ``id:``, ``created:``, body text, or broken relations.
    """
    from ctx import db

    today = date.today().isoformat()
    fixed: list[dict] = []

    for otype, folder_name in TYPE_DIRS.items():
        folder = root / "context" / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            relative = path.relative_to(root).as_posix()
            try:
                raw_text = path.read_bytes().decode("utf-8")
                meta, body = frontmatter.parse(raw_text)
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            if not meta:
                continue

            changes: list[str] = []
            updates: dict[str, str] = {}
            if not str(meta.get("updated") or "").strip():
                updates["updated"] = today
                changes.append(f"updated={today}")
            if not str(meta.get("type") or "").strip():
                updates["type"] = otype
                changes.append(f"type={otype}")
            if not str(meta.get("title") or "").strip():
                inferred = _infer_title(body, path)
                updates["title"] = inferred
                changes.append(f"title={inferred!r}")

            if changes:
                fixed.append({"path": relative, "changes": changes})
                if not dry_run:
                    patched = _patch_frontmatter(raw_text, updates)
                    path.write_bytes(patched.encode("utf-8"))

    db_missing = not db.db_path(root).exists()
    reindexed = False
    reindex_error = ""
    if not dry_run and (db_missing or fixed):
        try:
            db.init_db(root)
            reindexed = True
        except (KeyError, ValueError, OSError, sqlite3.Error) as exc:
            reindexed = False
            reindex_error = str(exc)

    report = run(root, drift=drift, repo=repo)
    if reindex_error:
        report["errors"].append(_issue("state.db", f"index rebuild failed: {reindex_error}"))

    return {
        "ok": True,
        "dry_run": dry_run,
        "fixed": fixed,
        "reindexed": reindexed,
        "report": report,
    }


def render_fix(result: dict) -> str:
    lines: list[str] = []
    prefix = "would fix" if result.get("dry_run") else "fixed"
    fixed = result.get("fixed") or []
    if fixed:
        for item in fixed:
            lines.append(f"{prefix}   {item['path']}: {', '.join(item['changes'])}")
    else:
        lines.append("no safe fixes needed")
    if result.get("reindexed"):
        lines.append("reindexed state.db")
    lines.append(render(result["report"]))
    return "\n".join(lines)


def render(report: dict) -> str:
    lines = [f"checked {report['checked']} objects"]
    for issue in report["errors"]:
        lines.append(f"error   {issue['path']}: {issue['message']}")
    for issue in report["warnings"]:
        lines.append(f"warning {issue['path']}: {issue['message']}")
    if not report["errors"] and not report["warnings"]:
        lines.append("no problems found")
    else:
        lines.append(f"{len(report['errors'])} error(s), "
                     f"{len(report['warnings'])} warning(s)")
    return "\n".join(lines)
