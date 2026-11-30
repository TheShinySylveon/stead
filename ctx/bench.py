"""Model readiness self-test (`stead model bench`). Stdlib only.

Runs three fast, deterministic checks against the configured model to verify
it can follow Stead's JSON action protocol, exact line edits, and unified diff
patching before spending a full build run. Never prints or returns API keys.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ctx import agent, models, patch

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


_CHECKS = (
    ("json_action", "JSON action protocol", _JSON_ACTION_PROMPT, _check_json_action),
    ("exact_edit", "Exact line edit", _EDIT_PROMPT, _check_exact_edit),
    ("unified_diff", "Unified diff patch", _DIFF_PROMPT, _check_unified_diff),
)


def bench_ledger_path(root: Path) -> Path:
    return root / "private" / "bench-history.jsonl"


def record_bench(root: Path, result: dict) -> dict:
    """Append one benchmark result to ``private/bench-history.jsonl`` (never stores secrets)."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "role": str(result.get("role") or "build"),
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
) -> dict:
    """Run deterministic readiness checks against the model configured for ``role``.

    When ``responder`` is provided (for deterministic unit testing), it is
    called with each check's prompt instead of resolving and calling a live
    model endpoint. Never prints or returns API keys.
    """
    normalized_role = "review" if role == "reviewer" else (role or "build")
    if normalized_role not in models.MODEL_ROLES:
        raise models.ModelError(
            f"invalid role {role!r} (choose {', '.join(models.MODEL_ROLES)})"
        )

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

        def ask(prompt: str) -> str:
            return models.complete(
                prompt, settings, timeout=call_timeout, temperature=0
            )
    else:
        provider = ""
        model_name = ""

        def ask(prompt: str) -> str:
            return str(responder(prompt))

    results: list[dict] = []
    for check_id, label, prompt, verifier in _CHECKS:
        start = time.monotonic()
        try:
            reply = ask(prompt)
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
        "profile": profile_name,
        "provider": provider,
        "model": model_name,
        "checks": results,
    }
    if save:
        record_bench(root, out)
    return out
