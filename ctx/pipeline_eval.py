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
        eval_tests = case.get("eval_tests") or {}
        if isinstance(eval_tests, dict):
            for rel, content in eval_tests.items():
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(content), encoding="utf-8")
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


def _format_eval_spec(case: dict) -> str:
    """Build a valid spec body with Acceptance criteria and Plan for real agent.build() replay."""
    spec_text = str(case.get("spec") or "").strip()
    title = str(case.get("title") or case.get("id") or "Pipeline eval task")
    files = list((case.get("files") or {}).keys())
    first_file = next((f for f in files if not safety.is_test_path(f)), files[0] if files else "app.py")
    # Ensure the description before headings satisfies Stead's 25-word spec gate.
    head_part, sep, tail_part = spec_text.partition("\n## ")
    desc = head_part.strip() or title
    if len(desc.split()) < 28:
        file_list = ", ".join(f"`{f}`" for f in sorted(files)[:6]) or f"`{first_file}`"
        desc = (
            f"{desc}\n\n"
            f"Implement the requested behavior in this repository checkout ({file_list}) "
            "keeping changes minimal, focused, and verified by the configured repository "
            "check command without modifying existing protected test files."
        )
    if sep:
        spec_body = f"{desc}\n## {tail_part}".strip()
        if "## acceptance criteria" in spec_body.lower() and "## plan" in spec_body.lower():
            return spec_body + "\n"
        parts = [spec_body, ""]
    else:
        parts = [desc, ""]
    if "## acceptance criteria" not in "\n".join(parts).lower():
        parts += [
            "## Acceptance criteria",
            f"- [ ] {title}",
            f"- [ ] Repository checks pass (`{case.get('checks') or 'tests'}`)",
            "",
        ]
    if "## plan" not in "\n".join(parts).lower():
        parts += [
            "## Plan",
            f"- Update `{first_file}` to satisfy the specification and verify with repository checks.",
            "",
        ]
    return "\n".join(parts)


def replay_case_agent(root: Path, case: dict, *, role: str = "build",
                      timeout: int = 180, responder=None, max_steps: int = 12,
                      progress=None) -> dict:
    """Execute one pipeline eval case through the real ``agent.build()`` loop in a disposable checkout."""
    import shutil
    import time
    from ctx import agent as agent_mod, db, models as models_mod, spec as spec_mod

    case_id = str(case.get("id") or "unknown")
    title = str(case.get("title") or case_id)
    files = case.get("files") or {}
    checks = str(case.get("checks") or "").strip()
    max_diff_lines = int(case.get("max_diff_lines") or 200)
    expected_checks = bool(case.get("expected_checks", True))
    eval_tests = case.get("eval_tests") or {}

    start = time.monotonic()
    model_name = ""
    role_settings: dict | None = None
    if responder is None:
        role_settings = models_mod.resolve(root, role)
        model_name = str(role_settings.get("name") or "")

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        eval_root = base / "stead"
        repo = base / "repo"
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

        for folder in ("projects", "tasks", "documents", "meetings",
                       "repos", "contributions", "actors"):
            (eval_root / "context" / folder).mkdir(parents=True, exist_ok=True)
        (eval_root / "inbox").mkdir(parents=True, exist_ok=True)
        src_prompts = root / "factories" / "feature-builder" / "prompts"
        if src_prompts.is_dir():
            shutil.copytree(src_prompts, eval_root / "factories" / "feature-builder" / "prompts")
        if (root / "factories" / "feature-builder" / "FACTORY.md").is_file():
            (eval_root / "factories" / "feature-builder").mkdir(parents=True, exist_ok=True)
            shutil.copy2(
                root / "factories" / "feature-builder" / "FACTORY.md",
                eval_root / "factories" / "feature-builder" / "FACTORY.md",
            )
        if role_settings is not None:
            models_mod.set_model(
                eval_root,
                provider=str(role_settings.get("provider") or "custom"),
                name=str(role_settings.get("name") or ""),
                base_url=str(role_settings.get("base_url") or ""),
                api_key=str(role_settings.get("api_key") or ""),
                call_timeout=int(role_settings.get("call_timeout") or 120),
            )
        db.init_db(eval_root)
        # Mirror active production prompt from the caller store when present.
        prod_ver, _ = agent_mod.load_production_prompt(root, "feature-builder")
        if prod_ver:
            conn = db.connect(eval_root)
            try:
                conn.execute("UPDATE prompt_versions SET status = 'retired' WHERE factory = 'feature-builder'")
                conn.execute(
                    "UPDATE prompt_versions SET status = 'production' "
                    "WHERE factory = 'feature-builder' AND version = ?",
                    (prod_ver,),
                )
                conn.commit()
            finally:
                conn.close()

        req_tests = "true" if case.get("require_tests") else "false"
        repo_meta = {
            "id": "repo-eval",
            "type": "repo",
            "title": "Eval Repo",
            "kind": "own",
            "status": "active",
            "reach": "observe",
            "trust_checks": "host",
            "require_tests": req_tests,
            "code_path": repo.as_posix(),
            "checks": checks,
            "created": "2026-01-01",
            "updated": "2026-01-01",
        }
        (eval_root / "context" / "repos" / "eval.md").write_text(
            frontmatter.dumps(repo_meta, ""), encoding="utf-8"
        )
        spec_body = _format_eval_spec(case)
        contrib_meta = {
            "id": "contrib-eval",
            "type": "contribution",
            "title": title,
            "repo": "repo-eval",
            "kind": "issue",
            "number": 1,
            "state": "open",
            "visibility": "public",
            "tags": ["feature-spec"],
            "created": "2026-01-01",
            "updated": "2026-01-01",
        }
        (eval_root / "context" / "contributions" / "contrib-eval.md").write_text(
            frontmatter.dumps(contrib_meta, spec_body), encoding="utf-8"
        )
        spec_mod.approve(eval_root, "contrib-eval")

        try:
            build_res = agent_mod.build(
                eval_root, "contrib-eval",
                responder=responder,
                max_steps=max_steps,
                progress=progress,
                max_minutes=max(1, int(timeout // 60) or 2),
            )
        except Exception as exc:
            elapsed_ms = round((time.monotonic() - start) * 1000)
            return {
                "id": case_id,
                "title": title,
                "source": "live-agent",
                "model": model_name,
                "prompt_version": prod_ver,
                "elapsed_ms": elapsed_ms,
                "checks_passed": False,
                "expected_checks": expected_checks,
                "diff_lines": 0,
                "max_diff_lines": max_diff_lines,
                "within_diff_budget": True,
                "human_acceptance": "pending",
                "passed": False,
                "check_excerpt": str(exc)[-400:],
            }

        diff_lines = int(build_res.get("diff_lines") or 0)
        checks_passed = True
        check_output = ""
        branch = str(build_res.get("branch") or "")
        if branch:
            _git(repo, "checkout", branch)
        if isinstance(eval_tests, dict) and eval_tests:
            for rel, content in eval_tests.items():
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(content), encoding="utf-8")
            if checks:
                checks_passed, check_output, _mode = safety.run_checks(
                    repo, checks, {}, timeout=timeout,
                )

    elapsed_ms = round((time.monotonic() - start) * 1000)
    within_diff_budget = diff_lines <= max_diff_lines
    non_empty_diff = diff_lines > 0
    passed = (
        (checks_passed == expected_checks)
        and within_diff_budget
        and (non_empty_diff if expected_checks else True)
    )
    excerpt = (check_output or "").strip()[-400:]
    if not non_empty_diff and expected_checks:
        excerpt = "no-op: agent build produced zero diff lines"
    return {
        "id": case_id,
        "title": title,
        "source": "live-agent",
        "model": model_name,
        "prompt_version": str(build_res.get("prompt_version") or prod_ver),
        "steps": int(build_res.get("steps") or 0),
        "elapsed_ms": elapsed_ms,
        "checks_passed": checks_passed,
        "expected_checks": expected_checks,
        "diff_lines": diff_lines,
        "max_diff_lines": max_diff_lines,
        "within_diff_budget": within_diff_budget,
        "human_acceptance": "pending",
        "passed": passed,
        "check_excerpt": excerpt,
    }


def replay_case_live(root: Path, case: dict, *, responder=None,
                     role: str = "build", timeout: int = 120,
                     mode: str = "auto", progress=None) -> dict:
    """Run the configured model (or injected ``responder``) against one pipeline eval fixture.

    - Negative fixtures without a ``spec`` (``expected_checks: false``) are replayed
      deterministically so live evals do not ask a model to intentionally break checks.
    - When ``mode="agent"`` or (``mode="auto"`` and ``responder is None``), executes
      the real ``agent.build()`` loop via ``replay_case_agent``.
    - Single-shot ``responder`` mode enforces ``diff_lines > 0`` so a no-op never passes.
    """
    import time
    from ctx import models as models_mod

    expected_checks = bool(case.get("expected_checks", True))
    if not expected_checks and not str(case.get("spec") or "").strip():
        res = replay_case(case, timeout=timeout)
        res["source"] = "fixture-negative"
        return res

    if mode == "agent" or (mode == "auto" and responder is None):
        return replay_case_agent(
            root, case, role=role, timeout=timeout, responder=responder, progress=progress,
        )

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
            "expected_checks": expected_checks,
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
            "expected_checks": expected_checks,
            "diff_lines": 0,
            "max_diff_lines": max_diff_lines,
            "within_diff_budget": True,
            "human_acceptance": "pending",
            "passed": False,
            "check_excerpt": f"model attempted to overwrite protected/test file(s): {', '.join(blocked_tests)}",
        }
    live_case = {**case, "candidate_files": safe_cand, "expected_checks": expected_checks, "human_accepted": None}
    res = replay_case(live_case, timeout=timeout)
    if expected_checks and int(res.get("diff_lines") or 0) == 0:
        res["passed"] = False
        res["check_excerpt"] = "no-op: model produced zero diff lines"
    res["source"] = "live"
    res["model"] = model_name
    res["elapsed_ms"] = elapsed_ms
    return res


def run_pipeline_evals(root: Path, factory_name: str = "feature-builder", *,
                       case_id: str = "", include_history: bool = True,
                       live: bool = False, role: str = "build",
                       responder=None, mode: str = "auto",
                       progress=None) -> dict:
    """Replay fixture cases (and optionally summarize past build-records) and save a report."""
    cases = list_pipeline_cases(root, factory_name)
    if case_id:
        cases = [c for c in cases if c.get("id") == case_id]
        if not cases:
            raise PipelineEvalError(f"pipeline eval case not found: {case_id}")
    results: list[dict] = []
    for idx, c in enumerate(cases, 1):
        if progress is not None:
            progress(f"replaying {c.get('id') or idx} ({idx}/{len(cases)})")
        if live:
            results.append(replay_case_live(
                root, c, responder=responder, role=role,
                mode=mode, progress=progress,
            ))
        else:
            results.append(replay_case(c))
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
