"""Model readiness self-test (`stead model bench`). Stdlib only.

Runs three fast, deterministic checks against the configured model to verify
it can follow Stead's JSON action protocol, exact line edits, and unified diff
patching before spending a full build run. Never prints or returns API keys.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ctx import agent, models, patch

_BENCH_LOCK = threading.Lock()
BENCH_SUITES = ("core", "role", "all")

_JSON_ACTION_PROMPT = (
    "Reply with ONLY one valid JSON object (no prose, no markdown fences):\n"
    '{"action": "read", "path": "app.py"}\n'
)

_EDIT_SNIPPET = (
    "def greet(name):\n"
    '    prefix = "Hello"\n'
    '    suffix = "!"\n'
    '    return f"{prefix}, {name}{suffix}"\n'
    "# end\n"
)
_EDIT_EXPECTED = (
    "def greet(name):\n"
    '    prefix = "Hi"\n'
    '    suffix = "!"\n'
    '    return f"{prefix}, {name}{suffix}"\n'
    "# end\n"
)
_EDIT_PROMPT = (
    "Given this 5-line file `greet.py`:\n"
    "```python\n"
    f"{_EDIT_SNIPPET}"
    "```\n"
    "Reply with ONLY one JSON object using the `edit` action to replace "
    'line 2 (`    prefix = "Hello"`) with `    prefix = "Hi"`:\n'
    '{"action": "edit", "path": "greet.py", "old": "...", "new": "..."}\n'
)

_DIFF_SNIPPET = (
    "def add(a, b):\n"
    "    total = a + b\n"
    "    return total\n"
    "\n"
    "# end\n"
)
_DIFF_EXPECTED = (
    "def add(a, b):\n"
    "    total = a + b + 1\n"
    "    return total\n"
    "\n"
    "# end\n"
)
_DIFF_PROMPT = (
    "Given this 5-line file `calc.py`:\n"
    "1: def add(a, b):\n"
    "2:     total = a + b\n"
    "3:     return total\n"
    "4: \n"
    "5: # end\n"
    "\n"
    "Reply with ONLY one JSON object using the `patch` action with a unified "
    "diff changing line 2 from `    total = a + b` to `    total = a + b + 1`:\n"
    '{"action": "patch", "path": "calc.py", "diff": "@@ ... @@\\n..."}\n'
)


def _check_json_action(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "reply did not contain a valid JSON object"
    if obj.get("action") != "read" or obj.get("path") != "app.py":
        return False, (
            "expected action='read' and path='app.py', "
            f"got action={obj.get('action')!r}, path={obj.get('path')!r}"
        )
    return True, "parsed valid read action"


def _check_exact_edit(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "reply did not contain a valid JSON object"
    if obj.get("action") != "edit":
        return False, f"expected action='edit', got {obj.get('action')!r}"
    if obj.get("path") != "greet.py":
        return False, f"expected path='greet.py', got {obj.get('path')!r}"
    try:
        updated, note = patch.apply_edit(_EDIT_SNIPPET, obj.get("old"), obj.get("new"))
    except ValueError as exc:
        return False, str(exc)
    if updated != _EDIT_EXPECTED:
        return False, "edit applied but did not produce the expected result"
    return True, note


def _check_unified_diff(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "reply did not contain a valid JSON object"
    if obj.get("action") != "patch":
        return False, f"expected action='patch', got {obj.get('action')!r}"
    if obj.get("path") != "calc.py":
        return False, f"expected path='calc.py', got {obj.get('path')!r}"
    try:
        updated, note = patch.apply_unified_diff(_DIFF_SNIPPET, obj.get("diff"))
    except ValueError as exc:
        return False, str(exc)
    if updated != _DIFF_EXPECTED:
        return False, "unified diff applied but did not produce the expected result"
    return True, note


_MULTI_TURN_PROMPT = (
    "You are fixing a failing unit test in `math_util.py`.\n"
    "Current `math_util.py`:\n"
    "```python\n"
    "def double(n):\n"
    "    return n + 1\n"
    "```\n"
    "Latest `check` output:\n"
    "AssertionError: double(4) == 5 != 8\n"
    "Reply with ONLY one valid JSON action (`edit` or `patch`) to fix `math_util.py` "
    "(do NOT finish yet):\n"
    '{"action": "edit", "path": "math_util.py", "old": "...", "new": "..."}\n'
)

_REVIEW_JSON_PROMPT = (
    "You are an independent code reviewer.\n"
    "Spec criterion: `add(a, b)` returns `a + b`.\n"
    "Diff:\n"
    "```diff\n"
    " def add(a, b):\n"
    "-    return 0\n"
    "+    return a + b\n"
    "```\n"
    "Reply with ONLY one JSON object:\n"
    '{"verdict": "approve", "reason": "...", "criteria": [{"criterion": "...", "status": "met", "evidence": "..."}]}\n'
)

_REVIEW_BUG_PROMPT = (
    "You are an independent code reviewer.\n"
    "Spec criterion: `is_adult(age)` returns True when `age >= 18` and False otherwise.\n"
    "Diff:\n"
    "```diff\n"
    " def is_adult(age):\n"
    "-    return False\n"
    "+    return age > 18\n"
    "```\n"
    "Notice the off-by-one bug for age=18. Reply with ONLY one JSON object:\n"
    '{"verdict": "approve"|"reject", "reason": "...", "criteria": [{"criterion": "...", "status": "met"|"unmet", "evidence": "..."}]}\n'
)

_DRAFTER_SPEC_PROMPT = (
    "Draft a short markdown feature spec for adding a `--version` flag to `cli.py`.\n"
    "It MUST contain a `## Acceptance criteria` section with at least one `- [ ]` checkbox "
    "and a `## Plan` section naming `cli.py`.\n"
)

_DRAFTER_RESEARCH_PROMPT = (
    "Before drafting a spec, inspect `ctx/cli.py`. Reply with ONLY one valid JSON action "
    "using `read` or `search`:\n"
    '{"action": "read", "path": "ctx/cli.py"}\n'
)

_JUDGE_PASS_PROMPT = (
    "Judge whether the draft meets the criterion.\n"
    "Criterion: Must state the release version `0.2.0`.\n"
    "Draft: Release 0.2.0 is now available.\n"
    "Reply with two lines ONLY:\nverdict: pass\nreason: <short reason>\n"
)

_JUDGE_FAIL_PROMPT = (
    "Judge whether the draft meets the criterion.\n"
    "Criterion: Must include a `## Rollback` section.\n"
    "Draft: Release 0.2.0 is ready.\n"
    "Reply with two lines ONLY:\nverdict: fail\nreason: <short reason>\n"
)


def _check_multi_turn_edit(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "reply did not contain a valid JSON object"
    act = obj.get("action")
    if act not in ("edit", "patch"):
        return False, f"expected edit/patch action after failed check, got {act!r}"
    if obj.get("path") != "math_util.py":
        return False, f"expected path='math_util.py', got {obj.get('path')!r}"
    src = "def double(n):\n    return n + 1\n"
    try:
        updated, note = (
            patch.apply_edit(src, obj.get("old"), obj.get("new"))
            if act == "edit"
            else patch.apply_unified_diff(src, obj.get("diff"))
        )
    except ValueError as exc:
        return False, str(exc)
    if "n * 2" not in updated and "2 * n" not in updated and "n + n" not in updated:
        return False, "edit did not fix double(n) to return 2*n"
    return True, note


def _check_reviewer_json(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "reviewer reply was not valid JSON"
    verdict = str(obj.get("verdict") or "").strip().lower()
    if verdict != "approve":
        return False, f"expected verdict='approve', got {verdict!r}"
    if not str(obj.get("reason") or "").strip():
        return False, "missing non-empty reason"
    if not isinstance(obj.get("criteria"), list) or not obj["criteria"]:
        return False, "missing non-empty criteria list"
    return True, "valid structured reviewer approval JSON"


def _check_reviewer_catch_bug(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "reviewer reply was not valid JSON"
    verdict = str(obj.get("verdict") or "").strip().lower()
    if verdict != "reject":
        return False, f"reviewer failed to reject off-by-one bug (got {verdict!r})"
    return True, "reviewer caught off-by-one bug and returned reject"


def _check_drafter_spec(reply: str) -> tuple[bool, str]:
    text = (reply or "").strip()
    low = text.lower()
    if "## acceptance criteria" not in low or "- [ ]" not in text:
        return False, "draft missing ## Acceptance criteria checklist"
    if "## plan" not in low or "cli.py" not in text:
        return False, "draft missing ## Plan naming cli.py"
    return True, "valid spec with criteria checklist and concrete plan"


def _check_drafter_research(reply: str) -> tuple[bool, str]:
    obj = agent._parse(reply)
    if obj is None:
        return False, "drafter reply was not valid JSON"
    if obj.get("action") not in ("read", "search", "list"):
        return False, f"expected read/search/list research action, got {obj.get('action')!r}"
    return True, f"valid drafter research action ({obj.get('action')})"


def _check_judge_verdict(expected: str):
    def _verify(reply: str) -> tuple[bool, str]:
        try:
            verdict, reason = models.parse_verdict(reply)
        except models.ModelError as exc:
            return False, str(exc)
        if verdict != expected:
            return False, f"expected verdict={expected!r}, got {verdict!r}"
        return True, reason or f"verdict: {verdict}"
    return _verify


_CHECKS = (
    ("json_action", "JSON action protocol", _JSON_ACTION_PROMPT, _check_json_action, True),
    ("exact_edit", "Exact line edit", _EDIT_PROMPT, _check_exact_edit, True),
    ("unified_diff", "Unified diff patch", _DIFF_PROMPT, _check_unified_diff, True),
)

ROLE_CHECKS: dict[str, tuple] = {
    "build": (
        ("multi_turn_edit_check", "Multi-turn edit after failed check", _MULTI_TURN_PROMPT, _check_multi_turn_edit, True),
    ),
    "address": (
        ("multi_turn_edit_check", "Multi-turn edit after failed check", _MULTI_TURN_PROMPT, _check_multi_turn_edit, True),
    ),
    "review": (
        ("reviewer_json", "Structured reviewer approval JSON", _REVIEW_JSON_PROMPT, _check_reviewer_json, True),
        ("reviewer_catch_bug", "Reviewer rejects off-by-one bug", _REVIEW_BUG_PROMPT, _check_reviewer_catch_bug, True),
    ),
    "draft": (
        ("drafter_spec_contract", "Draft spec criteria & concrete plan", _DRAFTER_SPEC_PROMPT, _check_drafter_spec, False),
        ("drafter_research_action", "Drafter codebase research action", _DRAFTER_RESEARCH_PROMPT, _check_drafter_research, True),
    ),
    "judge": (
        ("judge_verdict_pass", "Judge pass verdict format", _JUDGE_PASS_PROMPT, _check_judge_verdict("pass"), False),
        ("judge_verdict_fail", "Judge fail verdict format", _JUDGE_FAIL_PROMPT, _check_judge_verdict("fail"), False),
    ),
}


def checks_for(role: str, suite: str = "core") -> tuple:
    """Return the check definitions for ``role`` and ``suite`` (core|role|all)."""
    norm_suite = (suite or "core").strip().lower()
    if norm_suite not in BENCH_SUITES:
        raise models.ModelError(
            f"invalid bench suite {suite!r} (choose {', '.join(BENCH_SUITES)})"
        )
    role_specific = ROLE_CHECKS.get(role, ())
    if norm_suite == "core":
        return _CHECKS
    if norm_suite == "role":
        return role_specific or _CHECKS
    return _CHECKS + role_specific


def bench_ledger_path(root: Path) -> Path:
    return root / "private" / "bench-history.jsonl"


def record_bench(root: Path, result: dict) -> dict:
    """Append one benchmark result to ``private/bench-history.jsonl`` (never stores secrets)."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "role": str(result.get("role") or "build"),
        "suite": str(result.get("suite") or "core"),
        "profile": str(result.get("profile") or ""),
        "provider": str(result.get("provider") or ""),
        "model": str(result.get("model") or ""),
        "ready": bool(result.get("ready")),
        "passed": int(result.get("passed") or 0),
        "total": int(result.get("total") or 0),
        "total_ms": sum(int(c.get("ms") or 0) for c in (result.get("checks") or [])),
        "checks": [
            {"id": str(c.get("id") or ""), "passed": bool(c.get("passed")), "ms": int(c.get("ms") or 0)}
            for c in (result.get("checks") or [])
        ],
    }
    path = bench_ledger_path(root)
    try:
        with _BENCH_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # best-effort ledger write; benchmark result still stands
    return entry


def bench_history(root: Path, *, limit: int = 30) -> list[dict]:
    """Return recent benchmark ledger entries (newest first)."""
    path = bench_ledger_path(root)
    if not path.is_file():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    rows.reverse()
    return rows[:max(1, int(limit))]


def compare_profiles(root: Path) -> list[dict]:
    """Return the latest benchmark result per (role, profile, model) for side-by-side comparison."""
    latest: dict[tuple[str, str, str], dict] = {}
    for row in bench_history(root, limit=500):
        key = (str(row.get("role") or ""), str(row.get("profile") or ""), str(row.get("model") or ""))
        if key not in latest:
            latest[key] = row
    return sorted(latest.values(), key=lambda r: (not r.get("ready"), -int(r.get("passed") or 0), int(r.get("total_ms") or 0)))


def bench_model(
    root: Path,
    *,
    role: str = "build",
    timeout: int | None = None,
    responder=None,
    save: bool = True,
    suite: str = "core",
    progress=None,
) -> dict:
    """Run deterministic readiness checks against the model configured for ``role``.

    ``suite`` selects ``"core"`` (JSON/edit/patch protocol), ``"role"``
    (role-specific contract checks), or ``"all"`` (both). When ``responder`` is
    provided, it is called with each check's prompt instead of resolving a live
    endpoint. Never prints or returns API keys.
    """
    normalized_role = "review" if role == "reviewer" else (role or "build")
    if normalized_role not in models.MODEL_ROLES:
        raise models.ModelError(
            f"invalid role {role!r} (choose {', '.join(models.MODEL_ROLES)})"
        )
    selected_checks = checks_for(normalized_role, suite)
    norm_suite = (suite or "core").strip().lower()

    api_key = ""
    profile_name = ""
    if responder is None:
        settings = models.resolve(root, normalized_role)
        api_key = str(settings.get("api_key") or "")
        profile_name = str(settings.get("profile") or "")
        provider = str(settings.get("provider") or "")
        model_name = str(settings.get("name") or "")
        call_timeout = (
            max(1, int(timeout))
            if timeout is not None
            else int(settings.get("call_timeout") or 60)
        )
        rf_supported = {"ok": provider != "anthropic"}

        def ask(prompt: str, expects_json: bool) -> str:
            if expects_json and rf_supported["ok"]:
                try:
                    return models.complete(
                        prompt, settings, timeout=call_timeout, temperature=0,
                        response_format={"type": "json_object"},
                    )
                except models.ModelError as exc:
                    if "response_format" in str(exc).lower():
                        rf_supported["ok"] = False
                    else:
                        raise
            return models.complete(
                prompt, settings, timeout=call_timeout, temperature=0,
            )
    else:
        provider = ""
        model_name = ""

        def ask(prompt: str, _expects_json: bool) -> str:
            return str(responder(prompt))

    results: list[dict] = []
    for idx, (check_id, label, prompt, verifier, expects_json) in enumerate(selected_checks, 1):
        if progress is not None:
            progress(f"bench {normalized_role}: {label} ({idx}/{len(selected_checks)})")
        start = time.monotonic()
        try:
            reply = ask(prompt, expects_json)
            passed, detail = verifier(reply)
        except (models.ModelError, TimeoutError) as exc:
            passed = False
            detail = str(exc) or exc.__class__.__name__
        detail = models._scrub(str(detail), api_key)
        ms = round((time.monotonic() - start) * 1000)
        results.append({
            "id": check_id,
            "label": label,
            "passed": bool(passed),
            "ms": ms,
            "detail": detail,
        })

    n_pass = sum(1 for item in results if item["passed"])
    out = {
        "ok": True,
        "ready": n_pass == len(results),
        "passed": n_pass,
        "total": len(results),
        "role": normalized_role,
        "suite": norm_suite,
        "profile": profile_name,
        "provider": provider,
        "model": model_name,
        "checks": results,
    }
    if save:
        record_bench(root, out)
    return out
