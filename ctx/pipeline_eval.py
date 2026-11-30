"""Code-pipeline evals for feature-builder: replay past specs and fixture cases.

Unlike digest-style prompt evals, a code-pipeline eval replays a spec inside a
disposable git checkout, executes the repo's ``checks`` command (through
``safety.run_checks`` with scrubbed environment), measures the actual git diff
size (lines added + removed), and combines that with human acceptance (either
from the fixture or from recorded ``build-record`` rubric verdicts in
``context/documents/``).

Fixture checks run on the host with a scrubbed environment via
``safety.run_checks`` (so fixture commands themselves are not network-isolated).
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from ctx import frontmatter, safety

_FACTORY_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class PipelineEvalError(Exception):
    pass


def _safe_factory_dir(root: Path, factory_name: str) -> Path:
    name = (factory_name or "").strip()
    if not _FACTORY_NAME_RE.match(name):
        raise PipelineEvalError(f"invalid factory name: {factory_name!r}")
    base = (root / "factories").resolve()
    if base.is_dir():
        for child in base.iterdir():
            if child.is_dir() and child.name == name:
                return child
    raise PipelineEvalError(f"factory not found: {name!r}")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, check=True,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return done.stdout or ""


def _diff_line_count(cwd: Path) -> int:
    """Total added + removed lines across unstaged and staged changes vs HEAD."""
    raw = _git(cwd, "diff", "--numstat", "HEAD")
    total = 0
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        for cell in parts[:2]:
            if cell.isdigit():
                total += int(cell)
    return total


def list_pipeline_cases(root: Path, factory_name: str = "feature-builder") -> list[dict]:
    """Load all code-pipeline fixture cases from ``factories/<name>/evals/pipeline/*.json``."""
    folder = _safe_factory_dir(root, factory_name) / "evals" / "pipeline"
    if not folder.is_dir():
        return []
    cases: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PipelineEvalError(f"invalid pipeline eval {path.name}: {exc}") from exc
        if not isinstance(data, dict) or not data.get("id"):
            raise PipelineEvalError(f"pipeline eval {path.name} missing id")
        data["_path"] = path.relative_to(root.resolve()).as_posix()
        cases.append(data)
    return cases


def replay_case(case: dict, *, timeout: int = 120) -> dict:
    """Replay one pipeline eval fixture in a disposable git checkout.

    Scores on three code-pipeline metrics:
      1. ``checks_passed``: did the fixture's ``checks`` command exit 0?
      2. ``diff_lines`` vs ``max_diff_lines``: is the diff within size budget?
      3. ``human_acceptance``: ``"accepted"`` | ``"rejected"`` | ``"pending"``.
    """
    case_id = str(case.get("id") or "unknown")
    title = str(case.get("title") or case_id)
    files = case.get("files") or {}
    candidate_files = case.get("candidate_files") or {}
    checks = str(case.get("checks") or "").strip()
    max_diff_lines = int(case.get("max_diff_lines") or 200)
    expected_checks = bool(case.get("expected_checks", True))
    raw_accept = case.get("human_accepted")
    if raw_accept is True:
        human_acceptance = "accepted"
    elif raw_accept is False:
        human_acceptance = "rejected"
    else:
        human_acceptance = "pending"

    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.email", "eval@stead.local")
        _git(repo, "config", "user.name", "Stead Eval")

        for rel, content in files.items():
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "baseline", "--allow-empty")

        for rel, content in candidate_files.items():
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")

        diff_lines = _diff_line_count(repo)
        checks_passed = True
        check_output = ""
        if checks:
            checks_passed, check_output, _mode = safety.run_checks(
                repo, checks, {}, timeout=timeout,
            )

    within_diff_budget = diff_lines <= max_diff_lines
    passed = (
        (checks_passed == expected_checks)
        and within_diff_budget
        and human_acceptance != "rejected"
    )
    return {
        "id": case_id,
        "title": title,
        "source": "fixture",
        "checks_passed": checks_passed,
        "expected_checks": expected_checks,
        "diff_lines": diff_lines,
        "max_diff_lines": max_diff_lines,
        "within_diff_budget": within_diff_budget,
        "human_acceptance": human_acceptance,
        "passed": passed,
        "check_excerpt": (check_output or "").strip()[-400:],
    }


def past_spec_scores(root: Path) -> list[dict]:
    """Summarize recorded ``build-record`` documents as code-pipeline eval entries."""
    docs_dir = root / "context" / "documents"
    if not docs_dir.is_dir():
        return []
    entries: list[dict] = []
    for path in sorted(docs_dir.glob("*.md")):
        try:
            meta, _body = frontmatter.parse(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tags = meta.get("tags") or []
        if "build-record" not in tags:
            continue
        outcome = str(meta.get("outcome") or "").lower()
        checks_passed = outcome in {"committed", "published", "merged", "pass", "ok"}
        correct_raw = str(meta.get("correct") or "").strip().lower()
        if correct_raw == "true":
            human_acceptance = "accepted"
        elif correct_raw == "false":
            human_acceptance = "rejected"
        else:
            human_acceptance = "pending"
        diff_lines_raw = meta.get("diff_lines")
        try:
            diff_lines = int(diff_lines_raw) if diff_lines_raw is not None else None
        except (TypeError, ValueError):
            diff_lines = None
        entries.append({
            "id": str(meta.get("id") or path.stem),
            "title": str(meta.get("title") or path.stem),
            "source": "build-record",
            "contribution": str(meta.get("contribution") or ""),
            "checks_passed": checks_passed,
            "diff_lines": diff_lines,
            "human_acceptance": human_acceptance,
            "passed": checks_passed and human_acceptance != "rejected",
        })
    return entries


def replay_case_live(root: Path, case: dict, *, responder=None,
                     role: str = "build", timeout: int = 120) -> dict:
    """Run the configured model (or injected ``responder``) against one pipeline eval fixture."""
    import time
    from ctx import models as models_mod

    case_id = str(case.get("id") or "unknown")
    title = str(case.get("title") or case_id)
    files = case.get("files") or {}
    checks = str(case.get("checks") or "").strip()
    max_diff_lines = int(case.get("max_diff_lines") or 200)
    spec_text = str(case.get("spec") or title)

    file_listing = "\n\n".join(
        f"### {rel}\n```\n{content}\n```" for rel, content in sorted(files.items())
    )
    prompt = (
        f"You are evaluating a code-pipeline task.\n"
        f"Spec:\n{spec_text}\n\n"
        f"Check command: `{checks}`\n\n"
        f"Current files:\n{file_listing}\n\n"
        "Return ONLY a JSON object with a single key `files` mapping relative paths to their full updated file contents."
    )
    start = time.monotonic()
    model_name = ""
    if responder is None:
        settings = models_mod.resolve(root, role)
        model_name = str(settings.get("name") or "")
        raw_reply = models_mod.complete(prompt, settings, timeout=timeout, temperature=0)
    else:
        raw_reply = str(responder(prompt))
    elapsed_ms = round((time.monotonic() - start) * 1000)

    cleaned = raw_reply.strip()
    if cleaned.startswith("```"):
        cleaned = "\n".join(cleaned.splitlines()[1:])
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3].rstrip()
    try:
        parsed = json.loads(cleaned)
        cand = parsed.get("files") if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        cand = None
    if not isinstance(cand, dict) or not cand:
        return {
            "id": case_id,
            "title": title,
            "source": "live",
            "model": model_name,
            "elapsed_ms": elapsed_ms,
            "checks_passed": False,
            "expected_checks": True,
            "diff_lines": 0,
            "max_diff_lines": max_diff_lines,
            "within_diff_budget": True,
            "human_acceptance": "pending",
            "passed": False,
            "check_excerpt": "model did not return a valid JSON {\"files\": {...}} payload",
        }
    # Guard against path traversal and overwriting fixture test/check files.
    safe_cand: dict[str, str] = {}
    blocked_tests: list[str] = []
    for rel, content in cand.items():
        rel_s = str(rel).replace("\\", "/").lstrip("/")
        if not rel_s or ".." in Path(rel_s).parts:
            continue
        if safety.is_test_path(rel_s) or safety.protected_by(rel_s, {}):
            blocked_tests.append(rel_s)
            continue
        safe_cand[rel_s] = str(content)
    if blocked_tests:
        return {
            "id": case_id,
            "title": title,
            "source": "live",
            "model": model_name,
            "elapsed_ms": elapsed_ms,
            "checks_passed": False,
            "expected_checks": True,
            "diff_lines": 0,
            "max_diff_lines": max_diff_lines,
            "within_diff_budget": True,
            "human_acceptance": "pending",
            "passed": False,
            "check_excerpt": f"model attempted to overwrite protected/test file(s): {', '.join(blocked_tests)}",
        }
    live_case = {**case, "candidate_files": safe_cand, "expected_checks": True, "human_accepted": None}
    res = replay_case(live_case, timeout=timeout)
    res["source"] = "live"
    res["model"] = model_name
    res["elapsed_ms"] = elapsed_ms
    return res


def run_pipeline_evals(root: Path, factory_name: str = "feature-builder", *,
                       case_id: str = "", include_history: bool = True,
                       live: bool = False, role: str = "build",
                       responder=None) -> dict:
    """Replay fixture cases (and optionally summarize past build-records) and save a report."""
    cases = list_pipeline_cases(root, factory_name)
    if case_id:
        cases = [c for c in cases if c.get("id") == case_id]
        if not cases:
            raise PipelineEvalError(f"pipeline eval case not found: {case_id}")
    if live:
        results = [replay_case_live(root, c, responder=responder, role=role) for c in cases]
    else:
        results = [replay_case(c) for c in cases]
    history = past_spec_scores(root) if (include_history and not case_id) else []
    passed = sum(1 for r in results if r["passed"])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = {
        "factory": factory_name,
        "timestamp": stamp,
        "total": len(results),
        "passed": passed,
        "pass_rate": (passed / len(results)) if results else 0.0,
        "cases": results,
        "history": history,
    }
    out_dir = _safe_factory_dir(root, factory_name) / "evals" / "pipeline-runs"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{stamp}.json"
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        report["saved"] = out_path.relative_to(root.resolve()).as_posix()
    except OSError as exc:
        raise PipelineEvalError(f"could not save pipeline eval report: {exc}") from exc
    return report
