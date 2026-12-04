"""How far feature-builder may go. Settings only. No remote writes.

Two knobs:

- trigger: on-demand (a person picks one spec) or watch (a scheduler may
  pick up matching specs in that repo).
- reach: the ceiling. ghost, shadow, draft-pr, pr, or merge.

The ceiling is per repo. An install default can be ghost, shadow, draft-pr,
or pr. Merge is never inherited. A repo has to say merge itself. A run may
ask for less than the ceiling. It may not ask for more.

Ghost is the lowest rung: purely spec, docs, and a code plan for human
approval — the plan plus markdown spec/doc changes only. Zero code applied,
zero checks, zero remote writes.
"""

from __future__ import annotations

from pathlib import Path

from ctx import config, frontmatter, objects

TRIGGERS = ("on-demand", "watch")
REACHES = ("ghost", "shadow", "spec", "draft-pr", "pr", "merge")
INSTALL_REACHES = ("ghost", "shadow", "spec", "draft-pr", "pr")
UNIVERSAL_REACHES = ("observe", "spec", "build", "deliver")
REACH_ALIASES = {
    "observe": "shadow",
    "build": "pr",
    "deliver": "merge",
}
UNIVERSAL_LABELS = {
    "ghost": "observe (ghost)",
    "shadow": "observe",
    "spec": "spec",
    "draft-pr": "build (draft-pr)",
    "pr": "build",
    "merge": "deliver",
}
CLI_REACH_CHOICES = ("observe", "spec", "build", "deliver", "ghost", "shadow", "draft-pr", "pr", "merge")
CLI_INSTALL_REACH_CHOICES = ("observe", "spec", "build", "ghost", "shadow", "draft-pr", "pr")
_RANK = {name: i for i, name in enumerate(REACHES)}

_DOCS_EXTENSIONS = frozenset({".md", ".markdown", ".rst", ".txt"})


def normalize_reach(value: str | None) -> str:
    """Normalize universal (`observe/spec/build/deliver`) or legacy reach names."""
    raw = (value or "").strip().lower()
    return REACH_ALIASES.get(raw, raw)


def universal_label(reach: str) -> str:
    """Human-facing universal ladder label for a canonical reach value."""
    return UNIVERSAL_LABELS.get(normalize_reach(reach), reach)


def is_docs_only_path(rel_path: str) -> bool:
    """True when ``rel_path`` is allowed under the docs-only ``spec`` rung."""
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        return False
    lower = norm.lower()
    if lower.startswith(".stead/") or lower.startswith("docs/"):
        return True
    suffix = Path(lower).suffix
    return suffix in _DOCS_EXTENSIONS


def spec_rung_violations(paths: list[str]) -> list[str]:
    """Return any changed file paths that are not allowed at the ``spec`` rung."""
    return [p for p in paths if not is_docs_only_path(p)]


class AutonomyError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def factory_defaults(root: Path) -> dict:
    """Install preference. Merge in the file is ignored."""
    raw = config.read_raw(root).get("factory") or {}
    if not isinstance(raw, dict):
        raw = {}
    trigger = raw.get("trigger") if raw.get("trigger") in TRIGGERS else "on-demand"
    raw_reach = normalize_reach(raw.get("reach"))
    reach = raw_reach if raw_reach in INSTALL_REACHES else "shadow"
    try:
        builds = int(raw.get("max_builds_per_day", 3))
    except (TypeError, ValueError):
        builds = 3
    try:
        minutes = int(raw.get("build_minutes", 240))
    except (TypeError, ValueError):
        minutes = 240
    try:
        tokens = int(raw.get("max_tokens_per_build", 10_000_000))
    except (TypeError, ValueError):
        tokens = 10_000_000
    try:
        cost = float(raw.get("max_cost_per_build_usd", 0))
    except (TypeError, ValueError):
        cost = 0.0
    try:
        day_spend = float(raw.get("max_spend_per_day_usd", 0))
    except (TypeError, ValueError):
        day_spend = 0.0
    try:
        month_spend = float(raw.get("max_spend_per_month_usd", 0))
    except (TypeError, ValueError):
        month_spend = 0.0
    return {
        "trigger": trigger,
        "reach": reach,
        "max_builds_per_day": max(0, min(builds, 100)),
        "build_minutes": max(1, min(minutes, 1440)),
        "max_tokens_per_build": max(0, tokens),
        "max_cost_per_build_usd": max(0.0, cost),
        "max_spend_per_day_usd": max(0.0, day_spend),
        "max_spend_per_month_usd": max(0.0, month_spend),
    }


def set_defaults(root: Path, *, trigger: str | None = None, reach: str | None = None,
                 max_builds_per_day: int | None = None,
                 build_minutes: int | None = None,
                 max_tokens_per_build: int | None = None,
                 max_cost_per_build_usd: float | None = None,
                 max_spend_per_day_usd: float | None = None,
                 max_spend_per_month_usd: float | None = None) -> dict:
    current = factory_defaults(root)
    if trigger is not None:
        if trigger not in TRIGGERS:
            raise AutonomyError(f"invalid trigger {trigger!r}")
        current["trigger"] = trigger
    if reach is not None:
        norm = normalize_reach(reach)
        if norm == "merge":
            raise AutonomyError(
                "the install default cannot be merge/deliver. Set it on the repo.")
        if norm not in INSTALL_REACHES:
            raise AutonomyError(f"invalid reach {reach!r}")
        current["reach"] = norm
    if max_builds_per_day is not None:
        if max_builds_per_day < 0:
            raise AutonomyError("max_builds_per_day cannot be negative")
        current["max_builds_per_day"] = max_builds_per_day
    if build_minutes is not None:
        if build_minutes < 1:
            raise AutonomyError("build_minutes must be at least 1")
        current["build_minutes"] = build_minutes
    if max_tokens_per_build is not None:
        if max_tokens_per_build < 0:
            raise AutonomyError("max_tokens_per_build cannot be negative (0 = off)")
        current["max_tokens_per_build"] = max_tokens_per_build
    if max_cost_per_build_usd is not None:
        if max_cost_per_build_usd < 0:
            raise AutonomyError("max_cost_per_build_usd cannot be negative (0 = off)")
        current["max_cost_per_build_usd"] = max_cost_per_build_usd
    if max_spend_per_day_usd is not None:
        if max_spend_per_day_usd < 0:
            raise AutonomyError("max_spend_per_day_usd cannot be negative (0 = off)")
        current["max_spend_per_day_usd"] = max_spend_per_day_usd
    if max_spend_per_month_usd is not None:
        if max_spend_per_month_usd < 0:
            raise AutonomyError("max_spend_per_month_usd cannot be negative (0 = off)")
        current["max_spend_per_month_usd"] = max_spend_per_month_usd
    config.save_factory(root, current)
    return current


def effective(root: Path, repo_meta: dict) -> dict:
    """Ceiling for one repo. Merge only when this file says merge."""
    defaults = factory_defaults(root)
    trigger = repo_meta.get("trigger") if repo_meta.get("trigger") in TRIGGERS else defaults["trigger"]
    explicit = normalize_reach(repo_meta.get("reach"))
    if explicit == "merge":
        ceiling, merge_explicit = "merge", True
    elif explicit in REACHES:
        ceiling, merge_explicit = explicit, False
    else:
        ceiling, merge_explicit = defaults["reach"], False
    return {
        "trigger": trigger,
        "ceiling": ceiling,
        "universal": universal_label(ceiling),
        "merge_explicit": merge_explicit,
        "trigger_explicit": repo_meta.get("trigger") in TRIGGERS,
        "reach_explicit": explicit in REACHES,
    }


def permit(policy: dict, requested: str | None) -> str:
    """Return the reach this run may use. Raises if it is above the ceiling."""
    asked = normalize_reach(requested) if requested else policy["ceiling"]
    if asked not in REACHES:
        raise AutonomyError(f"invalid reach {requested or asked!r}")
    if _RANK[asked] > _RANK[policy["ceiling"]]:
        raise AutonomyError(
            f"reach {asked} is above this repo's ceiling {policy['ceiling']}. "
            "Lower the request, or raise the ceiling on the repo. "
            "Merge is never inherited.")
    if asked == "merge" and not policy["merge_explicit"]:
        raise AutonomyError("merge must be set on the repo. It is not inherited.")
    return asked


def repo_auto_publish(root: Path, contribution: str) -> bool:
    """Whether a build of this contribution should open a PR on success.

    Shared by both CLI (`stead build`) and cockpit (`ui.build_task`). True only
    when the repo opts in with `auto_publish: true` AND its reach ceiling allows
    publishing (`spec`, `draft-pr`, `pr`, or `merge`)."""
    found = objects.find(root, "contribution", contribution)
    if found is None:
        return False
    repo = objects.find(root, "repo", found[1].get("repo") or "")
    if repo is None:
        return False
    _repo_path, repo_meta, _repo_body = repo
    from ctx import safety
    if not safety.truthy(repo_meta.get("auto_publish")):
        return False
    ceiling = effective(root, repo_meta)["ceiling"]
    return ceiling in ("spec", "draft-pr", "pr", "merge")


_IMMUTABLE_REPO_KEYS = {"id", "type", "created"}


def validate_max_diff_lines(raw) -> int | None:
    """Parse a non-negative max_diff_lines cap; 0 or blank returns None (disabled)."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise AutonomyError("max_diff_lines must be a non-negative integer")
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = int(text)
    except ValueError as exc:
        raise AutonomyError("max_diff_lines must be a non-negative integer") from exc
    if val < 0:
        raise AutonomyError("max_diff_lines must be a non-negative integer")
    return None if val == 0 else val


def set_repo(root: Path, repo_id: str, *, trigger: str | None = None,
             reach: str | None = None, code_path: str | None = None,
             extra: dict | None = None) -> dict:
    found = objects.find(root, "repo", repo_id)
    if found is None:
        raise AutonomyError(f"repo not found: {repo_id}")
    path, meta, body = found
    if trigger is not None:
        if trigger not in TRIGGERS:
            raise AutonomyError(f"invalid trigger {trigger!r}")
        meta["trigger"] = trigger
    if reach is not None:
        norm = normalize_reach(reach)
        if norm not in REACHES:
            raise AutonomyError(f"invalid reach {reach!r}")
        meta["reach"] = norm
    prev_code_path = str(meta.get("code_path") or "").strip()
    detected_url = ""
    detected_branch = ""
    if code_path is not None:
        target = Path(code_path).expanduser()
        if not target.is_dir():
            raise AutonomyError(f"code_path is not a directory: {code_path}")
        if target.resolve() == root.resolve():
            raise AutonomyError("code_path must be the project checkout, not this Stead repo")
        meta["code_path"] = str(target.resolve())
        extra_keys = {str(k).strip() for k in (extra or {})}
        from ctx.onboard import detect_git_remote_metadata
        detected = detect_git_remote_metadata(target)
        if "url" not in extra_keys and not meta.get("url") and detected.get("url"):
            meta["url"] = detected["url"]
            detected_url = detected["url"]
        if "default_branch" not in extra_keys and not meta.get("default_branch") and detected.get("default_branch"):
            meta["default_branch"] = detected["default_branch"]
            detected_branch = detected["default_branch"]
    for key, value in (extra or {}).items():
        key_s = str(key).strip()
        if key_s in _IMMUTABLE_REPO_KEYS:
            raise AutonomyError(f"cannot modify immutable field {key_s!r}")
        if key_s == "trigger" and value is not None and str(value) not in TRIGGERS:
            raise AutonomyError(f"invalid trigger {value!r}")
        if key_s == "reach" and value is not None:
            norm = normalize_reach(str(value))
            if norm not in REACHES:
                raise AutonomyError(f"invalid reach {value!r}")
            value = norm
        if key_s == "checks_cache_volumes":
            from ctx import isolation
            try:
                parsed_cv = isolation.validate_cache_volumes(value)
            except isolation.IsolationError as exc:
                raise AutonomyError(str(exc)) from exc
            value = [f"{v}:{d}" for v, d in parsed_cv] if parsed_cv else None
        if key_s == "worktree_setup":
            val_s = "" if value is None else str(value).strip()
            value = val_s or None
        if key_s == "max_diff_lines":
            parsed_mdl = validate_max_diff_lines(value)
            value = str(parsed_mdl) if parsed_mdl is not None else None
        if key_s == "tracker":
            from ctx.tracker import TRACKER_KINDS
            val_s = "" if value is None else str(value).strip().lower()
            if val_s not in TRACKER_KINDS:
                raise AutonomyError(f"invalid tracker {value!r} (expected linear, jira, or none)")
            value = None if val_s in ("", "none") else val_s
        if key_s == "tracker_url":
            from ctx.tracker import TrackerError, validate_tracker_url
            val_s = "" if value is None else str(value).strip()
            if not val_s:
                value = None
            else:
                try:
                    value = validate_tracker_url(val_s)
                except TrackerError as exc:
                    raise AutonomyError(str(exc)) from exc
        if key_s == "tracker_project":
            from ctx.tracker import TrackerError, validate_tracker_project
            val_s = "" if value is None else str(value).strip()
            if not val_s:
                value = None
            else:
                try:
                    value = validate_tracker_project(val_s)
                except TrackerError as exc:
                    raise AutonomyError(str(exc)) from exc
        if value is None:
            meta.pop(key_s, None)
        else:
            meta[key_s] = value
    if trigger is None and reach is None and code_path is None and not extra:
        raise AutonomyError("nothing to set")
    from datetime import date
    from ctx.actors import stamp
    meta["updated"] = date.today().isoformat()
    stamp(root, meta)
    path.write_text(frontmatter.dumps(meta, body), encoding="utf-8")
    from ctx import db
    if db.db_path(root).exists():
        conn = db.connect(root)
        try:
            db.index_repo(conn, root, path, meta, meta["updated"])
            conn.commit()
        finally:
            conn.close()
    imported_docs = 0
    new_code = str(meta.get("code_path") or "").strip()
    if new_code and not prev_code_path and Path(new_code).is_dir():
        import importlib
        try:
            cfg = importlib.import_module("ctx.config").wiki_config(root)
            if cfg.get("auto_sync", True):
                ws_mod = importlib.import_module("ctx.wiki_sync")
                if ws_mod.discover_repo_docs(Path(new_code), max_files=1):
                    imp = ws_mod.import_wiki(root, repo_ref=meta.get("id", path.stem))
                    imported_docs = int(imp.get("imported_count") or 0)
        except (ImportError, OSError, ValueError):
            imported_docs = 0
    if not imported_docs:
        objects._trigger_wiki_sync(root, "repo", meta)
    out = effective(root, meta)
    if detected_url:
        out["detected_url"] = detected_url
    if detected_branch:
        out["detected_branch"] = detected_branch
    if imported_docs:
        out["imported_docs"] = imported_docs
    return out
