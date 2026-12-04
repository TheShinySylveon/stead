"""Shared command handlers and validation choices for the CLI and cockpit."""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from ctx import db, factory, frontmatter, objects, sync

TASK_STATUSES = ("to-do", "doing", "done", "blocked")
REPO_KINDS = ("own", "oss")
REPO_STATUSES = ("active", "paused", "archived")
CONTRIB_KINDS = ("issue", "pr")
CONTRIB_ROLES = ("author", "assignee", "reviewer")
CONTRIB_STATES = ("open", "closed", "merged")
CONTRIB_CI = ("pending", "pass", "fail", "none")
CONTRIB_REVIEW = ("requested", "approved", "changes", "none")
CONTRIB_METHODS = factory.CONTRIB_METHODS  # builtin | spec-kit (single source of truth)
SPEC_PROFILES = factory.SPEC_PROFILES  # standard | micro (single source of truth)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "task"


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _info(msg: str) -> None:
    """Status feedback to stderr, keeping stdout for the command's actual
    output (tables, JSON, report text)."""
    print(msg, file=sys.stderr)


def cmd_task_add(root: Path, title: str, project: str, status: str = "to-do") -> int:
    db.require_db(root)
    if status not in TASK_STATUSES:
        raise SystemExit(f"invalid status {status!r}; choose from {TASK_STATUSES}")
    proj = objects.find(root, "project", project)
    if proj is None:
        raise SystemExit(f"project not found: {project!r} — create it in context/projects/ first")
    project_id = proj[1]["id"]

    slug = _slugify(title)
    task_id, n = f"task-{slug}", 2
    while (root / "context" / "tasks" / f"{task_id.removeprefix('task-')}.md").exists():
        task_id, n = f"task-{slug}-{n}", n + 1
    stem = task_id.removeprefix("task-")

    today = date.today().isoformat()
    meta = {"id": task_id, "type": "task", "title": title,
            "created": today, "updated": today, "status": status, "project": project_id}
    from ctx.actors import stamp
    stamp(root, meta)
    path = root / "context" / "tasks" / f"{stem}.md"
    objects.write_object(root, "task", path, meta, f"# {title}\n")

    conn = db.connect(root)
    try:
        conn.execute(
            "INSERT INTO tasks (id, title, project, status, path, created, updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (task_id, title, project_id, status, _rel(root, path), today, today))
        conn.commit()
    finally:
        conn.close()
    _info(f"added {task_id} [{status}] -> {_rel(root, path)}")
    return 0


def cmd_task_set(root: Path, task_id: str, status: str) -> int:
    db.require_db(root)
    if status not in TASK_STATUSES:
        raise SystemExit(f"invalid status {status!r}; choose from {TASK_STATUSES}")
    found = objects.find(root, "task", task_id)
    if found is None:
        raise SystemExit(f"task not found: {task_id!r}")
    path, meta, body = found
    meta["status"] = status
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    objects.write_object(root, "task", path, meta, body)

    conn = db.connect(root)
    try:
        conn.execute("UPDATE tasks SET status = ?, updated = ? WHERE id = ?",
                     (status, meta["updated"], meta["id"]))
        conn.commit()
    finally:
        conn.close()
    print(f"{meta['id']} -> {status} (file + index updated)")
    return 0


_KNOWN_SLUG_HOSTS = frozenset({"github.com", "gitlab.com", "codeberg.org"})


def _repo_slug(title: str, url: str | None) -> str:
    if not url:
        return _slugify(title)
    url = url.strip()
    host = ""
    path = ""
    authority, separator, location = url.partition(":")
    if separator and "://" not in url and "@" in authority:
        host = authority.rsplit("@", 1)[-1].lower()
        path = location.strip("/")
    elif separator and authority.lower() in _KNOWN_SLUG_HOSTS:
        host = authority.lower()
        path = location.strip("/")
    else:
        try:
            remote = urlsplit(url if "://" in url or url.startswith("//") else f"//{url}")
            host = (remote.hostname or "").lower()
            path = remote.path.strip("/")
        except ValueError:
            return _slugify(title)
    if host not in _KNOWN_SLUG_HOSTS:
        return _slugify(title)
    parts = [p for p in path.removesuffix(".git").split("/") if p]
    if host == "gitlab.com":
        if len(parts) >= 2 and all(re.fullmatch(r"[A-Za-z0-9_.-]+", p) for p in parts):
            return _slugify("-".join(parts))
    elif len(parts) == 2 and re.fullmatch(r"[A-Za-z0-9_-]+", parts[0]) and re.fullmatch(r"[A-Za-z0-9_.-]+", parts[1]):
        return _slugify(f"{parts[0]}-{parts[1]}")
    return _slugify(title)


def cmd_repo_add(root: Path, title: str, url: str | None = None, kind: str = "oss",
                 status: str = "active", default_branch: str | None = None,
                 contributing: str | None = None, notes: str | None = None) -> int:
    db.require_db(root)
    if kind not in REPO_KINDS:
        raise SystemExit(f"invalid kind {kind!r}; choose from {REPO_KINDS}")
    if status not in REPO_STATUSES:
        raise SystemExit(f"invalid status {status!r}; choose from {REPO_STATUSES}")
    slug = _repo_slug(title, url)
    n = 2
    while (root / "context" / "repos" / f"{slug}.md").exists():
        slug, n = f"{_repo_slug(title, url)}-{n}", n + 1
    repo_id = f"repo-{slug}"
    today = date.today().isoformat()
    meta = {"id": repo_id, "type": "repo", "title": title,
            "created": today, "updated": today, "status": status, "kind": kind}
    for key, value in (("url", url), ("default_branch", default_branch),
                       ("contributing", contributing), ("notes", notes)):
        if value:
            meta[key] = value
    from ctx.actors import stamp
    stamp(root, meta)
    path = root / "context" / "repos" / f"{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(frontmatter.dumps(meta, f"# {title}\n"), encoding="utf-8")

    conn = db.connect(root)
    try:
        db.index_repo(conn, root, path, meta, today)
        conn.commit()
    finally:
        conn.close()
    objects._trigger_wiki_sync(root, "repo", meta)
    _info(f"added {repo_id} [{kind}] -> {_rel(root, path)}")
    return 0


def cmd_contribution_add(root: Path, title: str, repo: str, kind: str, number: int,
                         url: str | None = None, role: str = "author",
                         state: str = "open", ci: str = "none",
                         review: str = "none", method: str = "spec-kit",
                         profile: str = "standard") -> int:
    db.require_db(root)
    profile_norm = (profile or "standard").strip().lower()
    for label, value, allowed in (("kind", kind, CONTRIB_KINDS),
                                  ("role", role, CONTRIB_ROLES),
                                  ("state", state, CONTRIB_STATES),
                                  ("ci", ci, CONTRIB_CI),
                                  ("review", review, CONTRIB_REVIEW),
                                  ("method", method, CONTRIB_METHODS),
                                  ("profile", profile_norm, SPEC_PROFILES)):
        if value not in allowed:
            raise SystemExit(f"invalid {label} {value!r}; choose from {allowed}")
    found = objects.find(root, "repo", repo)
    if found is None:
        raise SystemExit(f"repo not found: {repo!r} — add it with `stead repo add` first")
    _rpath, rmeta, _rbody = found
    repo_id = rmeta["id"]
    if number == 0:
        n = 1
        while True:
            stem = f"{repo_id.removeprefix('repo-')}-{kind}-local-{n}"
            path = root / "context" / "contributions" / f"{stem}.md"
            if not path.exists():
                break
            n += 1
    else:
        stem = f"{repo_id.removeprefix('repo-')}-{kind}-{number}"
        path = root / "context" / "contributions" / f"{stem}.md"
        if path.exists():
            raise SystemExit(f"contribution already exists: contribution-{stem} "
                             "— use `stead contribution set` to update it")
    if not url and rmeta.get("url") and number > 0:
        url = f"{rmeta['url'].rstrip('/')}/{'pull' if kind == 'pr' else 'issues'}/{number}"
    today = date.today().isoformat()
    meta = {"id": f"contribution-{stem}", "type": "contribution", "title": title,
            "created": today, "updated": today, "repo": repo_id, "kind": kind,
            "number": number, "role": role, "state": state, "ci": ci,
            "review": review, "method": method, "visibility": "public"}
    if profile_norm != "standard":
        meta["profile"] = profile_norm
    if url:
        meta["url"] = url
    from ctx.actors import stamp
    stamp(root, meta)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(frontmatter.dumps(meta, f"# {title}\n"), encoding="utf-8")

    conn = db.connect(root)
    try:
        db.index_contribution(conn, root, path, meta, today)
        conn.commit()
    finally:
        conn.close()
    objects._trigger_wiki_sync(root, "contribution", meta)
    _info(f"added contribution-{stem} [{kind} #{number}, {role}] -> {_rel(root, path)}")
    return 0


def cmd_contribution_set(root: Path, contrib_id: str, state: str | None = None,
                         ci: str | None = None, review: str | None = None,
                         role: str | None = None, method: str | None = None,
                         acceptance: str | None = None,
                         depends_on: str | list[str] | None = None,
                         profile: str | None = None) -> int:
    from ctx import plan_paths

    db.require_db(root)
    updates: dict = {}
    profile_norm = profile.strip().lower() if profile is not None else None
    for label, value, allowed in (("state", state, CONTRIB_STATES),
                                  ("ci", ci, CONTRIB_CI),
                                  ("review", review, CONTRIB_REVIEW),
                                  ("role", role, CONTRIB_ROLES),
                                  ("method", method, CONTRIB_METHODS),
                                  ("profile", profile_norm, SPEC_PROFILES)):
        if value is not None:
            if value not in allowed:
                raise SystemExit(f"invalid {label} {value!r}; choose from {allowed}")
            updates[label] = value
    acceptance_val = acceptance.strip() if acceptance is not None else None
    if depends_on is not None:
        updates["depends_on"] = plan_paths.normalize_depends_on(depends_on)
    if not updates and acceptance_val is None:
        raise SystemExit("nothing to set — pass at least one of "
                         "--state/--ci/--review/--role/--method/--profile/--acceptance/--depends-on")
    found = objects.find(root, "contribution", contrib_id)
    if found is None:
        raise SystemExit(f"contribution not found: {contrib_id!r}")
    path, meta, body = found
    if "depends_on" in updates:
        cid = str(meta.get("id") or path.stem)
        edges: dict[str, list[str]] = {}
        for _op, ometa, _obody in objects.iter_objects(root, "contribution"):
            oid = str(ometa.get("id") or "")
            if oid:
                edges[oid] = plan_paths.normalize_depends_on(ometa.get("depends_on"))
        edges[cid] = list(updates["depends_on"])
        cycle = plan_paths.detect_dependency_cycle(edges)
        if cycle is not None:
            raise SystemExit(f"dependency cycle in depends_on: {' -> '.join(cycle)}")
    for k, v in updates.items():
        if k == "depends_on" and not v:
            meta.pop("depends_on", None)
        else:
            meta[k] = v
    if acceptance_val is not None:
        if acceptance_val == "":
            meta.pop("acceptance", None)
        else:
            meta["acceptance"] = acceptance_val
    meta["updated"] = date.today().isoformat()
    from ctx.actors import stamp
    stamp(root, meta)
    path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")

    conn = db.connect(root)
    try:
        db.index_contribution(conn, root, path, meta, meta["updated"])
        conn.commit()
    finally:
        conn.close()
    objects._trigger_wiki_sync(root, "contribution", meta)
    parts: list[str] = []
    for k, v in updates.items():
        if isinstance(v, list):
            parts.append(f"{k}={','.join(v)}")
        else:
            parts.append(f"{k}={v}")
    if acceptance_val is not None:
        parts.append("acceptance=<set>" if acceptance_val else "acceptance=<cleared>")
    changed = ", ".join(parts)
    print(f"{meta['id']} -> {changed} (file + index updated)")
    return 0


def cmd_sync_github(root: Path, author: str = "@me", limit: int = 30,
                    offline: bool = False, *, digest: bool = False,
                    repos: list[str] | None = None, all_repos: bool = False,
                    remember: bool = False, inbound_prs: bool = False) -> int:
    from ctx import config
    try:
        chosen = config.check_repos(repos or [])
        if remember:
            if not chosen and not all_repos:
                raise SystemExit("--remember needs --repo OWNER/NAME (to save a scope) "
                                 "or --all-repos (to clear it)")
            config.save_sync_repos(root, chosen)
            print("saved sync scope: " + (", ".join(chosen) if chosen else "every repo"))
    except config.ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    scope = chosen if chosen else ([] if all_repos else None)
    sync_kwargs = {"inbound_prs": True} if inbound_prs else {}
    result = sync.sync_github(root, author=author, limit=limit, offline=offline,
                              repos=scope, **sync_kwargs)
    if result.get("repos_scope"):
        print("scope: " + ", ".join(result["repos_scope"]))
    if result["offline"]:
        print(f"sync github --offline: no network used; re-indexed local cache "
              f"({result['repos']} repos, {result['contributions']} contributions)")
    else:
        print(f"sync github: fetched {result['fetched']} items via gh (read-only); "
              f"{result['new']} new, {result['updated']} updated contribution files")
        if inbound_prs:
            print(f"inbound PRs synced: {int(result.get('inbound_prs') or 0)}")
        print(f"index now: {result['repos']} repos, {result['contributions']} contributions")
    changed = (int(result.get("new") or 0) + int(result.get("updated") or 0)
               + int(result.get("reconciled_prs") or 0))
    if digest and changed:
        print("cache changed. assembling the digest. nothing is posted.")
        return cmd_digest(root)
    if digest:
        print("cache unchanged. digest not assembled.")
        return 0
    print("next: python -m stead factory run --factory weekly-contribution-digest --shadow")
    return 0


def cmd_digest(root: Path, live: bool = False, *, generate: bool = False) -> int:
    mode = "live" if live else "shadow"
    info = _maybe_draft(root, factory.assemble_digest(root, mode=mode), generate)
    c = info["counts"]
    print(f"run {info['run_id']} recorded [{mode}] — {info['factory']} "
          f"prompt {info['prompt_version']}")
    print(f"bundle: {c['contributions']} contributions across {c['repos']} repos "
          f"(PRs in flight: {c['prs_in_flight']}, reviews awaiting: {c['reviews_awaiting']}, "
          f"claimed issues: {c['claimed_issues']}, CI flags: {c['ci_flags']})")
    print(f"run dir: {info['run_dir']}/ (bundle.md, prompt.md, run.json)")
    _print_draft(info, generate)
    return 0


def cmd_prompt_promote(root: Path, factory_name: str, version: str) -> int:
    db.require_db(root)
    if not version.startswith("v"):
        version = "v" + version
    prompt_path = root / "factories" / factory_name / "prompts" / f"{version}.md"
    if not prompt_path.exists():
        raise SystemExit(f"prompt file missing: {_rel(root, prompt_path)} — write it before promoting")
    from ctx.models import promotion_comparison, record_promotion_comparison
    comparison = promotion_comparison(root, factory_name, version)
    if comparison["blocked"]:
        reasons = [
            f"{c['id']} ({c['outcome'].replace('_', ' ')})"
            for c in comparison["cases"] if c["blocked"]
        ]
        against = f" against {comparison['previous_version']}" if comparison["previous_version"] else ""
        raise SystemExit(
            f"refusing to promote {version}{against}. Blocking evals: {', '.join(reasons)}")
    expected_prev = comparison["previous_version"]
    conn = db.connect(root)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT version FROM prompt_versions "
            "WHERE factory = ? AND status = 'production' LIMIT 1",
            (factory_name,),
        ).fetchone()
        current_prod = str(row[0]) if row else ""
        if current_prod != expected_prev and current_prod != version:
            conn.rollback()
            raise SystemExit(
                f"refusing to promote {version}: production version changed "
                f"concurrently ({expected_prev or 'none'} -> {current_prod or 'none'}). "
                "Re-run promotion to compare against the new baseline."
            )
        conn.execute(
            "UPDATE prompt_versions SET status = 'retired' "
            "WHERE factory = ? AND status = 'production'", (factory_name,))
        conn.execute(
            "INSERT INTO prompt_versions (factory, version, status, path, created) "
            "VALUES (?, ?, 'production', ?, ?) "
            "ON CONFLICT(factory, version) DO UPDATE SET status = 'production'",
            (factory_name, version, _rel(root, prompt_path), date.today().isoformat()))
        conn.commit()
    except BaseException:
        try:
            conn.rollback()
        except Exception:
            pass  # connection may already be rolled back or closed
        raise
    finally:
        conn.close()
    recorded = record_promotion_comparison(root, comparison)
    prev = comparison["previous_version"]
    suffix = f" (compared vs {prev}, recorded: {recorded})" if prev else f" (recorded: {recorded})"
    _info(f"{factory_name}: {version} is now production{suffix}")
    return 0


RUN_MODES = ("shadow", "live")
RUN_VERDICTS = ("pending", "approved", "rejected", "pass", "fail")


def log_run(root: Path, factory_name: str, task_ref: str, prompt_version: str,
            *, output: str | None = None, verdict: str = "pending",
            project: str | None = None, mode: str = "shadow") -> dict:
    """Record a factory run in state.db. Shared by CLI and cockpit."""
    factory_name = (factory_name or "").strip()
    task_ref = (task_ref or "").strip()
    prompt_version = (prompt_version or "").strip()
    if not factory_name or not task_ref or not prompt_version:
        raise ValueError("factory, task, and prompt version are required")
    mode = (mode or "shadow").strip()
    if mode not in RUN_MODES:
        raise ValueError(f"invalid mode: {mode!r} (expected one of {', '.join(RUN_MODES)})")
    verdict = (verdict or "pending").strip()
    if verdict not in RUN_VERDICTS:
        raise ValueError(f"invalid verdict: {verdict!r} (expected one of {', '.join(RUN_VERDICTS)})")
    project_val = (project or "").strip() or None
    output_val = output if output else None
    db.require_db(root)
    conn = db.connect(root)
    try:
        cur = conn.execute(
            "INSERT INTO runs (factory, task_ref, project, prompt_version, mode, output, verdict, created) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (factory_name, task_ref, project_val, prompt_version, mode,
             output_val, verdict, db.utcnow()))
        conn.commit()
        run_id = cur.lastrowid
    finally:
        conn.close()
    return {"ok": True, "id": run_id, "factory": factory_name, "task": task_ref,
            "project": project_val, "prompt_version": prompt_version,
            "verdict": verdict, "mode": mode}


def _model_timeout(root: Path, what: str) -> SystemExit:
    """A clean exit for a model call that ran past its call_timeout."""
    from ctx import models
    seconds = models.public_model(root)["call_timeout"]
    return SystemExit(
        f"the model did not reply within {seconds}s, so {what} stopped. Raise the "
        "limit with `stead model set ... --call-timeout SECONDS` or use a faster "
        "model, then run it again.")


def _maybe_draft(root: Path, info: dict, generate: bool) -> dict:
    if not generate:
        return info
    from ctx import models
    try:
        text = models.draft(root, info["assembled_prompt"])
    except models.ModelError as exc:
        raise SystemExit(str(exc)) from exc
    except TimeoutError as exc:
        raise _model_timeout(root, "the draft") from exc
    return factory.write_output(root, info, text, source="model")


def _print_draft(info: dict, generate: bool, *, coding: bool = False) -> None:
    if generate and info.get("output_path"):
        print(f"draft: {info['output_path']}")
        print("draft only — nothing posted, pushed, or merged")
        if info.get("mode") == "live":
            print("recorded as live. That still does not open a pull request.")
        return
    if coding:
        print("no model call, no remote writes — hand prompt.md to a coding agent, "
              "or rerun with --generate")
    else:
        print("no model call — hand prompt.md to any agent, or rerun with --generate")
    print(f"  python -m stead run log --factory {info['factory']} --task "
          f"{info.get('contribution') or info.get('project') or info.get('task_ref') or 'contributions'} "
          f"--prompt-version {info['prompt_version']} --output TEXT --verdict approved|rejected")
    print("\n--- assembled prompt ---\n")
    print(info["assembled_prompt"])
