"""Pluggable headless CLI executor inside Stead's sandbox (#54).

When a repo configures ``executor: cli`` and ``executor_command: "..."``, Stead
delegates the edit loop to that headless agent CLI while keeping Stead's spec
approval gate, bundle assembly, reach ladder, protected-path and secret-file
post-verification, ``checks:`` verification, isolated branch commit, publish,
merge, and write-back ledger.

Containment requirement: ``executor: cli`` is refused unless checks/execution
are sandboxed (``checks_isolation: docker`` + ``checks_image``) or the repo
explicitly accepts host execution with ``trust_checks: host``.
"""

from __future__ import annotations

import os
from pathlib import Path

from ctx import safety

CLI_PRESETS: dict[str, str] = {
    "claude-code": 'claude -p "$(cat {prompt_file})" --permission-mode acceptEdits',
    "codex": "codex exec --prompt-file {prompt_file}",
    "gemini-cli": 'gemini -p "$(cat {prompt_file})"',
    "opencode": "opencode run --file {prompt_file}",
    "aider": "aider --yes-always --message-file {prompt_file}",
}
EXECUTORS = ("builtin", "cli", *CLI_PRESETS.keys())
PROMPT_FILENAME = ".stead-executor-prompt.md"


class ExecutorError(Exception):
    """Raised when the pluggable executor cannot run or violates containment."""


def executor_kind(repo_meta: dict) -> str:
    raw = str(repo_meta.get("executor") or "builtin").strip().lower()
    if raw in CLI_PRESETS:
        return "cli"
    return raw or "builtin"


def validate_executor(repo_meta: dict) -> tuple[str, str]:
    """Return ``(kind, command)`` or raise ExecutorError if misconfigured."""
    raw = str(repo_meta.get("executor") or "builtin").strip().lower() or "builtin"
    if raw not in EXECUTORS:
        raise ExecutorError(f"invalid executor {raw!r}; expected one of {', '.join(EXECUTORS)}")
    if raw == "builtin":
        return "builtin", ""
    preset = raw if raw in CLI_PRESETS else str(repo_meta.get("executor_preset") or "").strip().lower()
    command = str(repo_meta.get("executor_command") or "").strip()
    if not command and preset:
        if preset not in CLI_PRESETS:
            raise ExecutorError(
                f"invalid executor_preset {preset!r}; expected one of {', '.join(CLI_PRESETS)}"
            )
        command = CLI_PRESETS[preset]
    if not command:
        raise ExecutorError(
            "executor is set to 'cli' but executor_command is empty. Set "
            "`executor_command` or choose a preset (claude-code, codex, gemini-cli, opencode, aider)."
        )
    if not safety.checks_trusted(repo_meta):
        raise ExecutorError(
            "refusing to run a pluggable CLI executor on an untrusted host. Set "
            "`checks_isolation: docker` (or `vm`/`podman`) and `checks_image` on the repo, or set "
            "`trust_checks: host` to explicitly accept host execution."
        )
    return "cli", command


def _egress_allowlist(repo_meta: dict) -> list[str]:
    raw = repo_meta.get("executor_egress_allowlist")
    if isinstance(raw, list):
        return [str(h).strip() for h in raw if str(h).strip()]
    if isinstance(raw, str):
        return [h.strip() for h in raw.split(",") if h.strip()]
    return []


def run_cli_executor(code: Path, prompt_text: str, repo_meta: dict, *,
                     timeout: int = 900) -> tuple[bool, str, str]:
    """Execute ``executor_command`` inside ``code`` using ``safety.run_checks``.

    Writes ``prompt_text`` to ``.stead-executor-prompt.md`` inside ``code`` so
    it is visible both on host and inside a Docker mount (``/src``), expands
    ``{prompt_file}`` in the command template, and removes the temporary prompt
    file in ``finally:`` before post-checks and git staging.
    """
    _kind, template = validate_executor(repo_meta)
    prompt_path = code / PROMPT_FILENAME
    if prompt_path.exists() or prompt_path.is_symlink():
        raise ExecutorError(
            f"refusing to overwrite existing path {PROMPT_FILENAME} in checkout")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(str(prompt_path), flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(prompt_text)
    except OSError as exc:
        raise ExecutorError(f"could not create executor prompt file: {exc}") from exc
    command = template.replace("{prompt_file}", PROMPT_FILENAME)
    allowlist = _egress_allowlist(repo_meta)
    proxy = None
    effective_meta = repo_meta
    if allowlist:
        from ctx.isolation import LocalEgressProxy
        proxy = LocalEgressProxy(allowlist)
        proxy_url = proxy.start()
        merged_env = dict(safety._env_pairs(repo_meta.get("checks_env")))
        merged_env.update({
            "HTTP_PROXY": proxy_url,
            "HTTPS_PROXY": proxy_url,
            "http_proxy": proxy_url,
            "https_proxy": proxy_url,
        })
        effective_meta = dict(repo_meta)
        effective_meta["checks_env"] = merged_env
    try:
        return safety.run_checks(code, command, effective_meta, timeout=timeout)
    finally:
        if proxy is not None:
            proxy.stop()
        try:
            if not prompt_path.is_symlink():
                prompt_path.unlink()
        except OSError:
            pass  # best-effort cleanup of temporary prompt file


def verify_executor_changes(changed_entries: list[tuple[str, str]],
                            base_tracked: set[str],
                            repo_meta: dict, *,
                            ghost: bool = False,
                            spec_only: bool = False) -> tuple[list[str], list[str]]:
    """Verify all paths touched by a CLI executor against Stead's containment rules.

    Returns ``(changed_paths, deleted_paths)`` or raises ``ExecutorError`` on
    any protected-path, secret-file, ghost-mode, or spec-rung violation.
    """
    from ctx import autonomy
    base_cf = {p.casefold() for p in base_tracked}
    changed: list[str] = []
    deleted: list[str] = []
    for rel, status in changed_entries:
        if rel == PROMPT_FILENAME or rel.startswith(".git/"):
            continue
        if ghost and Path(rel).suffix.lower() not in {".md", ".markdown", ".mdx"}:
            raise ExecutorError(
                f"ghost reach allows markdown docs/specs only; executor touched {rel}")
        if spec_only:
            violations = autonomy.spec_rung_violations([rel])
            if violations:
                raise ExecutorError(
                    f"spec reach allows markdown/docs changes only; executor touched {rel}")
        if safety.secret_by(rel):
            raise ExecutorError(f"executor touched secret-like file: {rel}")
        protected = safety.protected_by(rel, repo_meta)
        if protected:
            is_new = rel.casefold() not in base_cf and status.strip() in {"??", "A", "AM"}
            allowed_test = (
                is_new
                and protected in safety.TEST_GLOBS
                and safety.test_addition_allowed(rel, repo_meta)
            )
            if not allowed_test:
                raise ExecutorError(
                    f"executor modified protected path {rel} ({protected}). "
                    "The repo can allow it with allow_test_edits, allow_ci_edits, "
                    "or protected_paths."
                )
        if status.strip() == "D" or status.startswith("D"):
            deleted.append(rel)
        else:
            changed.append(rel)
    return sorted(set(changed)), sorted(set(deleted))
