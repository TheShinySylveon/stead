"""Prompt templates, action schemas, read formatting, and check summaries for builds.

Separated from ``ctx/agent.py`` to keep prompt contracts and output formatting
isolated from the main build execution loop.
"""

from __future__ import annotations

import re

__all__ = [
    "_ACTION_FIELDS",
    "_ACTION_RESPONSE_FORMAT",
    "_FAIL_HEAD",
    "_FAIL_TAIL",
    "_NO_EDIT_NUDGES",
    "_check_summary",
    "_line_number",
    "_read_view",
    "_system_prompt",
    "load_production_prompt",
]

# Escalating reminders for a model that has a plan but never edits a file. Each
# fires once at its step threshold — only while no file has changed — with
# growing force, to break read/search/list loops instead of just the one nudge.
_NO_EDIT_NUDGES = (
    (5, "You have a plan but have not changed any file yet. Stop reading and "
        "planning. Edit the file you are changing now (or write a new file), "
        "then run check, then finish."),
    (15, "You still have not changed any file. Stop exploring. Pick ONE file and "
         "edit it on your very next action — do not read, list, or search again "
         "until you have made an edit."),
    (30, "You have made no edits after many steps. Make an edit on your very next "
         "action."),
)

# Structured output for the model call: pin the reply to one action object.
# JSON-schema form (not `json_object`): LM Studio enforces `json_schema`/`text`,
# and json_object only guarantees valid JSON, not one action of the right shape.
# Every field the build loop reads must be declared below — llama.cpp's JSON-schema
# converter defaults `additionalProperties` to false, so an undeclared field is
# silently dropped and the action loses its path/content.
_ACTION_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "build_action",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": [
                    "plan", "list", "read", "search", "context_search", "context_read", "context_timeline",
                    "write", "edit", "patch", "delete", "check", "propose", "finish"]},
                "id": {"type": "string"},
                "path": {"type": "string"},
                "content": {"type": "string"},
                "summary": {"type": "string"},
                "query": {"type": "string"},
                "since": {"type": "string"},
                "kind": {"type": "string"},
                "title": {"type": "string"},
                "text": {"type": "string"},
                "start": {"type": "integer"},
                "end": {"type": "integer"},
                "old": {"type": "string"},
                "new": {"type": "string"},
                "diff": {"type": "string"},
                "improvement_type": {"type": "string"},
                "rationale": {"type": "string"},
                "change": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
}

# The fields the build loop reads from an action object. A test asserts each is
# declared in the schema above, so a strict server never drops one.
_ACTION_FIELDS = {"action", "id", "path", "content", "summary", "query", "since", "kind", "title", "text",
                  "start", "end", "old", "new", "diff", "improvement_type", "rationale", "change"}

_FAIL_HEAD = re.compile(r"^(?:ERROR|FAIL):\s*(\S+)", re.MULTILINE)
_FAIL_TAIL = re.compile(r"^(\w+(?:Error|Exception|Interrupt|Exit|Failure)):\s*(.+)$",
                        re.MULTILINE)


def _agent():
    from ctx import agent
    return agent


def _line_number(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _read_view(rel: str, text: str, start=None, end=None) -> str:
    """One read result. A whole small file reads as before. A line range, or a
    file too long for one read, comes back with a header naming the lines shown
    and how to read the rest, so the model never mistakes a part for the whole."""
    max_read = _agent().MAX_READ_CHARS
    first = _line_number(start)
    last = _line_number(end)
    ranged = first is not None or last is not None
    if not ranged and len(text) <= max_read:
        return f"read {rel}:\n{text}"
    lines = text.splitlines(keepends=True)
    total = len(lines)
    if total == 0:
        return f"read {rel}: the file is empty"
    first = first or 1
    last = last or total
    if first > total:
        return f"read {rel}: line {first} is past the end; the file has {total} lines"
    last = max(first, min(last, total))
    shown, size, stop = [], 0, first - 1
    for index in range(first - 1, last):
        line = lines[index]
        if shown and size + len(line) > max_read:
            break
        shown.append(line[:max_read])
        size += len(line)
        stop = index + 1
    body = "".join(shown)
    if not body.endswith("\n"):
        body += "\n"
    footer = ""
    if stop < last:
        footer = (f"[cut off at line {stop} of {total} by the read limit. "
                  f'Read on with {{"action":"read","path":"{rel}","start":{stop + 1}}}, '
                  "or search for a name to find its line.]")
    elif stop < total:
        footer = f"[the file continues to line {total}.]"
    return f"read {rel} lines {first}-{stop} of {total}:\n{body}{footer}".rstrip("\n")


def _check_summary(output: str) -> str:
    """The signal from a failed check run, in a form the model can act on.

    A full `unittest` run is mostly `.` characters with the real failure buried
    at the end. Extract the failing test names and the last exception line, so
    the model fixes the right thing instead of re-reading the dot-wall.
    """
    names = sorted({m.group(1).split("(")[0] for m in _FAIL_HEAD.finditer(output)})
    tails = [f"{m.group(1)}: {m.group(2)}" for m in _FAIL_TAIL.finditer(output)]
    lines: list[str] = []
    if names:
        lines.append("failing: " + ", ".join(names[:8]))
    if tails:
        lines.append("error: " + tails[-1][:500])
    if not lines:
        return "(no traceback; see the raw output below)"
    return "\n".join(lines)


_MAX_FACTORY_PROMPT_CHARS = 4000


def load_production_prompt(root, factory_name: str = "feature-builder") -> tuple[str, str]:
    """Load the active production prompt version and bounded guidance text for ``factory_name``.

    Reads ``prompt_versions`` from ``state.db`` when available, falling back to the
    highest ``vN.md`` under ``factories/<factory_name>/prompts/``. Returns ``("", "")``
    when the store has no prompts directory (e.g. minimal unit-test workspaces).
    """
    from pathlib import Path
    r = Path(root)
    fdir = r / "factories" / factory_name
    pdir = fdir / "prompts"
    if not pdir.is_dir():
        return "", ""
    version = ""
    prompt_path: Path | None = None
    try:
        from ctx import db
        if db.db_path(r).is_file():
            conn = db.connect(r)
            try:
                row = conn.execute(
                    "SELECT version, path FROM prompt_versions "
                    "WHERE factory = ? AND status = 'production' LIMIT 1",
                    (factory_name,),
                ).fetchone()
                if row:
                    version = str(row["version"] or "").strip()
                    rel = str(row["path"] or "").strip()
                    if rel:
                        cand = r / rel
                        if cand.is_file():
                            prompt_path = cand
            finally:
                conn.close()
    except Exception:
        prompt_path = None  # fall back to filesystem lookup when state.db is absent/locked
    if prompt_path is None:
        versions = [p for p in pdir.glob("v*.md") if p.stem[1:].isdigit()]
        if not versions:
            return "", ""
        versions.sort(key=lambda p: int(p.stem[1:]))
        prompt_path = versions[-1]
        version = prompt_path.stem
    try:
        text = prompt_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return version, ""
    if len(text) > _MAX_FACTORY_PROMPT_CHARS:
        text = text[:_MAX_FACTORY_PROMPT_CHARS].rstrip() + "\n[...]"
    return version, text


def _system_prompt(spec: dict, criteria: list[str], tree: str, has_checks: bool,
                   repo_meta: dict, *, ghost: bool = False, context: str = "",
                   factory_prompt: str = "", prompt_version: str = "") -> str:
    if ghost:
        check_line = "No checks run in ghost mode. "
    else:
        check_line = ("You may call check at any time to run the repo checks. "
                      if has_checks else "This repo has no checks command. ")
        if str(repo_meta.get("checks_isolation") or "").strip().lower() in {"docker", "vm", "podman", "devcontainer"}:
            check_line += "Checks run in a container with no network. "
        else:
            check_line += "Checks run on the host with a scrubbed environment. "
    intro = (
        "You are planning one feature spec in a local git checkout.\n"
        "Mode GHOST (binding): purely spec, docs, and a code plan, for human\n"
        "approval. ZERO code is applied: you may write or delete markdown\n"
        "files (.md, .markdown, .mdx) only — specs, docs, and the plan. Code\n"
        "snippets inside the plan or docs are fine; never edit source, tests,\n"
        "or CI. Nothing is pushed. A human approves before any code is written.\n"
        if ghost else
        "You are implementing one feature spec in a local git checkout.\n"
    )
    return (
        intro +
        "Reply with exactly one JSON object per turn. No prose, no code fences.\n"
        'Actions: {"action":"plan","summary":"..."}, '
        '{"action":"list","path":"."}, {"action":"read","path":"a.py"}, '
        '{"action":"read","path":"a.py","start":120,"end":220}, '
        '{"action":"search","query":"name"}, '
        '{"action":"context_search","query":"topic"}, '
        '{"action":"context_read","id":"doc-id"}, '
        '{"action":"context_timeline","since":"YYYY-MM-DD"}, '
        '{"action":"edit","path":"a.py","old":"exact existing text","new":"replacement"}, '
        '{"action":"patch","path":"a.py","diff":"@@ -10,2 +10,2 @@\\n context\\n-old\\n+new"}, '
        '{"action":"write","path":"new.py","content":"full file text"}, '
        '{"action":"delete","path":"old.py"}, {"action":"check"}, '
        '{"action":"propose","kind":"decision|glossary","title":"...","text":"..."}, '
        '{"action":"propose","kind":"improvement","improvement_type":"eval-case|prompt|code|slop-rule",'
        '"title":"...","rationale":"...","change":"..."}, '
        '{"action":"finish","summary":"..."}.\n'
        'Send exactly ONE action object per reply — never an {"actions":[...]} '
        "array, never prose, never code fences. Your first action must be a single "
        "plan. Plan ONCE; after the plan is recorded, do not send plan again. Then "
        "read the real file, change it, run check, and finish. "
        "Do not write before the plan. "
        + check_line +
        "To change an existing file, use edit (or patch with a unified diff for "
        "multi-hunk changes or large files): for edit, old must be copied exactly from a "
        "read and match exactly one place; include a few surrounding lines to make "
        "it unique. write replaces the whole file, so use it for new files or small "
        "files you have read in full. A long file is shown in parts: search for a "
        "name to get its line number, then read that line range. "
        "Make additive edits: ADD your new code; do not re-indent, re-nest, or "
        "rewrite existing code, and do not fold an existing block into a new one. "
        "Leave every existing line exactly where and how it is, unless the plan "
        "explicitly says to change it. When a check fails, fix the smallest thing "
        "the failure names — do not rewrite a file to make the symptom go away. "
        "Read a file before changing it, and use the "
        "exact paths from the repository tree below — do not invent filenames. "
        "Stay inside the repository. Do not touch .git. "
        "Do not edit or delete existing tests, CI config, or the checks "
        "definition: those paths are protected, and an attempt fails the build. "
        "Adding a brand-new test file is allowed and expected when the spec has "
        "acceptance criteria. "
        "If the work implies a decision or a glossary term, propose it with "
        "propose; it goes to the inbox for a person, never straight into context. "
        "If you notice a durable improvement to the tool itself — a missing eval "
        "case, a sharper prompt, or a code fix — propose it with kind improvement "
        "and a concrete change; a person accepts, rejects, or edits it, so do not "
        "apply it yourself. "
        "Never fabricate a value to satisfy a criterion: no hardcoded scores, "
        "placeholder results, or stubbed logic. If a criterion asks for a "
        "measured value, compute it for real, or return None / \"not measured\" "
        "and say so — a build that prints an invented number fails review. "
        "Match the repo's existing style and tests. Finish when the spec is met.\n\n"
        + (f"Promoted factory prompt ({prompt_version or 'production'}):\n{factory_prompt.strip()}\n\n"
           if (factory_prompt or "").strip() else "")
        + (context + "\n\n" if context else "")
        + f"Feature: {spec.get('title')}\n"
        "Acceptance criteria:\n"
        + "\n".join(f"- {text}" for _done, text in criteria) + "\n\n"
        "Repository tree (depth 2):\n" + tree
    )
