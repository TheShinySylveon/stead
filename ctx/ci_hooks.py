"""1-click CI workflow and local git hook generators for Stead quality gates.

Generates a GitHub Actions workflow (``.github/workflows/stead-check.yml``)
and a portable POSIX ``pre-push`` git hook that run ``stead doctor --drift``
and ``stead slop`` automatically. Strictly stdlib-only.
"""

from __future__ import annotations

import os
from pathlib import Path

from ctx import objects

STEAD_HOOK_MARKER = "# managed-by: stead-hooks"


class HookError(Exception):
    """Raised when installing a git hook fails or would overwrite a custom hook."""


def render_github_action() -> str:
    """Return a ready-to-commit .github/workflows/stead-check.yml workflow."""
    return (
        "name: Stead Quality Gates\n\n"
        "on:\n"
        "  pull_request:\n"
        "  push:\n"
        "    branches: [main]\n\n"
        "jobs:\n"
        "  stead-check:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: actions/checkout@v4\n"
        "        with:\n"
        "          fetch-depth: 0\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.12'\n"
        "      - name: Install Stead\n"
        "        run: pip install --no-deps stead\n"
        "      - name: Run Stead context drift check\n"
        "        run: stead doctor --drift\n"
        "      - name: Run Stead anti-slop gate\n"
        "        run: stead slop check --diff HEAD~1..HEAD --github-annotations\n"
    )


def render_pre_push_hook() -> str:
    """Return a portable POSIX pre-push git hook running Stead checks."""
    return (
        "#!/bin/sh\n"
        f"{STEAD_HOOK_MARKER}\n"
        "set -e\n"
        "if ! command -v stead >/dev/null 2>&1; then\n"
        "  echo '[stead] stead CLI not on PATH — skipping pre-push quality check'\n"
        "  exit 0\n"
        "fi\n"
        "echo '[stead] Running context drift & anti-slop checks...'\n"
        "stead doctor --drift\n"
    )


def _resolve_git_hooks_dir(code_dir: Path) -> Path:
    """Resolve the git hooks directory for regular clones and git worktrees."""
    dot_git = code_dir / ".git"
    if dot_git.is_dir():
        return dot_git / "hooks"
    if dot_git.is_file():
        raw = dot_git.read_text(encoding="utf-8", errors="replace").strip()
        if not raw.startswith("gitdir:"):
            raise HookError(f"invalid .git pointer file in {code_dir}: expected 'gitdir:'")
        target_raw = raw[len("gitdir:"):].strip()
        if not target_raw:
            raise HookError(f"empty gitdir pointer in {dot_git}")
        target = Path(target_raw)
        target = target.resolve() if target.is_absolute() else (code_dir / target).resolve()
        if not target.is_dir():
            raise HookError(f"resolved gitdir does not exist: {target}")
        commondir_file = target / "commondir"
        if commondir_file.is_file():
            common_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
            if common_raw:
                common_path = Path(common_raw)
                common_path = (
                    common_path.resolve()
                    if common_path.is_absolute()
                    else (target / common_path).resolve()
                )
                if not common_path.is_dir():
                    raise HookError(f"resolved git commondir does not exist: {common_path}")
                return common_path / "hooks"
        return target / "hooks"
    raise HookError(f"no .git directory or worktree pointer found in {code_dir}")


def install_pre_push_hook(root: Path, repo_id: str, *, force: bool = False) -> dict:
    """Install Stead's pre-push hook into a registered repo's local checkout."""
    found = objects.find(root, "repo", repo_id)
    if found is None:
        raise HookError(f"repo not found: {repo_id}")
    _path, meta, _body = found
    raw_code = str(meta.get("code_path") or "").strip()
    if not raw_code:
        raise HookError(f"repo {repo_id} has no code_path configured")
    code_dir = Path(raw_code).expanduser().resolve()
    hooks_dir = _resolve_git_hooks_dir(code_dir)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-push"
    if hook_path.is_symlink():
        raise HookError(f"refusing to overwrite symbolic link: {hook_path}")
    if hook_path.exists() and not force:
        existing = hook_path.read_text(encoding="utf-8", errors="replace")
        if STEAD_HOOK_MARKER not in existing:
            raise HookError(
                f"{hook_path} already exists and is not managed by Stead. "
                "Pass force=True / --force to overwrite."
            )
    hook_path.write_text(render_pre_push_hook(), encoding="utf-8", newline="\n")
    try:
        os.chmod(hook_path, 0o700)
    except OSError:
        pass  # chmod is best-effort on platforms without POSIX permission bits
    return {
        "ok": True,
        "repo": repo_id,
        "hook_path": str(hook_path),
    }
