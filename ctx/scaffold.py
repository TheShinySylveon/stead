"""Scaffold a factory folder. Local files only. Does not call a model."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
from pathlib import Path

from ctx import frontmatter

_NAME = re.compile(r"^[a-z][a-z0-9-]{0,40}$")

# What a factory's shadow assemble asks for. Persisted in FACTORY.md frontmatter.
INPUTS = ("project", "contribution", "repo", "none")
TEMPLATES = ("", "inbound-pr-triage")


class ScaffoldError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _factory_dir(root: Path, name: str) -> Path | None:
    """The factories/<name> directory, found by enumeration — never by building a
    path from user input (same read-side pattern as objects.find). None if absent."""
    base = root / "factories"
    if not base.is_dir():
        return None
    for path in base.iterdir():
        if path.is_dir() and path.name == name:
            return path
    return None


def scaffold(root: Path, name: str = "", title: str = "",
             input_kind: str = "project", *, template: str = "") -> Path:
    """Create factories/<name>/ with a definition, v1 prompt, and one eval.

    ``input_kind`` (project / contribution / repo / none) is persisted in
    FACTORY.md frontmatter so the cockpit knows what the factory's assemble
    form asks for. ``template`` optionally seeds a built-in preset such as
    ``inbound-pr-triage``."""
    template = (template or "").strip()
    if template not in TEMPLATES:
        raise ScaffoldError(
            "template must be one of "
            + ", ".join(t or "(blank)" for t in TEMPLATES)
        )
    if template == "inbound-pr-triage":
        name = (name or "").strip() or "inbound-pr-triage"
        title = (title or "").strip() or "Inbound OSS PR triage"
        input_kind = "repo"
    else:
        name = (name or "").strip()
        title = (title or "").strip()
        input_kind = (input_kind or "project").strip()
    if not _NAME.match(name):
        raise ScaffoldError("name must be lowercase letters, numbers, and hyphens")
    if not title or len(title) > 80:
        raise ScaffoldError("title is required and must be at most 80 characters")
    if input_kind not in INPUTS:
        raise ScaffoldError(f"input must be one of {', '.join(INPUTS)}")
    if _factory_dir(root, name) is not None:
        raise ScaffoldError(f"factory already exists: {name}")
    base = os.path.realpath(root / "factories")
    target = os.path.realpath(os.path.join(base, name))
    if not target.startswith(base + os.sep):
        raise ScaffoldError("factory name must stay inside factories/")
    Path(target).mkdir(parents=True)
    folder = _factory_dir(root, name)
    (folder / "prompts").mkdir()
    (folder / "evals").mkdir()
    if template == "inbound-pr-triage":
        trigger_cmd = f"`python -m stead factory run --factory {name} --repo REPO_ID --shadow`"
        definition = (
            f"# FACTORY: {name}\n\n{title}\n\n"
            "Strictly read-only OSS maintainer PR triage. Summarizes deterministic triage "
            "buckets locally without posting upstream comments, pushing, or merging.\n\n"
            "## Trigger\n\n"
            f"{trigger_cmd}\n\n"
            "## Must not\n\n"
            "- Invent facts, PR numbers, or file paths that are not in the bundle.\n"
            "- Post upstream GitHub comments, approve/merge PRs, or push.\n"
        )
        fm: dict = {"input": input_kind, "title": title, "template": template}
        prompt_text = (
            f"# Prompt v1 — {name}\n\n"
            "You are assisting an open-source maintainer with strictly read-only PR triage.\n"
            "Review the deterministic triage bundle below the separator.\n\n"
            "Produce a concise, actionable triage brief:\n"
            "1. **Quick wins** — highlight `quick_win` PRs ready for a fast human review.\n"
            "2. **Contested / duplicate PRs** — call out `contested` PRs sharing closing issues or overlapping files and suggest how to compare them.\n"
            "3. **Anti-slop & gate risks** — flag `slop_or_gate_risk` PRs touching CI/protected paths, failing CI, or showing slop/hollow-test findings.\n"
            "4. **Architecture & deeper review** — summarize `needs_arch_review` PRs (large diffs, pending CI, or missing tests) and recommend a review order.\n\n"
            "Hard rules: stay strictly inside the bundle, cite exact PR numbers and ids, and NEVER post upstream comments, push, or merge.\n"
        )
        eval_case = {
            "id": f"eval-{name}",
            "factory": name,
            "title": title,
            "input": "A deterministic inbound PR triage bundle for one repository.",
            "pass_criteria": (
                "Reviews the deterministic triage buckets, highlights quick wins, "
                "flags duplicate or contested PRs, points out anti-slop and test/gate "
                "risks, stays inside the bundle, and never posts upstream comments, "
                "pushes, or merges."
            ),
        }
    else:
        trigger_hint = (
            f"`python -m stead factory run --factory {name} --repo REPO_ID --shadow`"
            if input_kind == "repo"
            else f"`python -m stead factory run --factory {name} --shadow`"
        )
        definition = (
            f"# FACTORY: {name}\n\n{title}\n\n"
            "Assembly drafts locally. It does not post, push, or merge.\n\n"
            "## Trigger\n\n"
            f"{trigger_hint}\n\n"
            "## Must not\n\n"
            "- Invent facts that are not in the bundle.\n"
            "- Write to GitHub.\n"
        )
        fm = {"input": input_kind, "title": title}
        prompt_text = (
            f"# Prompt v1 — {name}\n\n"
            f"Draft from the bundle below the separator. The job is: {title}.\n"
            "Do not invent facts. Do not post, push, or merge.\n"
        )
        eval_case = {
            "id": f"eval-{name}",
            "factory": name,
            "title": title,
            "input": "A bundle for this factory.",
            "pass_criteria": (
                "The draft stays inside the bundle. It does not invent facts. "
                "It does not post, push, or merge."
            ),
        }
    (folder / "FACTORY.md").write_text(
        frontmatter.dumps(fm, definition),
        encoding="utf-8",
    )
    (folder / "prompts" / "v1.md").write_text(prompt_text, encoding="utf-8")
    (folder / "evals" / f"eval-{folder.name}.json").write_text(
        json.dumps(eval_case, indent=2) + "\n",
        encoding="utf-8",
    )
    return folder


def factory_meta(root: Path, name: str) -> dict:
    """The frontmatter a factory declares in FACTORY.md (input, title), or {}."""
    folder = _factory_dir(root, name)
    if folder is None:
        return {}
    path = folder / "FACTORY.md"
    if not path.is_file():
        return {}
    try:
        meta, _body = frontmatter.parse(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return meta


def _shipped_factories() -> set[str]:
    from ctx import factory
    return {factory.DIGEST_FACTORY, factory.MAINTENANCE_FACTORY,
            factory.FEATURE_BUILDER_FACTORY, "weekly-project-status"}


def _clear_readonly(func, path, _exc):
    """Windows rmtree helper: clear a read-only bit and retry the removal."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def delete_factory(root: Path, name: str, force: bool = False) -> dict:
    """Remove factories/<name>/. Refuses the four shipped factories and any
    factory with run logs (the audit trail) unless ``force`` is set."""
    name = (name or "").strip()
    if not _NAME.match(name):
        raise ScaffoldError("name must be lowercase letters, numbers, and hyphens")
    folder = _factory_dir(root, name)
    if folder is None:
        raise ScaffoldError(f"factory not found: {name}")
    if name in _shipped_factories() and not force:
        raise ScaffoldError(
            f"{name} is a shipped factory; pass --force to delete it")
    runs = folder / "runs"
    if runs.is_dir() and any(runs.iterdir()) and not force:
        raise ScaffoldError(
            f"{name} has run logs (the audit trail); pass --force to delete them too")
    shutil.rmtree(folder, onerror=_clear_readonly)
    return {"name": name}
