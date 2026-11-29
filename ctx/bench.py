"""Model readiness self-test (`stead model bench`). Stdlib only.

Runs three fast, deterministic checks against the configured model to verify
it can follow Stead's JSON action protocol, exact line edits, and unified diff
patching before spending a full build run. Never prints or returns API keys.
"""

from __future__ import annotations

import time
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


def bench_model(
    root: Path,
    *,
    role: str = "build",
    timeout: int | None = None,
    responder=None,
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
    if responder is None:
        settings = models.resolve(root, normalized_role)
        api_key = str(settings.get("api_key") or "")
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
    return {
        "ok": True,
        "ready": n_pass == len(results),
        "passed": n_pass,
        "total": len(results),
        "role": normalized_role,
        "provider": provider,
        "model": model_name,
        "checks": results,
    }
