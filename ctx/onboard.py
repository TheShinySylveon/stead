"""Onboard a project: context project, repo record, and the initial constitution.

Spec Kit (`specify`) is an external tool, like `gh`. This module may run
`specify init` when it is on PATH and a code directory was given. It never
imports specify, and onboarding still succeeds without it (the constitution
is written here either way). No network, no push, no pull request.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from ctx import factory

INTEGRATIONS = ("claude", "copilot", "gemini", "codex", "generic")
DEFAULT_INTEGRATION = "claude"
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


class OnboardError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "item"


def _alloc(root: Path, otype: str, title: str) -> tuple[str, Path]:
    from ctx import objects
    slug = _slugify(title)
    folder = root / "context" / objects.TYPE_DIRS[otype]
    folder.mkdir(parents=True, exist_ok=True)
    object_id, n = f"{otype}-{slug}", 2
    while (folder / f"{object_id.removeprefix(otype + '-')}.md").exists():
        object_id, n = f"{otype}-{slug}-{n}", n + 1
    return object_id, folder / f"{object_id.removeprefix(otype + '-')}.md"


def _https_or_empty(url: str | None) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    if not (url.startswith("https://") or url.startswith("http://localhost")):
        raise OnboardError("url must be an https URL")
    return url


def code_directory(root: Path, raw: str | None) -> Path | None:
    """A project's own directory. Not this context repo, and not a parent of it."""
    if not (raw or "").strip():
        return None
    target = Path(raw).expanduser().resolve()
    if not target.is_dir():
        raise OnboardError(f"code path is not a directory: {target}")
    context = root.resolve()
    if target == context or context in target.parents or target in context.parents:
        raise OnboardError(
            "code path must be the project's own directory, not the context "
            "repo and not a parent of it")
    return target


def specify_argv(integration: str, script: str) -> list[str]:
    return [
        "specify", "init", "--here", "--force", "--non-interactive",
        "--ignore-agent-tools", "--integration", integration, "--script", script,
    ]


def _script_type() -> str:
    return "ps" if sys.platform == "win32" else "sh"


def run_specify(target: Path, integration: str) -> dict:
    """Run specify init in target. Missing binary is a skip, not a failure."""
    command = specify_argv(integration, _script_type())
    exe = shutil.which("specify")
    if exe is None:
        return {"status": "skipped", "command": " ".join(command),
                "detail": "specify is not on PATH. The constitution is in context/. "
                          "Install specify-cli and rerun, or keep method builtin."}
    try:
        from ctx import safety
        proc = subprocess.run(
            [exe, *command[1:]], cwd=target, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180, check=False,
            env=safety.environment({}))
    except subprocess.TimeoutExpired:
        return {"status": "failed", "command": " ".join(command),
                "detail": "specify init timed out after 180s. Context objects were still written."}
    detail = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0:
        return {"status": "failed", "command": " ".join(command),
                "detail": detail or f"specify init exited {proc.returncode}"}
    return {"status": "ran", "command": " ".join(command),
            "detail": "scaffolded .specify/ in the code directory. No push."}


def _constitution(title: str, kind: str, method: str, today: str, project_id: str,
                  repo_id: str) -> str:
    place = ("This is your repo. Commit `.specify/` if you want the Spec Kit "
             "trail visible in git." if kind == "own" else
             "This is an upstream repo. Keep `.specify/` in the local clone. "
             "Do not commit or push it unless the maintainers ask.")
    return f"""# Constitution — {title}

Planning baseline for this repo. Written by `stead onboard` on {today}.
Later feature-builder runs check plans against this document before any code.
`method` is `{method}`. Planning-before-code does not depend on that choice.

Project: `{project_id}`. Repo: `{repo_id}`.

## Principles

- Code quality: match the repo's existing style. No drive-by rewrites.
- Testing: a behavior change gets a failing test first, then the fix.
- Maintainability: small diffs, clear names, no unused abstraction.
- Dependencies: the repo's existing tools. Record a reason here before adding one.
- Safety: never push to the default branch. Never auto-merge. A human reviews before anything consequential.

## Where Spec Kit lives

{place}

The first feature still needs its own spec: an issue you author, tagged `feature-spec`, with a `## Acceptance criteria` checklist. Then:

    python -m stead factory run --factory feature-builder --contribution ID --shadow
"""


def _write(root: Path, path: Path, meta: dict, body: str) -> None:
    from ctx import db, frontmatter
    from ctx.actors import stamp
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp(root, meta)
    text = body if body.endswith("\n") else body + "\n"
    path.write_text(frontmatter.dumps(meta, text), encoding="utf-8")
    otype = str(meta.get("type") or "").strip()
    if otype and (root / "state.db").is_file():
        db.upsert_object(root, otype, path, meta, text)


def ensure_workspace_ready(root: Path) -> None:
    """Idempotently seed built-in factories and create state.db when missing."""
    from ctx import db
    root.mkdir(parents=True, exist_ok=True)
    fdir = root / "factories"
    if not fdir.is_dir() or not any(fdir.glob("*/FACTORY.md")):
        factory.seed_builtin_factories(root)
    if not db.db_path(root).exists():
        db.init_db(root)


def is_stead_source_checkout(root: Path) -> bool:
    """True when ``root`` looks like the Stead application source repository itself."""
    return (
        (root / "ctx" / "cli.py").is_file()
        and (root / "pyproject.toml").is_file()
        and (root / "stead" / "__main__.py").is_file()
    )


def needs_welcome(root: Path) -> bool:
    """True when this checkout has no projects yet. That is a first run."""
    folder = root / "context" / "projects"
    return not folder.is_dir() or not any(folder.glob("*.md"))


def welcome(root: Path, title: str, url: str | None = None) -> dict:
    """First-run setup: one project and its repo record. No Spec Kit, no push."""
    return onboard(root, title, kind="own", url=url, method="builtin",
                   run_specify_init=False)


def onboard(root: Path, title: str, *, kind: str = "own", url: str | None = None,
            code_path: str | None = None, method: str = "spec-kit",
            integration: str = DEFAULT_INTEGRATION, run_specify_init: bool = True,
            specify_runner=None, import_docs: bool = True) -> dict:
    """Create the project, the repo record, and the initial constitution.

    Returns a result dict. Raises OnboardError for bad input. A missing or
    failing `specify` does not undo the context objects.
    """
    from ctx import commands, db

    title = (title or "").strip()
    if not title or len(title) > 200:
        raise OnboardError("needs a title of at most 200 characters")
    if kind not in commands.REPO_KINDS:
        raise OnboardError(f"invalid kind {kind!r}")
    if method not in factory.CONTRIB_METHODS:
        raise OnboardError(f"invalid method {method!r}")
    if integration not in INTEGRATIONS:
        raise OnboardError(f"invalid integration {integration!r}; choose from {INTEGRATIONS}")
    url = _https_or_empty(url)
    target = code_directory(root, code_path)
    ensure_workspace_ready(root)

    detected_url = ""
    detected_branch = ""
    if target is not None:
        detected = detect_git_remote_metadata(target)
        if not url and detected.get("url"):
            url = detected["url"]
            detected_url = detected["url"]
        if detected.get("default_branch"):
            detected_branch = detected["default_branch"]

    today = date.today().isoformat()
    project_id, project_path = _alloc(root, "project", title)
    doc_id, doc_path = _alloc(root, "document", f"{title} constitution")

    slug = commands._repo_slug(title, url)
    n = 2
    while (root / "context" / "repos" / f"{slug}.md").exists():
        slug, n = f"{commands._repo_slug(title, url)}-{n}", n + 1
    repo_id = f"repo-{slug}"
    repo_path = root / "context" / "repos" / f"{slug}.md"

    specify_result = {"status": "builtin", "command": "", "detail":
                      "method is builtin. Constitution is markdown only. specify was not run."}
    if method == "spec-kit":
        if target is None:
            command = " ".join(specify_argv(integration, _script_type()))
            specify_result = {
                "status": "skipped",
                "command": command,
                "detail": "No code path given, so specify init was not run. "
                          "Pass --path when the project directory exists.",
            }
        elif not run_specify_init:
            specify_result = {
                "status": "skipped",
                "command": " ".join(specify_argv(integration, _script_type())),
                "detail": "specify init was skipped by request.",
            }
        else:
            runner = specify_runner or run_specify
            specify_result = runner(target, integration)

    if method == "builtin" and target is not None:
        dest = target / "constitution.md"
        if not dest.exists():
            dest.write_text(_constitution(title, kind, method, today, project_id, repo_id),
                            encoding="utf-8")
            specify_result["detail"] += f" Wrote {dest.name} in the code directory."

    if method == "spec-kit" and target is not None and specify_result["status"] != "ran":
        dest = target / "constitution.md"
        if not dest.exists():
            dest.write_text(_constitution(title, kind, method, today, project_id, repo_id),
                            encoding="utf-8")
            specify_result["detail"] += " Wrote constitution.md in the code directory as a fallback."

    place = ("Own repo: `.specify/` may be committed." if kind == "own" else
             "OSS repo: keep `.specify/` local. Do not push it upstream uninvited.")
    project_body = (
        f"# {title}\n\n"
        f"Onboarded {today}.\n\n"
        f"- Repo: `{repo_id}`\n"
        f"- Constitution: `{doc_id}`\n"
        f"- Method: `{method}`\n"
        f"- Code path: `{target or 'not set'}`\n"
        f"- Spec Kit: {specify_result['status']}. {specify_result['detail']}\n\n"
        f"{place}\n"
    )
    _write(root, project_path, {
        "id": project_id, "type": "project", "title": title,
        "created": today, "updated": today, "status": "active",
    }, project_body)
    _write(root, doc_path, {
        "id": doc_id, "type": "document", "title": f"Constitution — {title}",
        "created": today, "updated": today, "project": project_id,
        "tags": ["constitution", method],
        "related": [repo_id],
    }, _constitution(title, kind, method, today, project_id, repo_id))

    notes = (f"Onboarded {today}. Project {project_id}. Constitution {doc_id}. "
             f"Method {method}. {place}")
    repo_meta = {
        "id": repo_id, "type": "repo", "title": title,
        "created": today, "updated": today, "status": "active", "kind": kind,
        "project": project_id, "notes": notes,
    }
    if url:
        repo_meta["url"] = url
    if detected_branch:
        repo_meta["default_branch"] = detected_branch
    if target is not None:
        repo_meta["code_path"] = str(target)
    _write(root, repo_path, repo_meta, f"# {title}\n")
    conn = db.connect(root)
    try:
        db.index_repo(conn, root, repo_path, repo_meta, today)
        conn.commit()
    finally:
        conn.close()
    from ctx import objects as _objects
    imported_docs = 0
    if target is not None and import_docs:
        import importlib
        try:
            ws_mod = importlib.import_module("ctx.wiki_sync")
            if ws_mod.discover_repo_docs(target, max_files=1):
                imp_res = ws_mod.import_wiki(root, project_ref=project_id, repo_ref=repo_id)
                imported_docs = int(imp_res.get("imported_count") or 0)
        except (ImportError, OSError, ValueError):
            imported_docs = 0
    if not imported_docs:
        _objects._trigger_wiki_sync(root, "project", {"id": project_id})
    if not is_stead_source_checkout(root):
        from ctx import config as _cfg
        try:
            _cfg.record_recent_workspace(root)
        except OSError:
            pass  # best-effort recent workspace tracking

    res = {
        "ok": True,
        "project": project_id,
        "repo": repo_id,
        "constitution": doc_id,
        "method": method,
        "kind": kind,
        "code_path": str(target) if target else None,
        "specify": specify_result["status"],
        "specify_command": specify_result.get("command") or "",
        "specify_detail": specify_result.get("detail") or "",
        "imported_docs": imported_docs,
    }
    if detected_url:
        res["detected_url"] = detected_url
    if detected_branch:
        res["detected_branch"] = detected_branch
    return res


def _probe_loopback_json(url: str, timeout: float = 0.4) -> dict | None:
    """Fetch JSON from a strict loopback URL (127.0.0.1) with a short timeout."""
    import json
    import urllib.error
    import urllib.request
    if not url.startswith("http://127.0.0.1:"):
        return None
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return None


def probe_optional_packs() -> dict:
    """Return deterministic status for all 4 optional capability packs in pyproject.toml."""
    import importlib.util

    def _has(mod: str) -> bool:
        try:
            return importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            return False

    fastembed_ok = _has("fastembed")
    sqlite_vec_ok = _has("sqlite_vec")
    ts_ok = _has("tree_sitter")
    tslp_ok = _has("tree_sitter_language_pack")
    crypto_ok = _has("cryptography")
    wf_ok = _has("watchfiles")
    ws_ok = _has("websockets")
    return {
        "rag": {
            "extra": "stead[rag]",
            "installed": fastembed_ok and sqlite_vec_ok,
            "packages": {"fastembed": fastembed_ok, "sqlite_vec": sqlite_vec_ok},
            "fallback": "FTS5 BM25 + Ollama/OpenAI HTTP & pure-Python float32 cosine",
        },
        "code": {
            "extra": "stead[code]",
            "installed": ts_ok,
            "packages": {"tree_sitter": ts_ok, "tree_sitter_language_pack": tslp_ok},
            "fallback": "Python stdlib ast + structural multi-language extractors",
        },
        "security": {
            "extra": "stead[security]",
            "installed": crypto_ok,
            "packages": {"cryptography": crypto_ok},
            "fallback": "Unencrypted SHA-256 .zip backups; Slack HMAC & Telegram ChatOps",
        },
        "live": {
            "extra": "stead[live]",
            "installed": wf_ok and ws_ok,
            "packages": {"watchfiles": wf_ok, "websockets": ws_ok},
            "fallback": "Stdlib mtime/size snapshot polling; inbound HTTPS POST /api/chatops",
        },
    }


def probe_environment(*, probe_local_models: bool = True, timeout: float = 0.4) -> dict:
    """Detect local developer tools, CLI agent harnesses, and loopback model servers (zero external network).

    Checks PATH for git/gh/glab/tea/docker/podman/specify and supported CLI
    harnesses, and optionally probes Ollama (127.0.0.1:11434) and LM Studio
    (127.0.0.1:1234) on loopback.
    """
    tools = {
        name: bool(shutil.which(name))
        for name in ("git", "gh", "glab", "tea", "docker", "podman", "specify")
    }
    harnesses = [
        {"binary": "claude", "executor": "claude-code", "label": "Claude Code", "installed": bool(shutil.which("claude"))},
        {"binary": "codex", "executor": "codex", "label": "Codex CLI", "installed": bool(shutil.which("codex"))},
        {"binary": "gemini", "executor": "gemini-cli", "label": "Gemini CLI", "installed": bool(shutil.which("gemini"))},
        {"binary": "opencode", "executor": "opencode", "label": "OpenCode", "installed": bool(shutil.which("opencode"))},
        {"binary": "aider", "executor": "aider", "label": "Aider", "installed": bool(shutil.which("aider"))},
    ]
    local_models: list[dict] = []
    if probe_local_models:
        ollama = _probe_loopback_json("http://127.0.0.1:11434/api/tags", timeout=timeout)
        if ollama and isinstance(ollama.get("models"), list):
            names = [
                str(m.get("name") or "").strip()
                for m in ollama["models"]
                if isinstance(m, dict) and str(m.get("name") or "").strip()
            ][:8]
            local_models.append({
                "provider": "ollama",
                "label": "Ollama (local)",
                "base_url": "http://127.0.0.1:11434/v1",
                "models": names,
            })
        lmstudio = _probe_loopback_json("http://127.0.0.1:1234/v1/models", timeout=timeout)
        if lmstudio and isinstance(lmstudio.get("data"), list):
            names = [
                str(m.get("id") or "").strip()
                for m in lmstudio["data"]
                if isinstance(m, dict) and str(m.get("id") or "").strip()
            ][:8]
            local_models.append({
                "provider": "lmstudio",
                "label": "LM Studio (local)",
                "base_url": "http://127.0.0.1:1234/v1",
                "models": names,
            })
    return {
        "tools": tools,
        "harnesses": harnesses,
        "local_models": local_models,
        "optional_packs": probe_optional_packs(),
    }
