"""Pluggable isolation adapters for running repo checks and CLI executors.

Provides a clean ``IsolationAdapter`` contract across:
- ``host``: scrubbed environment + process-group/tree kill on timeout
- ``docker``: read-only rootfs, ``--network none``, dropped caps, Windows/POSIX worktree ``.git`` translation
- ``vm``: Docker with gVisor/Kata runtime (default ``runsc``)
- ``podman``: rootless Podman container isolation

Also includes an opt-in loopback HTTP/CONNECT allowlist proxy so sandboxed CLI
executors can contact explicitly allowlisted LLM API hosts without broad egress.
"""

from __future__ import annotations

import importlib
import os
import re
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Protocol

ISOLATION_MODES = ("host", "docker", "vm", "podman", "devcontainer")

_ENV_KEEP = (
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC",
    "HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR",
    "LANG", "LC_ALL", "LC_CTYPE", "TZ",
)

_CACHE_VOLUME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]{0,63}):(/[A-Za-z0-9_./-]+)$")
_DANGEROUS_EXACT_TARGETS = frozenset({"/", "/var"})
_DANGEROUS_PREFIX_TARGETS = ("/src", "/etc", "/proc", "/sys", "/dev", "/var/run", "/run")


def _env_pairs(value) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items()}
    if value is None:
        items: list[str] = []
    elif isinstance(value, str):
        items = [item.strip() for item in value.split(",") if item.strip()]
    elif isinstance(value, list | tuple):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        items = []
    pairs: dict[str, str] = {}
    for item in items:
        key, _sep, val = item.partition("=")
        if key.strip():
            pairs[key.strip()] = val.strip()
    return pairs


def _scrubbed_environment(repo_meta: dict) -> dict[str, str]:
    env = {key: os.environ[key] for key in _ENV_KEEP if key in os.environ}
    for key, value in _env_pairs(repo_meta.get("checks_env")).items():
        env[key] = value
    return env


class IsolationError(Exception):
    """Raised when an isolation adapter fails preflight, validation, or execution."""


def validate_cache_volumes(raw) -> list[tuple[str, str]]:
    """Validate named container cache volumes from ``checks_cache_volumes``.

    Accepts a list/tuple of strings or a comma-separated string of
    ``<volume_name>:</container/path>`` entries. Refuses host bind mounts,
    path traversal, dangerous container targets, and ``.git`` / ``.ssh`` paths.
    """
    if raw is None or raw == "" or raw == [] or raw == ():
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list | tuple):
        items = []
        for item in raw:
            if not isinstance(item, str):
                raise IsolationError(
                    f"checks_cache_volumes entries must be strings, got {type(item).__name__}"
                )
            stripped = item.strip()
            if stripped:
                items.append(stripped)
    else:
        raise IsolationError(
            "checks_cache_volumes must be a list of strings or a comma-separated string"
        )
    validated: list[tuple[str, str]] = []
    for entry in items:
        match = _CACHE_VOLUME_RE.match(entry)
        if not match:
            raise IsolationError(
                f"invalid cache volume {entry!r}: expected named container volume "
                "'<name>:</container/path>' (host paths are not allowed)"
            )
        vol_name, dest = match.group(1), match.group(2)
        if ".." in vol_name or ".." in dest:
            raise IsolationError(
                f"invalid cache volume {entry!r}: '..' is not allowed"
            )
        parts = [part for part in dest.split("/") if part and part != "."]
        if not parts:
            raise IsolationError(
                f"refusing dangerous cache volume mount target {dest!r} in {entry!r}"
            )
        norm_dest = "/" + "/".join(parts)
        if norm_dest in _DANGEROUS_EXACT_TARGETS or any(
            norm_dest == prefix or norm_dest.startswith(prefix + "/")
            for prefix in _DANGEROUS_PREFIX_TARGETS
        ):
            raise IsolationError(
                f"refusing dangerous cache volume mount target {dest!r} in {entry!r}"
            )
        dest_lower = norm_dest.lower()
        if ".git" in dest_lower or ".ssh" in dest_lower:
            raise IsolationError(
                f"refusing cache volume mount target containing .git or .ssh: {entry!r}"
            )
        validated.append((vol_name, norm_dest))
    return validated


def worker_slot_env(slot: int | None) -> dict[str, str]:
    """Return worker-slot and deterministic port-base env vars for parallel workers."""
    if slot is None or isinstance(slot, bool):
        return {}
    try:
        idx = int(slot)
    except (TypeError, ValueError):
        return {}
    if idx < 0:
        return {}
    return {
        "STEAD_WORKER_SLOT": str(idx),
        "STEAD_PORT_BASE": str(19000 + idx * 100),
    }


_CONTAINER_CLI_ENV = (
    "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY", "DOCKER_CONTEXT",
    "CONTAINER_HOST", "XDG_RUNTIME_DIR", "APPDATA", "LOCALAPPDATA",
)


class IsolationAdapter(Protocol):
    kind: str

    def preflight(self, repo_meta: dict) -> list[str]:
        """Return diagnostic issues when host prerequisites are missing."""

    def run(self, code: Path, command: str, repo_meta: dict, *,
            timeout: int, env: dict[str, str],
            extra_env: dict[str, str] | None = None,
            on_line: Callable[[str], None] | None = None) -> tuple[bool, str, str]:
        """Execute ``command`` against ``code``. Returns ``(ok, output, mode)``."""


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Terminate a timed-out host process and all of its descendants."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True, timeout=15, check=False,
            )
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass  # process may have already exited


def _run_popen_streaming(
    proc: subprocess.Popen,
    *,
    timeout: int,
    on_line: Callable[[str], None],
    on_timeout: Callable[[subprocess.Popen], None],
) -> tuple[bool, str]:
    """Drain stdout/stderr lines live via reader threads while enforcing ``timeout``."""
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    cb_lock = threading.Lock()
    deadline = time.monotonic() + timeout

    def _drain(stream, bucket: list[str]) -> None:
        if stream is None:
            return
        try:
            for raw_line in stream:
                bucket.append(raw_line)
                text = raw_line.rstrip("\r\n")
                with cb_lock:
                    try:
                        on_line(text)
                    except Exception:
                        pass  # callback errors must not stall pipe draining
        except (OSError, ValueError):
            pass  # stream closed during subprocess shutdown/timeout
        finally:
            close_fn = getattr(stream, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except OSError:
                    pass  # best-effort pipe close during stream teardown

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        on_timeout(proc)
        try:
            proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass  # wait best-effort after force kill
        for stream in (proc.stdout, proc.stderr):
            close_fn = getattr(stream, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except OSError:
                    pass  # best-effort pipe close after subprocess timeout
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        raise IsolationError(f"checks timed out after {timeout}s") from exc
    for thread in (t_out, t_err):
        remaining = max(0.5, deadline - time.monotonic())
        thread.join(timeout=min(remaining, 5.0))
    output = ("".join(stdout_chunks) + "".join(stderr_chunks)).strip()
    return proc.returncode == 0, output


class HostIsolationAdapter:
    kind = "host"

    def preflight(self, repo_meta: dict) -> list[str]:
        issues: list[str] = []
        if repo_meta.get("checks_cache_volumes"):
            try:
                validate_cache_volumes(repo_meta.get("checks_cache_volumes"))
            except IsolationError as exc:
                issues.append(str(exc))
        return issues

    def run(self, code: Path, command: str, repo_meta: dict, *,
            timeout: int, env: dict[str, str],
            extra_env: dict[str, str] | None = None,
            on_line: Callable[[str], None] | None = None) -> tuple[bool, str, str]:
        effective_timeout = max(30, int(timeout))
        run_env = dict(env)
        if extra_env:
            for key, value in extra_env.items():
                run_env[str(key)] = str(value)
        popen_kwargs: dict = {
            "cwd": code,
            "shell": True,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": run_env,
        }
        if on_line is not None:
            popen_kwargs["bufsize"] = 1
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(command, **popen_kwargs)
        except (OSError, subprocess.SubprocessError) as exc:
            raise IsolationError(f"could not run checks: {exc}") from exc
        if on_line is not None:
            ok, output = _run_popen_streaming(
                proc,
                timeout=effective_timeout,
                on_line=on_line,
                on_timeout=_kill_process_tree,
            )
            return ok, output, "host"
        try:
            stdout, stderr = proc.communicate(timeout=effective_timeout)
        except subprocess.TimeoutExpired as exc:
            _kill_process_tree(proc)
            try:
                proc.communicate(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass  # drain pipes best-effort after force kill
            raise IsolationError(f"checks timed out after {effective_timeout}s") from exc
        output = ((stdout or "") + (stderr or "")).strip()
        return proc.returncode == 0, output, "host"


def _worktree_git_mounts(code: Path, is_posix: bool) -> tuple[list[str], list[Path]]:
    """Build read-only ``.git`` mount flags (translating worktree pointers on Windows)."""
    mounts: list[str] = []
    temp_files: list[Path] = []
    git_entry = code / ".git"
    if not git_entry.exists():
        return mounts, temp_files
    if git_entry.is_dir():
        mounts += ["-v", f"{git_entry}:/src/.git:ro"]
        return mounts, temp_files
    # Worktree pointer file: `gitdir: <path>`
    try:
        raw_git = git_entry.read_text(encoding="utf-8").strip()
    except OSError:
        raw_git = ""
    if not raw_git.startswith("gitdir:"):
        mounts += ["-v", f"{git_entry}:/src/.git:ro"]
        return mounts, temp_files
    raw_target = raw_git.split(":", 1)[1].strip()
    gitdir = Path(raw_target)
    gitdir = (code / gitdir).resolve() if not gitdir.is_absolute() else gitdir.resolve()
    if is_posix:
        mounts += ["-v", f"{git_entry}:/src/.git:ro"]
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
                    pass  # commondir unreadable; fall back to mounting gitdir only
        return mounts, temp_files

    # Windows/non-POSIX container translation: host drive paths (C:/...) are
    # unreadable inside Linux containers. Mount gitdir at /stead-gitdir:ro and
    # override /src/.git with a container-relative pointer file.
    if gitdir.is_dir():
        ptr_dir = Path(tempfile.mkdtemp(prefix="stead-gitptr-"))
        ptr_file = ptr_dir / "gitptr"
        ptr_file.write_text("gitdir: /stead-gitdir\n", encoding="utf-8", newline="\n")
        temp_files.append(ptr_dir)
        mounts += ["-v", f"{ptr_file}:/src/.git:ro"]
        mounts += ["-v", f"{gitdir}:/stead-gitdir:ro"]
        commondir_file = gitdir / "commondir"
        if commondir_file.is_file():
            try:
                rel_common = commondir_file.read_text(encoding="utf-8").strip()
                common = (gitdir / rel_common).resolve()
                if common.is_dir() and common != gitdir:
                    mounts += ["-v", f"{common}:/stead-commondir:ro"]
            except OSError:
                pass  # commondir unreadable; continue with primary gitdir mount
    else:
        mounts += ["-v", f"{git_entry}:/src/.git:ro"]
    return mounts, temp_files


class ContainerIsolationAdapter:
    def __init__(self, kind: str, binary: str):
        self.kind = kind
        self.binary = binary

    def preflight(self, repo_meta: dict) -> list[str]:
        issues: list[str] = []
        try:
            validate_cache_volumes(repo_meta.get("checks_cache_volumes"))
        except IsolationError as exc:
            issues.append(str(exc))
        if not shutil.which(self.binary):
            issues.append(f"checks_isolation is {self.kind!r}, but `{self.binary}` was not found on PATH")
            return issues
        try:
            args = [self.binary, "info", "--format", "{{json .Runtimes}}"] if self.binary == "docker" else [self.binary, "info"]
            proc = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
            if proc.returncode != 0:
                issues.append(
                    f"checks_isolation is {self.kind!r}, but `{self.binary} info` failed (is daemon running?)"
                )
            elif self.kind == "vm":
                runtime = str(repo_meta.get("checks_runtime") or "runsc").strip() or "runsc"
                if runtime not in (proc.stdout or ""):
                    issues.append(
                        f"checks_isolation is 'vm' with runtime {runtime!r}, "
                        f"but Docker did not report runtime {runtime!r}"
                    )
        except (OSError, subprocess.SubprocessError):
            issues.append(f"checks_isolation is {self.kind!r}, but `{self.binary} info` could not be queried")
        return issues

    def build_command(self, code: Path, command: str, image: str, repo_meta: dict,
                      name: str, *, runtime: str = "", is_posix: bool | None = None,
                      extra_env: dict[str, str] | None = None) -> tuple[list[str], list[Path]]:
        posix = (os.name != "nt") if is_posix is None else bool(is_posix)
        cache_volumes = validate_cache_volumes(repo_meta.get("checks_cache_volumes"))
        argv = [
            self.binary, "run", "--rm", "--name", name, "--network", "none",
            "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", "256", "--memory", "2g", "--cpus", "2",
        ]
        if runtime:
            argv += ["--runtime", runtime]
        if posix and self.binary == "docker":
            argv += ["--user", f"{os.getuid()}:{os.getgid()}"]
        for key, value in (extra_env or {}).items():
            argv += ["-e", f"{key}={value}"]
        argv += ["-v", f"{code}:/src"]
        git_mounts, temp_dirs = _worktree_git_mounts(code, posix)
        argv += git_mounts
        for vol_name, container_dest in cache_volumes:
            argv += ["-v", f"{vol_name}:{container_dest}"]
        argv += ["-w", "/src", image, "sh", "-lc", command]
        return argv, temp_dirs

    def run(self, code: Path, command: str, repo_meta: dict, *,
            timeout: int, env: dict[str, str],
            extra_env: dict[str, str] | None = None,
            on_line: Callable[[str], None] | None = None) -> tuple[bool, str, str]:
        image = str(repo_meta.get("checks_image") or "").strip()
        if not image:
            raise IsolationError(
                f"checks_isolation is {self.kind} but checks_image is empty. "
                "Set checks_image on the repo, for example python:3.12-slim."
            )
        name = f"stead-checks-{uuid.uuid4().hex[:12]}"
        runtime = str(repo_meta.get("checks_runtime") or ("runsc" if self.kind == "vm" else "")).strip()
        argv, temp_dirs = self.build_command(
            code, command, image, repo_meta, name, runtime=runtime, extra_env=extra_env
        )
        run_env = dict(env)
        for key in _CONTAINER_CLI_ENV:
            if key in os.environ and key not in run_env:
                run_env[key] = os.environ[key]
        effective_timeout = max(30, int(timeout))
        try:
            if on_line is not None:
                proc = subprocess.Popen(
                    argv, cwd=code, shell=False,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace",
                    bufsize=1, env=run_env,
                )

                def _kill_container(p: subprocess.Popen) -> None:
                    try:
                        subprocess.run(
                            [self.binary, "kill", name],
                            capture_output=True, timeout=30, check=False,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass  # container may already have exited
                    try:
                        p.kill()
                    except OSError:
                        pass  # process may have already exited after container kill

                ok, output = _run_popen_streaming(
                    proc,
                    timeout=effective_timeout,
                    on_line=on_line,
                    on_timeout=_kill_container,
                )
                return ok, output, self.kind
            done = subprocess.run(
                argv, cwd=code, shell=False,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=effective_timeout, env=run_env,
            )
        except subprocess.TimeoutExpired as exc:
            try:
                subprocess.run([self.binary, "kill", name], capture_output=True, timeout=30, check=False)
            except (OSError, subprocess.SubprocessError):
                pass  # container may already have exited
            raise IsolationError(f"checks timed out after {effective_timeout}s") from exc
        except IsolationError:
            raise
        except (OSError, subprocess.SubprocessError) as exc:
            raise IsolationError(f"could not run checks: {exc}") from exc
        finally:
            for d in temp_dirs:
                shutil.rmtree(d, ignore_errors=True)
        output = ((done.stdout or "") + (done.stderr or "")).strip()
        return done.returncode == 0, output, self.kind


class DockerIsolationAdapter(ContainerIsolationAdapter):
    def __init__(self) -> None:
        super().__init__("docker", "docker")


class VmIsolationAdapter(ContainerIsolationAdapter):
    def __init__(self) -> None:
        super().__init__("vm", "docker")


class PodmanIsolationAdapter(ContainerIsolationAdapter):
    def __init__(self) -> None:
        super().__init__("podman", "podman")


_ADAPTERS: dict[str, IsolationAdapter] = {
    "host": HostIsolationAdapter(),
    "docker": DockerIsolationAdapter(),
    "vm": VmIsolationAdapter(),
    "podman": PodmanIsolationAdapter(),
}


def adapter_for_isolation(mode: str) -> IsolationAdapter:
    norm = (mode or "host").strip().lower()
    if norm == "devcontainer":
        cached = _ADAPTERS.get("devcontainer")
        if cached is None:
            devcontainer = importlib.import_module("ctx.devcontainer")
            cached = devcontainer.DevcontainerIsolationAdapter()
            _ADAPTERS["devcontainer"] = cached
        return cached
    adapter = _ADAPTERS.get(norm)
    if adapter is None:
        raise IsolationError(f"invalid checks_isolation {norm!r}")
    return adapter


adapter_for = adapter_for_isolation


def adapter_for_repo(repo_meta: dict) -> IsolationAdapter:
    """Resolve the ``IsolationAdapter`` configured on ``repo_meta``."""
    mode = str((repo_meta or {}).get("checks_isolation") or "host").strip().lower()
    return adapter_for_isolation(mode)


def run_streaming(
    code: Path,
    command: str,
    repo_meta: dict,
    *,
    timeout: int = 900,
    env: dict[str, str] | None = None,
    extra_env: dict[str, str] | None = None,
    on_line: Callable[[str], None] | None = None,
) -> tuple[bool, str, str]:
    """Run ``command`` via the repo's configured IsolationAdapter with optional live line streaming."""
    adapter = adapter_for_repo(repo_meta)
    if env is None:
        run_env = _scrubbed_environment(repo_meta)
        merged_extra = _env_pairs(repo_meta.get("checks_env"))
        if extra_env:
            for key, value in extra_env.items():
                merged_extra[str(key)] = str(value)
    else:
        run_env = env
        merged_extra = extra_env
    return adapter.run(
        code,
        command,
        repo_meta,
        timeout=timeout,
        env=run_env,
        extra_env=merged_extra,
        on_line=on_line,
    )


class LocalEgressProxy:
    """Loopback HTTP CONNECT allowlist proxy for sandboxed CLI executors.

    Permits outbound tunnels ONLY to explicitly allowlisted hostnames (such as
    ``api.openai.com`` or ``api.anthropic.com``) and denies all other targets.
    """

    def __init__(self, allowed_hosts: set[str] | list[str]):
        self.allowed_hosts = frozenset(h.strip().lower() for h in allowed_hosts if h and h.strip())
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        if self._httpd is None:
            return ""
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def is_allowed(self, host: str) -> bool:
        h = (host or "").strip().lower().rstrip(".")
        return h in self.allowed_hosts

    def start(self) -> str:
        proxy = self

        class _ProxyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:
                return

            def do_CONNECT(self) -> None:
                target_host, _, port_str = (self.path or "").partition(":")
                try:
                    port = int(port_str or "443")
                except ValueError:
                    self.send_error(400, "invalid port")
                    return
                if not proxy.is_allowed(target_host):
                    self.send_error(403, f"egress host {target_host!r} is not allowlisted")
                    return
                try:
                    upstream = socket.create_connection((target_host, port), timeout=15)
                except OSError as exc:
                    self.send_error(502, f"upstream connect failed: {exc}")
                    return
                self.send_response(200, "Connection Established")
                self.end_headers()
                client = self.connection
                try:
                    sockets = [client, upstream]
                    while True:
                        readable, _, _ = select.select(sockets, [], [], 30)
                        if not readable:
                            break
                        for sock in readable:
                            data = sock.recv(8192)
                            if not data:
                                return
                            peer = upstream if sock is client else client
                            peer.sendall(data)
                except OSError:
                    pass  # tunnel closed by either peer
                finally:
                    upstream.close()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _ProxyHandler)
        httpd.daemon_threads = True
        self._httpd = httpd
        self._thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def __enter__(self) -> LocalEgressProxy:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()
