"""Zero-dependency `.devcontainer/devcontainer.json` parser and hardened Docker runner.

Supports JSONC (`//` line comments, `/* ... */` block comments, trailing commas),
refuses unsafe container escalations (host bind mounts to sensitive paths,
`privileged: true`, `--network host`, `capAdd` escalations, unconfined security
options), and implements the ``ctx.isolation.IsolationAdapter`` protocol.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

from ctx.isolation import (
    _CONTAINER_CLI_ENV,
    IsolationError,
    _run_popen_streaming,
    validate_cache_volumes,
)

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_USER_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
_IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,255}$")
_BLOCKED_ENV_KEYS = frozenset({
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES",
    "DYLD_LIBRARY_PATH",
    "DOCKER_HOST",
    "CONTAINER_HOST",
})
_SENSITIVE_HOST_EXACT = frozenset({
    "/",
    "/etc",
    "/root",
    "/var",
    "/var/run",
    "/run",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/home",
    "/users",
    "/private/etc",
    "/private/var",
})
_SENSITIVE_HOST_SUBSTRINGS = (
    "docker.sock",
    "podman.sock",
    "containerd.sock",
    "/.ssh",
    "\\.ssh",
    "/.aws",
    "\\.aws",
    "/.gnupg",
    "\\.gnupg",
    "/.kube",
    "\\.kube",
    "/.docker",
    "\\.docker",
    "/.gitconfig",
    "/.netrc",
    "/.npmrc",
    "/.pypirc",
    "/etc/passwd",
    "/etc/shadow",
)
_DANGEROUS_WORKSPACE_EXACT = frozenset({"/", "/var"})
_DANGEROUS_WORKSPACE_PREFIXES = ("/etc", "/proc", "/sys", "/dev", "/var/run", "/run")
_HOST_NS_FLAGS = frozenset({
    "--network=host",
    "--net=host",
    "--pid=host",
    "--ipc=host",
    "--uts=host",
    "--userns=host",
})
_HOST_NS_NEXT_FLAGS = frozenset({"--network", "--net", "--pid", "--ipc", "--uts", "--userns"})


class DevcontainerError(IsolationError):
    """Raised when a devcontainer config is missing, invalid, or unsafe."""


def strip_jsonc_comments(raw: str) -> str:
    """Strip JSONC comments (``//``, ``/* ... */``) and trailing commas safely.

    Never mutates content inside double-quoted JSON string literals (including
    URLs like ``https://...``, comment-like strings, or escaped quotes/backslashes).
    """
    text = (raw or "").lstrip("\ufeff")

    # Pass 1: strip // and /* ... */ comments outside string literals
    no_comments: list[str] = []
    n = len(text)
    i = 0
    in_string = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_string:
            no_comments.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            no_comments.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    break
                if text[i] == "\n":
                    no_comments.append("\n")
                i += 1
            else:
                no_comments.append(" ")
            no_comments.append(" ")
            continue

        no_comments.append(ch)
        i += 1

    stage1 = "".join(no_comments)

    # Pass 2: strip trailing commas before '}' or ']' outside string literals
    out: list[str] = []
    m = len(stage1)
    j = 0
    in_string = False
    escaped = False
    while j < m:
        ch = stage1[j]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            j += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            j += 1
            continue

        if ch == ",":
            k = j + 1
            while k < m and stage1[k] in (" ", "\t", "\r", "\n"):
                k += 1
            if k < m and stage1[k] in ("}", "]"):
                j += 1
                continue

        out.append(ch)
        j += 1

    return "".join(out)


def _locate_devcontainer_json(code_dir: Path) -> Path:
    candidates = (
        code_dir / ".devcontainer" / "devcontainer.json",
        code_dir / ".devcontainer.json",
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    raise DevcontainerError(
        f"no devcontainer.json found in {code_dir} "
        "(expected .devcontainer/devcontainer.json or .devcontainer.json)"
    )


def _is_sensitive_host_path(raw_source: str, code_dir: Path) -> bool:
    src = (raw_source or "").strip()
    if not src:
        return True
    if ".." in src:
        return True
    if src.startswith("${localWorkspaceFolder}"):
        # Allow exact workspace folder or safe subpaths without traversal
        rest = src[len("${localWorkspaceFolder}"):]
        if not rest:
            return False
        return ".." in rest or any(sub in rest.lower() for sub in _SENSITIVE_HOST_SUBSTRINGS)
    if src.startswith("~") or "${localEnv:" in src or "${env:" in src:
        return True
    norm_low = src.replace("\\", "/").rstrip("/").lower() or "/"
    if norm_low in _SENSITIVE_HOST_EXACT:
        return True
    for prefix in ("/etc/", "/root/", "/var/run/", "/run/", "/proc/", "/sys/", "/dev/", "/private/etc/", "/private/var/"):
        if norm_low.startswith(prefix):
            return True
    if any(sub in norm_low for sub in _SENSITIVE_HOST_SUBSTRINGS):
        return True
    # Any other absolute host bind mount outside code_dir is refused
    if src.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", src):
        try:
            resolved = Path(src).expanduser().resolve()
            resolved.relative_to(code_dir.resolve())
            return False
        except (OSError, ValueError):
            return True
    return False


def _validate_mount_spec(mount: object, code_dir: Path) -> None:
    if isinstance(mount, dict):
        mtype = str(mount.get("type") or "bind").strip().lower()
        source = str(mount.get("source") or mount.get("src") or "").strip()
        target = str(mount.get("target") or mount.get("dst") or mount.get("destination") or "").strip()
    elif isinstance(mount, str):
        text = mount.strip()
        if not text:
            return
        if "=" not in text and ":" in text:
            parts = text.split(":")
            source = parts[0].strip()
            target = parts[1].strip() if len(parts) > 1 else ""
            mtype = "bind" if (
                source.startswith("/")
                or source.startswith(".")
                or source.startswith("~")
                or source.startswith("${")
                or re.match(r"^[A-Za-z]:[\\/]", source)
            ) else "volume"
        else:
            kv: dict[str, str] = {}
            for pair in text.split(","):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    kv[k.strip().lower()] = v.strip()
            mtype = kv.get("type", "bind").lower()
            source = kv.get("source") or kv.get("src") or ""
            target = kv.get("target") or kv.get("dst") or kv.get("destination") or ""
    else:
        raise DevcontainerError(f"unsupported devcontainer mount entry: {mount!r}")

    if mtype == "bind" or (
        source
        and (
            source.startswith("/")
            or source.startswith(".")
            or source.startswith("~")
            or source.startswith("${")
            or re.match(r"^[A-Za-z]:[\\/]", source)
        )
    ):
        if _is_sensitive_host_path(source, code_dir):
            raise DevcontainerError(
                f"refusing unsafe devcontainer host bind mount source {source!r}"
            )
    if target:
        t_low = target.replace("\\", "/").lower()
        if ".." in t_low or ".ssh" in t_low or "docker.sock" in t_low:
            raise DevcontainerError(
                f"refusing unsafe devcontainer mount target {target!r}"
            )


def _validate_run_args(run_args: object, code_dir: Path) -> None:
    if run_args is None:
        return
    if not isinstance(run_args, list):
        raise DevcontainerError("devcontainer runArgs must be a list of strings")
    args = [str(a).strip() for a in run_args if str(a).strip()]
    i = 0
    while i < len(args):
        tok = args[i]
        low = tok.lower()
        if low == "--privileged" or low.startswith("--privileged="):
            val = low.split("=", 1)[1] if "=" in low else "true"
            if val not in ("false", "0", "no"):
                raise DevcontainerError("refusing devcontainer with --privileged in runArgs")
        if low in _HOST_NS_FLAGS:
            raise DevcontainerError(f"refusing devcontainer with {tok!r} in runArgs")
        if low in _HOST_NS_NEXT_FLAGS and i + 1 < len(args):
            nxt = args[i + 1].strip().lower()
            if nxt == "host" or nxt.startswith("host:") or nxt.startswith("container:"):
                raise DevcontainerError(
                    f"refusing devcontainer with '{tok} {args[i + 1]}' in runArgs"
                )
        if low == "--cap-add" or low.startswith("--cap-add="):
            raise DevcontainerError(f"refusing devcontainer capability escalation {tok!r} in runArgs")
        if low == "--security-opt" and i + 1 < len(args):
            opt_val = args[i + 1].lower()
            if "unconfined" in opt_val or "label=disable" in opt_val:
                raise DevcontainerError(
                    f"refusing devcontainer unconfined security option {args[i + 1]!r}"
                )
        if low.startswith("--security-opt="):
            opt_val = low.split("=", 1)[1]
            if "unconfined" in opt_val or "label=disable" in opt_val:
                raise DevcontainerError(
                    f"refusing devcontainer unconfined security option {tok!r}"
                )
        if low in ("-v", "--volume", "--mount") and i + 1 < len(args):
            _validate_mount_spec(args[i + 1], code_dir)
            i += 2
            continue
        if low.startswith("--volume=") or low.startswith("--mount="):
            _validate_mount_spec(tok.split("=", 1)[1], code_dir)
        elif tok.startswith("-v") and len(tok) > 2:
            _validate_mount_spec(tok[2:], code_dir)
        i += 1


def _validate_security_settings(raw: dict, code_dir: Path) -> None:
    if raw.get("privileged"):
        raise DevcontainerError("refusing devcontainer with privileged: true")

    cap_add = raw.get("capAdd")
    if cap_add:
        if isinstance(cap_add, list) and len(cap_add) > 0:
            raise DevcontainerError(
                f"refusing devcontainer capability escalation via capAdd: {cap_add!r}"
            )
        if not isinstance(cap_add, list):
            raise DevcontainerError(
                f"refusing devcontainer capability escalation via capAdd: {cap_add!r}"
            )

    sec_opt = raw.get("securityOpt")
    if sec_opt:
        opts = sec_opt if isinstance(sec_opt, list) else [sec_opt]
        for opt in opts:
            low = str(opt).strip().lower()
            if "unconfined" in low or "label=disable" in low:
                raise DevcontainerError(
                    f"refusing devcontainer unconfined securityOpt: {opt!r}"
                )

    mounts = raw.get("mounts")
    if mounts is not None:
        if not isinstance(mounts, list):
            raise DevcontainerError("devcontainer mounts must be a list")
        for m in mounts:
            _validate_mount_spec(m, code_dir)

    ws_mount = raw.get("workspaceMount")
    if ws_mount:
        _validate_mount_spec(ws_mount, code_dir)

    _validate_run_args(raw.get("runArgs"), code_dir)


def _validate_workspace_folder(raw_ws: object) -> str:
    if raw_ws is None or str(raw_ws).strip() == "":
        return "/src"
    ws = str(raw_ws).strip()
    if not ws.startswith("/") or ".." in ws or any(ch.isspace() for ch in ws):
        raise DevcontainerError(f"invalid devcontainer workspaceFolder: {ws!r}")
    parts = [p for p in ws.split("/") if p and p != "."]
    if not parts:
        raise DevcontainerError(f"refusing root workspaceFolder: {ws!r}")
    norm = "/" + "/".join(parts)
    if norm in _DANGEROUS_WORKSPACE_EXACT or any(
        norm == pref or norm.startswith(pref + "/")
        for pref in _DANGEROUS_WORKSPACE_PREFIXES
    ):
        raise DevcontainerError(f"refusing dangerous devcontainer workspaceFolder: {ws!r}")
    return norm


def _sanitize_env_map(raw_map: object, workspace_folder: str) -> dict[str, str]:
    if raw_map is None:
        return {}
    if not isinstance(raw_map, dict):
        raise DevcontainerError("devcontainer containerEnv/remoteEnv must be an object")
    out: dict[str, str] = {}
    for key, value in raw_map.items():
        k = str(key or "").strip()
        if not k or not _ENV_KEY_RE.match(k):
            raise DevcontainerError(f"invalid devcontainer env variable name: {key!r}")
        if k.upper() in _BLOCKED_ENV_KEYS:
            raise DevcontainerError(f"refusing unsafe devcontainer env variable: {k!r}")
        if value is None:
            continue
        val = str(value).replace("${containerWorkspaceFolder}", workspace_folder)
        # Never expand host secrets from ${localEnv:...}
        if "${localEnv:" in val:
            continue
        out[k] = val
    return out


def _resolve_inside_repo(base_dir: Path, rel_str: str, code_dir: Path, label: str) -> Path:
    candidate = (base_dir / rel_str).resolve()
    try:
        candidate.relative_to(code_dir.resolve())
    except ValueError as exc:
        raise DevcontainerError(
            f"devcontainer {label} {rel_str!r} escapes repository root"
        ) from exc
    return candidate


def load_devcontainer_config(code_dir: Path) -> dict:
    """Locate, parse (JSONC), and securely validate ``devcontainer.json``.

    Returns normalized fields including ``image``, ``dockerfile``,
    ``build_context``, ``build_args``, ``workspace_folder``, ``container_env``,
    ``remote_env``, ``env`` (merged), and ``remote_user``.
    """
    code = Path(code_dir).expanduser().resolve()
    if not code.is_dir():
        raise DevcontainerError(f"code_dir is not a directory: {code_dir}")

    cfg_path = _locate_devcontainer_json(code)
    try:
        raw_text = cfg_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DevcontainerError(f"could not read {cfg_path}: {exc}") from exc

    stripped = strip_jsonc_comments(raw_text)
    try:
        parsed = json.loads(stripped)
    except ValueError as exc:
        raise DevcontainerError(f"invalid JSONC in {cfg_path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise DevcontainerError(f"expected JSON object in {cfg_path}")

    _validate_security_settings(parsed, code)

    workspace_folder = _validate_workspace_folder(parsed.get("workspaceFolder"))

    image = str(parsed.get("image") or "").strip()
    if image and not _IMAGE_RE.match(image):
        raise DevcontainerError(f"invalid devcontainer image reference: {image!r}")

    build_obj = parsed.get("build")
    if build_obj is not None and not isinstance(build_obj, dict):
        raise DevcontainerError("devcontainer build field must be an object")
    build_dict = build_obj if isinstance(build_obj, dict) else {}

    raw_dockerfile = str(
        build_dict.get("dockerfile") or parsed.get("dockerFile") or ""
    ).strip()
    raw_context = str(
        build_dict.get("context") or parsed.get("context") or "."
    ).strip() or "."

    dockerfile_rel = ""
    build_context_rel = ""
    build_args: dict[str, str] = {}
    if raw_dockerfile:
        df_path = _resolve_inside_repo(cfg_path.parent, raw_dockerfile, code, "dockerfile")
        if not df_path.is_file():
            raise DevcontainerError(f"devcontainer dockerfile not found: {raw_dockerfile}")
        ctx_path = _resolve_inside_repo(cfg_path.parent, raw_context, code, "build.context")
        if not ctx_path.is_dir():
            raise DevcontainerError(f"devcontainer build.context is not a directory: {raw_context}")
        dockerfile_rel = df_path.relative_to(code).as_posix()
        build_context_rel = ctx_path.relative_to(code).as_posix()
        raw_args = build_dict.get("args")
        if raw_args is not None:
            if not isinstance(raw_args, dict):
                raise DevcontainerError("devcontainer build.args must be an object")
            for k, v in raw_args.items():
                ks = str(k or "").strip()
                if not ks or not _ENV_KEY_RE.match(ks):
                    raise DevcontainerError(f"invalid devcontainer build arg name: {k!r}")
                build_args[ks] = str(v)

    if not image and not dockerfile_rel:
        raise DevcontainerError(
            f"{cfg_path.name} must specify either 'image' or 'build.dockerfile'"
        )

    container_env = _sanitize_env_map(parsed.get("containerEnv"), workspace_folder)
    remote_env = _sanitize_env_map(parsed.get("remoteEnv"), workspace_folder)
    merged_env = dict(container_env)
    merged_env.update(remote_env)

    remote_user = str(
        parsed.get("remoteUser") or parsed.get("containerUser") or ""
    ).strip()
    if remote_user and not _USER_RE.match(remote_user):
        raise DevcontainerError(f"invalid devcontainer remoteUser: {remote_user!r}")

    return {
        "config_path": str(cfg_path),
        "config_dir": str(cfg_path.parent),
        "name": str(parsed.get("name") or "").strip(),
        "image": image,
        "dockerfile": dockerfile_rel,
        "build_context": build_context_rel,
        "build_args": build_args,
        "workspace_folder": workspace_folder,
        "container_env": container_env,
        "remote_env": remote_env,
        "env": merged_env,
        "remote_user": remote_user,
    }


def deterministic_image_tag(code: Path, cfg: dict) -> str:
    """Compute deterministic local Docker tag ``stead-devcontainer-<hash>``."""
    h = hashlib.sha256()
    dockerfile_rel = str(cfg.get("dockerfile") or "")
    if dockerfile_rel:
        df_path = Path(code).resolve() / dockerfile_rel
        h.update(dockerfile_rel.encode())
        h.update(b"\0")
        if df_path.is_file():
            h.update(df_path.read_bytes())
    h.update(b"\0")
    h.update(str(cfg.get("build_context") or ".").encode())
    for k, v in sorted((cfg.get("build_args") or {}).items()):
        h.update(f"\0{k}={v}".encode())
    return f"stead-devcontainer-{h.hexdigest()[:12]}"


def _worktree_git_mounts_for_workspace(
    code: Path,
    workspace: str,
    is_posix: bool,
) -> tuple[list[str], list[Path]]:
    """Build read-only ``.git`` mount flags targeting ``<workspace>/.git``."""
    mounts: list[str] = []
    temp_files: list[Path] = []
    git_entry = code / ".git"
    if not git_entry.exists():
        return mounts, temp_files
    target_git = f"{workspace.rstrip('/')}/.git"
    if git_entry.is_dir():
        mounts += ["-v", f"{git_entry}:{target_git}:ro"]
        return mounts, temp_files
    try:
        raw_git = git_entry.read_text(encoding="utf-8").strip()
    except OSError:
        raw_git = ""
    if not raw_git.startswith("gitdir:"):
        mounts += ["-v", f"{git_entry}:{target_git}:ro"]
        return mounts, temp_files
    raw_target = raw_git.split(":", 1)[1].strip()
    gitdir = Path(raw_target)
    gitdir = (code / gitdir).resolve() if not gitdir.is_absolute() else gitdir.resolve()
    if is_posix:
        mounts += ["-v", f"{git_entry}:{target_git}:ro"]
        if gitdir.is_dir():
            mounts += ["-v", f"{gitdir}:{gitdir}:ro"]
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                try:
                    rel_common = commondir_file.read_text(encoding="utf-8").strip()
                    common = (gitdir / rel_common).resolve()
                    if common.is_dir() and common != gitdir:
                        mounts += ["-v", f"{common}:{common}:ro"]
                except OSError:
                    pass  # optional git commondir mount skipped when unreadable
        return mounts, temp_files

    if gitdir.is_dir():
        ptr_dir = Path(tempfile.mkdtemp(prefix="stead-gitptr-"))
        ptr_file = ptr_dir / "gitptr"
        ptr_file.write_text("gitdir: /stead-gitdir\n", encoding="utf-8", newline="\n")
        temp_files.append(ptr_dir)
        mounts += ["-v", f"{ptr_file}:{target_git}:ro"]
        mounts += ["-v", f"{gitdir}:/stead-gitdir:ro"]
        commondir_file = gitdir / "commondir"
        if commondir_file.is_file():
            try:
                rel_common = commondir_file.read_text(encoding="utf-8").strip()
                common = (gitdir / rel_common).resolve()
                if common.is_dir() and common != gitdir:
                    mounts += ["-v", f"{common}:/stead-commondir:ro"]
            except OSError:
                pass  # optional Windows git commondir mount skipped when unreadable
    else:
        mounts += ["-v", f"{git_entry}:{target_git}:ro"]
    return mounts, temp_files


class DevcontainerIsolationAdapter:
    """Hardened ``IsolationAdapter`` executing commands in a repo's devcontainer."""

    kind = "devcontainer"

    def __init__(self, binary: str = "docker") -> None:
        self.binary = binary

    def preflight(self, repo_meta: dict) -> list[str]:
        issues: list[str] = []
        try:
            validate_cache_volumes((repo_meta or {}).get("checks_cache_volumes"))
        except IsolationError as exc:
            issues.append(str(exc))

        raw_code = str((repo_meta or {}).get("code_path") or "").strip()
        if raw_code:
            code_dir = Path(raw_code).expanduser()
            if code_dir.is_dir():
                try:
                    load_devcontainer_config(code_dir)
                except IsolationError as exc:
                    issues.append(str(exc))

        if not shutil.which(self.binary):
            issues.append(
                f"checks_isolation is {self.kind!r}, but `{self.binary}` was not found on PATH"
            )
            return issues
        try:
            proc = subprocess.run(
                [self.binary, "info"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode != 0:
                issues.append(
                    f"checks_isolation is {self.kind!r}, but `{self.binary} info` failed (is daemon running?)"
                )
        except (OSError, subprocess.SubprocessError):
            issues.append(
                f"checks_isolation is {self.kind!r}, but `{self.binary} info` could not be queried"
            )
        return issues

    def ensure_image(
        self,
        code: Path,
        cfg: dict,
        *,
        timeout: int = 300,
        env: dict[str, str] | None = None,
    ) -> str:
        """Return configured ``image`` or build deterministic tag from Dockerfile."""
        image = str(cfg.get("image") or "").strip()
        if image:
            return image
        dockerfile_rel = str(cfg.get("dockerfile") or "").strip()
        if not dockerfile_rel:
            raise DevcontainerError("devcontainer config has neither image nor build.dockerfile")

        code_root = Path(code).resolve()
        tag = deterministic_image_tag(code_root, cfg)
        try:
            insp = subprocess.run(
                [self.binary, "image", "inspect", tag],
                cwd=code_root,
                capture_output=True,
                text=True,
                timeout=15,
                env=env,
                check=False,
            )
            if insp.returncode == 0:
                return tag
        except (OSError, subprocess.SubprocessError):
            pass  # fall through to building the image when inspect fails

        build_ctx = code_root / str(cfg.get("build_context") or ".")
        df_path = code_root / dockerfile_rel
        build_argv = [self.binary, "build", "-t", tag, "-f", str(df_path)]
        for k, v in sorted((cfg.get("build_args") or {}).items()):
            build_argv += ["--build-arg", f"{k}={v}"]
        build_argv.append(str(build_ctx))

        try:
            built = subprocess.run(
                build_argv,
                cwd=code_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(60, int(timeout)),
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise DevcontainerError(f"devcontainer image build timed out for {tag}") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise DevcontainerError(f"could not build devcontainer image {tag}: {exc}") from exc

        if built.returncode != 0:
            detail = (built.stderr or built.stdout or "").strip()
            raise DevcontainerError(f"devcontainer image build failed for {tag}: {detail}")
        return tag

    def build_command(
        self,
        code: Path,
        command: str,
        image: str,
        cfg: dict,
        repo_meta: dict,
        name: str,
        *,
        is_posix: bool | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> tuple[list[str], list[Path]]:
        posix = (os.name != "nt") if is_posix is None else bool(is_posix)
        cache_volumes = validate_cache_volumes((repo_meta or {}).get("checks_cache_volumes"))
        workspace = str(cfg.get("workspace_folder") or "/src")
        argv = [
            self.binary, "run", "--rm", "--name", name, "--network", "none",
            "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", "256", "--memory", "2g", "--cpus", "2",
        ]
        remote_user = str(cfg.get("remote_user") or "").strip()
        if remote_user:
            argv += ["--user", remote_user]
        elif posix and self.binary == "docker":
            argv += ["--user", f"{os.getuid()}:{os.getgid()}"]

        merged_env = dict(cfg.get("env") or {})
        if extra_env:
            for key, value in extra_env.items():
                merged_env[str(key)] = str(value)
        for key, value in merged_env.items():
            argv += ["-e", f"{key}={value}"]

        argv += ["-v", f"{code}:{workspace}"]
        git_mounts, temp_dirs = _worktree_git_mounts_for_workspace(code, workspace, posix)
        argv += git_mounts
        for vol_name, container_dest in cache_volumes:
            argv += ["-v", f"{vol_name}:{container_dest}"]
        argv += ["-w", workspace, image, "sh", "-lc", command]
        return argv, temp_dirs

    def run(
        self,
        code: Path,
        command: str,
        repo_meta: dict,
        *,
        timeout: int,
        env: dict[str, str],
        extra_env: dict[str, str] | None = None,
        on_line: Callable[[str], None] | None = None,
    ) -> tuple[bool, str, str]:
        cfg = load_devcontainer_config(code)
        run_env = dict(env)
        for key in _CONTAINER_CLI_ENV:
            if key in os.environ and key not in run_env:
                run_env[key] = os.environ[key]

        effective_timeout = max(30, int(timeout))
        image = self.ensure_image(code, cfg, timeout=max(60, effective_timeout), env=run_env)
        name = f"stead-devc-{uuid.uuid4().hex[:12]}"
        argv, temp_dirs = self.build_command(
            code, command, image, cfg, repo_meta, name, extra_env=extra_env,
        )
        try:
            if on_line is not None:
                proc = subprocess.Popen(
                    argv,
                    cwd=code,
                    shell=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=run_env,
                )

                def _kill_container(p: subprocess.Popen) -> None:
                    try:
                        subprocess.run(
                            [self.binary, "kill", name],
                            capture_output=True,
                            timeout=30,
                            check=False,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass  # container may already have exited
                    try:
                        p.kill()
                    except OSError:
                        pass  # process may already have exited after container kill

                ok, output = _run_popen_streaming(
                    proc,
                    timeout=effective_timeout,
                    on_line=on_line,
                    on_timeout=_kill_container,
                )
                return ok, output, self.kind
            done = subprocess.run(
                argv,
                cwd=code,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
                env=run_env,
            )
        except subprocess.TimeoutExpired as exc:
            try:
                subprocess.run(
                    [self.binary, "kill", name],
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass  # best-effort container kill after check timeout
            raise IsolationError(f"checks timed out after {effective_timeout}s") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise IsolationError(f"could not run checks: {exc}") from exc
        finally:
            for d in temp_dirs:
                shutil.rmtree(d, ignore_errors=True)
        output = ((done.stdout or "") + (done.stderr or "")).strip()
        return done.returncode == 0, output, self.kind
