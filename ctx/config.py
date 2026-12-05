"""Deployment settings. Not the knowledge store.

Single-user (default) binds the cockpit to loopback. Multi-user is a deployed
process, normally the Docker image, and it will not start without an access
token. The token lives in the environment or in gitignored stead.json. It is
never written into context markdown.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

DEPLOYMENTS = ("single", "multi")
ACTOR_KINDS = ("human", "agent")
CONFIG_NAME = "stead.json"
ENV_DEPLOYMENT = "STEAD_DEPLOYMENT"
ENV_BIND = "STEAD_BIND"
ENV_PORT = "STEAD_PORT"
ENV_TOKEN = "STEAD_ACCESS_TOKEN"
ENV_HOOK = "STEAD_HOOK_TOKEN"
ENV_ROOT = "STEAD_ROOT"
ENV_CONFIG_DIR = "STEAD_CONFIG_DIR"
USER_WORKSPACE_FILE = "workspace.json"


class ConfigError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def config_path(root: Path) -> Path:
    return root / CONFIG_NAME


def read_raw(root: Path) -> dict:
    path = config_path(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"could not read {CONFIG_NAME}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{CONFIG_NAME} must be a JSON object")
    return data


def load(root: Path) -> dict:
    data = read_raw(root)
    if not data:
        return {"deployment": "single", "bind": "127.0.0.1", "port": 8765}
    deployment = data.get("deployment") or "single"
    if deployment not in DEPLOYMENTS:
        raise ConfigError(f"invalid deployment {deployment!r}")
    return {
        "deployment": deployment,
        "bind": data.get("bind") or ("0.0.0.0" if deployment == "multi" else "127.0.0.1"),
        "port": int(data.get("port") or 8765),
        "access_token": data.get("access_token") or "",
    }


def _cfg_lock(root: Path):
    from ctx.util import file_lock
    return file_lock(root / ".stead.json.lock")


def _write_config(root: Path, payload: dict) -> None:
    from ctx.util import atomic_write_json
    atomic_write_json(config_path(root), payload, mode=0o600, prefix=".stead-cfg-")


def save(root: Path, data: dict) -> None:
    with _cfg_lock(root):
        current = read_raw(root)
        deployment = data.get("deployment") or "single"
        if deployment not in DEPLOYMENTS:
            raise ConfigError(f"invalid deployment {deployment!r}")
        token = data.get("access_token") or ""
        if deployment == "multi" and not token:
            raise ConfigError("a multi-user deployment needs an access token")
        payload = {
            "deployment": deployment,
            "bind": "0.0.0.0" if deployment == "multi" else "127.0.0.1",
            "port": int(data.get("port") or 8765),
            "access_token": token,
        }
        for key in ("model", "reviewer", "models", "roles", "factory", "sync", "ui", "notify", "embeddings", "otel", "chatops", "wiki"):
            value = data[key] if key in data else current.get(key)
            if isinstance(value, dict) and value:
                payload[key] = value
        actor = data["actor"] if "actor" in data else current.get("actor")
        if isinstance(actor, str) and actor:
            payload["actor"] = actor
        hook = data["hook_token"] if "hook_token" in data else current.get("hook_token")
        if isinstance(hook, str) and hook:
            payload["hook_token"] = hook
        _write_config(root, payload)


def hook_token(root: Path) -> str:
    """Webhook secret. Env wins. Never written into context markdown."""
    chosen = os.environ.get(ENV_HOOK, "").strip()
    if chosen:
        return chosen
    raw = read_raw(root).get("hook_token") or ""
    return raw.strip() if isinstance(raw, str) else ""


def set_hook_token(root: Path) -> str:
    """Create a webhook token. Does not drop other settings. Returns it once."""
    token = secrets.token_urlsafe(24)
    with _cfg_lock(root):
        current = read_raw(root)
        current["hook_token"] = token
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return token


def clear_hook_token(root: Path) -> bool:
    """Revoke and disable the stored webhook token in stead.json."""
    with _cfg_lock(root):
        current = read_raw(root)
        had = bool(current.pop("hook_token", ""))
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return had


def save_actor(root: Path, actor_id: str) -> None:
    """Remember who is writing. Does not drop deployment or model settings."""
    with _cfg_lock(root):
        current = read_raw(root)
        current["actor"] = actor_id
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)


UI_MODES = ("simplified", "advanced")
UI_THEMES = ("system", "dark", "light")


def ui_mode(root: Path) -> str:
    """Cockpit view mode: 'simplified' (core workflow) or 'advanced' (all 10 views)."""
    block = read_raw(root).get("ui")
    raw = str(block.get("mode") or "").strip().lower() if isinstance(block, dict) else ""
    return raw if raw in UI_MODES else "simplified"


def save_ui_mode(root: Path, mode: str) -> str:
    """Persist the cockpit view mode ('simplified' or 'advanced') atomically."""
    chosen = (mode or "").strip().lower()
    if chosen not in UI_MODES:
        raise ConfigError(f"invalid ui mode {mode!r} (expected simplified or advanced)")
    with _cfg_lock(root):
        current = read_raw(root)
        ui_block = dict(current.get("ui") or {}) if isinstance(current.get("ui"), dict) else {}
        ui_block["mode"] = chosen
        current["ui"] = ui_block
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return chosen


def ui_theme(root: Path) -> str:
    """Cockpit color theme preference: 'system', 'dark', or 'light'."""
    block = read_raw(root).get("ui")
    raw = str(block.get("theme") or "").strip().lower() if isinstance(block, dict) else ""
    return raw if raw in UI_THEMES else "system"


def save_ui_theme(root: Path, theme: str) -> str:
    """Persist the cockpit theme ('system', 'dark', or 'light') atomically."""
    chosen = (theme or "").strip().lower()
    if chosen not in UI_THEMES:
        raise ConfigError(f"invalid ui theme {theme!r} (expected system, dark, or light)")
    with _cfg_lock(root):
        current = read_raw(root)
        ui_block = dict(current.get("ui") or {}) if isinstance(current.get("ui"), dict) else {}
        ui_block["theme"] = chosen
        current["ui"] = ui_block
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return chosen


def onboarding_dismissed(root: Path) -> bool:
    """Whether the user dismissed the Cockpit Getting Started checklist."""
    block = read_raw(root).get("ui")
    return bool(block.get("onboarding_dismissed")) if isinstance(block, dict) else False


def save_onboarding_dismissed(root: Path, dismissed: bool) -> bool:
    """Persist whether the Cockpit Getting Started checklist is dismissed."""
    val = bool(dismissed)
    with _cfg_lock(root):
        current = read_raw(root)
        ui_block = dict(current.get("ui") or {}) if isinstance(current.get("ui"), dict) else {}
        ui_block["onboarding_dismissed"] = val
        current["ui"] = ui_block
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return val


def demo_state(root: Path) -> dict:
    """Return {'enabled': bool, 'files': list[str]} for demo-seeded workspaces."""
    block = read_raw(root).get("ui")
    if not isinstance(block, dict):
        return {"enabled": False, "files": []}
    enabled = bool(block.get("demo_mode"))
    raw_files = block.get("demo_files")
    files = [str(f) for f in raw_files if isinstance(f, str) and f.strip()] if isinstance(raw_files, list) else []
    return {"enabled": enabled, "files": files}


def save_demo_state(root: Path, enabled: bool, files: list[str] | None = None) -> dict:
    """Persist demo mode flag and tracked demo file list atomically."""
    clean_files = [str(f) for f in (files or []) if isinstance(f, str) and f.strip()]
    with _cfg_lock(root):
        current = read_raw(root)
        ui_block = dict(current.get("ui") or {}) if isinstance(current.get("ui"), dict) else {}
        if enabled:
            ui_block["demo_mode"] = True
            ui_block["demo_files"] = clean_files
        else:
            ui_block.pop("demo_mode", None)
            ui_block.pop("demo_files", None)
        current["ui"] = ui_block
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return {"enabled": bool(enabled), "files": clean_files if enabled else []}


def wiki_config(root: Path) -> dict:
    """Return auto-wiki & Obsidian integration settings from stead.json."""
    block = read_raw(root).get("wiki")
    if not isinstance(block, dict):
        return {
            "auto_sync": True,
            "obsidian_vault": "",
            "obsidian_vault_name": "",
            "architecture_map": True,
        }
    auto_sync = True if "auto_sync" not in block else bool(block.get("auto_sync"))
    arch_map = True if "architecture_map" not in block else bool(block.get("architecture_map"))
    vault = str(block.get("obsidian_vault") or "").strip()
    vault_name = str(block.get("obsidian_vault_name") or "").strip()
    return {
        "auto_sync": auto_sync,
        "obsidian_vault": vault,
        "obsidian_vault_name": vault_name,
        "architecture_map": arch_map,
    }


def save_wiki_config(
    root: Path,
    *,
    auto_sync: bool | None = None,
    obsidian_vault: str | None = None,
    clear_obsidian_vault: bool = False,
    obsidian_vault_name: str | None = None,
    architecture_map: bool | None = None,
) -> dict:
    """Persist auto-wiki & Obsidian settings in stead.json atomically."""
    cur = wiki_config(root)
    next_auto = cur["auto_sync"] if auto_sync is None else bool(auto_sync)
    next_arch = cur["architecture_map"] if architecture_map is None else bool(architecture_map)
    next_vault = cur["obsidian_vault"]
    next_vname = cur["obsidian_vault_name"]

    if clear_obsidian_vault:
        next_vault = ""
        next_vname = ""
    elif obsidian_vault is not None:
        raw_v = str(obsidian_vault).strip()
        if not raw_v:
            next_vault = ""
        else:
            cand = Path(raw_v).expanduser()
            if cand.is_symlink():
                raise ConfigError(f"Obsidian vault path cannot be a symbolic link: {cand}")
            if not cand.is_dir():
                raise ConfigError(f"Obsidian vault path is not a directory: {cand}")
            next_vault = str(cand.resolve())
            if not next_vname and obsidian_vault_name is None:
                next_vname = cand.resolve().name

    if obsidian_vault_name is not None:
        next_vname = str(obsidian_vault_name).strip()[:120]

    block = {
        "auto_sync": next_auto,
        "obsidian_vault": next_vault,
        "obsidian_vault_name": next_vname,
        "architecture_map": next_arch,
    }
    with _cfg_lock(root):
        current = read_raw(root)
        current["wiki"] = block
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return block


def user_config_dir() -> Path:
    """Per-user config directory for cross-workspace defaults (e.g. default root)."""
    override = os.environ.get(ENV_CONFIG_DIR, "").strip()
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        return base / "stead"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "stead"


def _read_user_workspace_data() -> dict:
    path = user_config_dir() / USER_WORKSPACE_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_user_workspace_data(data: dict) -> None:
    cfg_dir = user_config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    from ctx.util import atomic_write_json
    atomic_write_json(
        cfg_dir / USER_WORKSPACE_FILE,
        data,
        mode=0o600,
        prefix=".stead-ws-",
    )


def default_workspace_path() -> Path | None:
    """Read the saved default workspace directory, or None if unset/missing."""
    data = _read_user_workspace_data()
    raw = str(data.get("default_root") or "").strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    return candidate.resolve() if candidate.is_dir() else None


def recent_workspaces() -> list[str]:
    """Return up to 6 recently used existing workspace directories."""
    data = _read_user_workspace_data()
    raw = data.get("recent_roots")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = str(item or "").strip()
        if not s:
            continue
        p = Path(s).expanduser()
        if p.is_dir():
            rp = str(p.resolve())
            if rp not in out:
                out.append(rp)
    return out[:6]


def record_recent_workspace(workspace: Path) -> list[str]:
    """Prepend ``workspace`` to the user's recent workspaces list (capped at 6)."""
    resolved = Path(workspace).expanduser().resolve()
    if not resolved.is_dir():
        return recent_workspaces()
    data = _read_user_workspace_data()
    recents = [r for r in recent_workspaces() if r != str(resolved)]
    recents.insert(0, str(resolved))
    data["recent_roots"] = recents[:6]
    _write_user_workspace_data(data)
    return data["recent_roots"]


def save_default_workspace(workspace: Path, *, create: bool = False) -> Path:
    """Persist a default workspace root in the user's config directory."""
    resolved = Path(workspace).expanduser().resolve()
    if create and not resolved.exists():
        try:
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigError(f"could not create workspace directory {resolved}: {exc}") from exc
    if not resolved.is_dir():
        raise ConfigError(
            f"workspace path is not a directory: {resolved} (create it first or pass --create)"
        )
    data = _read_user_workspace_data()
    recents = [r for r in recent_workspaces() if r != str(resolved)]
    recents.insert(0, str(resolved))
    data["default_root"] = str(resolved)
    data["recent_roots"] = recents[:6]
    _write_user_workspace_data(data)
    return resolved


def clear_default_workspace() -> bool:
    """Clear the saved default workspace root (preserving recent workspaces)."""
    data = _read_user_workspace_data()
    had = bool(data.pop("default_root", ""))
    if not had:
        return False
    if data.get("recent_roots"):
        _write_user_workspace_data(data)
    else:
        path = user_config_dir() / USER_WORKSPACE_FILE
        try:
            path.unlink()
        except OSError:
            pass  # best-effort cleanup if the file was already removed
    return True


def _looks_like_workspace(directory: Path) -> bool:
    """True if directory appears to be an initialized Stead workspace."""
    return (directory / CONFIG_NAME).is_file() or (directory / "state.db").is_file()


def is_existing_workspace(directory: Path) -> bool:
    """True if directory looks like an existing Stead workspace (including a cloned context/ repo)."""
    return _looks_like_workspace(directory) or (directory / "context").is_dir()


def open_existing_workspace(workspace: str | Path, *, save_default: bool = True) -> dict:
    """Validate and open an existing Stead workspace directory (bootstrapping state.db if cloned)."""
    raw = str(workspace or "").strip()
    if not raw:
        raise ConfigError("workspace path is required")
    resolved = Path(raw).expanduser().resolve()
    if not resolved.is_dir():
        raise ConfigError(f"workspace folder not found: {resolved}")
    if not is_existing_workspace(resolved):
        raise ConfigError(
            f"{resolved} does not look like an existing Stead workspace "
            "(no context/, state.db, or stead.json found)"
        )
    if not (resolved / "state.db").is_file():
        from ctx import db, factory
        factory.seed_builtin_factories(resolved)
        db.init_db(resolved)
    if save_default:
        save_default_workspace(resolved)
    else:
        record_recent_workspace(resolved)
    saved = default_workspace_path()
    return {
        "ok": True,
        "root": str(resolved),
        "default_root": str(saved) if saved else "",
        "is_default": bool(saved and saved == resolved),
        "recent_roots": recent_workspaces(),
    }


def _is_empty_source_checkout(directory: Path) -> bool:
    """True if directory is the Stead source repo itself with no user projects."""
    is_src = (
        (directory / "ctx" / "cli.py").is_file()
        and (directory / "pyproject.toml").is_file()
        and (directory / "stead" / "__main__.py").is_file()
    )
    if not is_src:
        return False
    projects_dir = directory / "context" / "projects"
    return not projects_dir.is_dir() or not any(projects_dir.glob("*.md"))


def resolve_root(explicit: str | None = None, *, cwd: Path | None = None) -> tuple[Path, str]:
    """Resolve the active Stead workspace root and its provenance.

    Precedence:
      1. Explicit `--root` flag (source: 'flag')
      2. `STEAD_ROOT` environment variable (source: 'env')
      3. Upward walk from cwd for `stead.json` or `state.db` (source: 'walk')
      4. Saved user default workspace in user_config_dir() (source: 'default')
      5. Current working directory (source: 'cwd')
    """
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve(), "flag"
    env_raw = os.environ.get(ENV_ROOT, "").strip()
    if env_raw:
        return Path(env_raw).expanduser().resolve(), "env"
    start = (cwd or Path.cwd()).expanduser().resolve()
    saved = default_workspace_path()
    for candidate in (start, *start.parents):
        if _looks_like_workspace(candidate):
            if saved is not None and saved != candidate and _is_empty_source_checkout(candidate):
                continue
            return candidate, "walk"
    if saved is not None:
        return saved, "default"
    return start, "cwd"


def save_factory(root: Path, factory: dict) -> None:
    """Write the install factory preference without dropping other settings."""
    with _cfg_lock(root):
        current = read_raw(root)
        current["factory"] = factory
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)


_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def check_repos(repos: list[str]) -> list[str]:
    """OWNER/NAME names, deduplicated case-insensitively, in the given order."""
    seen: dict[str, str] = {}
    for raw in repos:
        name = str(raw).strip().strip("/")
        if name.lower().startswith("https://github.com/"):
            name = name[len("https://github.com/"):].strip("/")
        if not _REPO_RE.match(name):
            raise ConfigError(f"not a GitHub repo name: {raw!r}. Use OWNER/NAME.")
        seen.setdefault(name.lower(), name)
    return list(seen.values())


def sync_repos(root: Path) -> list[str]:
    """The saved `sync github` scope: [] means every repo."""
    block = read_raw(root).get("sync")
    repos = block.get("repos") if isinstance(block, dict) else None
    if not isinstance(repos, list):
        return []
    try:
        return check_repos(repos)
    except ConfigError:
        return []


def save_sync_repos(root: Path, repos: list[str]) -> list[str]:
    """Save (or, with [], clear) the `sync github` scope. Keeps other settings."""
    chosen = check_repos(repos)
    with _cfg_lock(root):
        current = read_raw(root)
        if chosen:
            current["sync"] = {"repos": chosen}
        else:
            current.pop("sync", None)
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)
    return chosen


def save_model(root: Path, model: dict, block: str = "model") -> None:
    """Write one model block without dropping the other settings."""
    with _cfg_lock(root):
        current = read_raw(root)
        current[block] = model
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)


def save_blocks(root: Path, **blocks) -> None:
    """Write (or, with an empty value, remove) top-level blocks such as `models`
    and `roles`, without dropping the other settings."""
    with _cfg_lock(root):
        current = read_raw(root)
        for key, value in blocks.items():
            if value is None or (isinstance(value, dict | list) and not value):
                current.pop(key, None)
            else:
                current[key] = value
        current.setdefault("deployment", "single")
        current.setdefault("bind", "127.0.0.1")
        current.setdefault("port", 8765)
        current.setdefault("access_token", "")
        _write_config(root, current)


def effective(root: Path, *, deploy: bool = False) -> dict:
    """What this process should do. Env and --deploy override the file.

    A normal local `stead ui` stays on loopback even if stead.json says multi.
    The Docker image sets STEAD_DEPLOYMENT=multi. `stead ui --deploy` is the
    explicit local switch.
    """
    file_cfg = load(root)
    env_mode = os.environ.get(ENV_DEPLOYMENT, "").strip()
    if env_mode and env_mode not in DEPLOYMENTS:
        raise ConfigError(f"invalid {ENV_DEPLOYMENT} {env_mode!r}")
    if env_mode == "multi" or deploy:
        deployment = "multi"
    elif env_mode == "single":
        deployment = "single"
    else:
        deployment = "single"
    token = os.environ.get(ENV_TOKEN, "").strip() or file_cfg.get("access_token") or ""
    from ctx.accounts import AccountError, count
    try:
        people = count(root)
    except AccountError as exc:
        raise ConfigError(str(exc)) from exc
    if deployment == "multi" and not token and people < 1:
        raise ConfigError(
            "multi-user mode needs a person account, or STEAD_ACCESS_TOKEN "
            "until the first account exists. "
            "python -m stead account add --name NAME --actor ACTOR")
    port_raw = os.environ.get(ENV_PORT, "").strip()
    port = int(port_raw) if port_raw else int(file_cfg.get("port") or 8765)
    bind = os.environ.get(ENV_BIND, "").strip()
    if not bind:
        bind = "0.0.0.0" if deployment == "multi" else "127.0.0.1"
    return {"deployment": deployment, "bind": bind, "port": port, "access_token": token}


def public_view(root: Path) -> dict:
    """Settings the cockpit may show. Never includes the token."""
    file_cfg = load(root)
    return {
        "deployment": file_cfg["deployment"],
        "bind": file_cfg["bind"],
        "port": file_cfg["port"],
        "token_set": bool(file_cfg.get("access_token")),
    }


def choose(root: Path, deployment: str) -> dict:
    """Record single or multi. Multi generates a token if one is missing.

    Returns the token only when it was just created. Callers must show it
    once and not write it into markdown.
    """
    if deployment not in DEPLOYMENTS:
        raise ConfigError(f"invalid deployment {deployment!r}")
    current = load(root)
    created = ""
    token = current.get("access_token") or ""
    if deployment == "multi" and not token:
        created = secrets.token_urlsafe(24)
        token = created
    if deployment == "single":
        token = ""
    save(root, {"deployment": deployment, "access_token": token, "port": current.get("port") or 8765})
    view = public_view(root)
    if created:
        view["access_token"] = created
    return view


def rotate_token(root: Path) -> str:
    current = load(root)
    if current["deployment"] != "multi":
        raise ConfigError("set deployment to multi before rotating the access token")
    token = secrets.token_urlsafe(24)
    save(root, {**current, "access_token": token})
    return token
