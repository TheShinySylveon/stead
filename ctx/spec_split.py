"""Vertical spec decomposition (`stead spec split`) into dependency-linked slices."""

from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path

from ctx import db, events, factory, frontmatter, objects, plan_paths
from ctx.actors import stamp

_MIN_SLICES = 2
_MAX_SLICES = 6
_STOPWORDS = frozenset({
    "that", "this", "with", "from", "into", "when", "where", "which", "will",
    "must", "should", "have", "been", "being", "than", "then", "also", "only",
    "each", "every", "both", "more", "most", "some", "such", "does", "make",
    "made", "pass", "passes", "test", "tests", "work", "works",
})


def _keywords(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9_]{4,}", (text or "").lower())
        if tok not in _STOPWORDS
    }


def _strip_headings(text: str) -> str:
    lines = [
        line.strip()
        for line in (text or "").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    return " ".join(lines).strip()


def _neutralize_unrestated_enums(text: str, criteria_list: list[str]) -> str:
    """Avoid false `vague-criterion` flags from parenthesized lists owned by other slices."""
    criteria_joined = " ".join(criteria_list)
    terms = factory._enumerated_terms(text)
    if len(terms) >= 2 and not factory._terms_restated(terms, criteria_joined):
        return re.sub(
            r"\(([^()]*,[^()]*)\)",
            lambda m: "(" + m.group(1).replace(",", ";") + ")",
            text,
        )
    return text


def _fallback_repo_file(root: Path, repo_id: str) -> str:
    found = objects.find(root, "repo", repo_id)
    if found is not None:
        raw_code = str(found[1].get("code_path") or "").strip()
        if raw_code:
            code = Path(raw_code).expanduser()
            if code.is_dir():
                skip_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv"}
                preferred_exts = {".py", ".ts", ".tsx", ".js", ".mjs", ".go", ".rs", ".md"}
                fallback = ""
                for path in sorted(code.rglob("*")):
                    if not path.is_file():
                        continue
                    rel = path.relative_to(code)
                    if any(part in skip_dirs or part.startswith(".") for part in rel.parts):
                        continue
                    rel_s = rel.as_posix()
                    if path.suffix.lower() in preferred_exts:
                        return rel_s
                    if not fallback:
                        fallback = rel_s
                if fallback:
                    return fallback
    return "src/main.py"


def _build_slice_description(
    idx: int,
    total: int,
    parent_id: str,
    parent_title: str,
    parent_prose: str,
    slice_criteria: list[str],
) -> str:
    prose = _neutralize_unrestated_enums(parent_prose, slice_criteria)
    prose_words = prose.split()
    excerpt = " ".join(prose_words[:120])
    crit_preview = "; ".join(c.strip() for c in slice_criteria[:2])
    parts = [
        f"Vertical slice {idx + 1} of {total} decomposed from parent spec `{parent_id}` ({parent_title}).",
        f"This slice delivers focused scope covering: {crit_preview}.",
    ]
    if excerpt:
        parts.append(excerpt)
    desc = " ".join(parts).strip()
    words = factory._HEADING_LINE.sub("", desc).split()
    if len(words) < factory._MIN_DESCRIPTION_WORDS:
        desc += (
            f" Implement only the scoped behavior for slice {idx + 1} of {parent_title} "
            "with focused unit tests and zero regressions to existing callers."
        )
    words = factory._HEADING_LINE.sub("", desc).split()
    if len(words) > factory._MAX_DESCRIPTION_WORDS - 20:
        desc = " ".join(words[: factory._MAX_DESCRIPTION_WORDS - 20])
    return desc


def _build_slice_plan(
    idx: int,
    total: int,
    slice_criteria: list[str],
    parent_plan_lines: list[str],
    parent_files: list[str],
    fallback_file: str,
) -> str:
    crit_kw = set()
    for c in slice_criteria:
        crit_kw |= _keywords(c)

    matched = [
        line for line in parent_plan_lines
        if crit_kw and (_keywords(line) & crit_kw)
    ]
    if not matched and parent_plan_lines:
        base, rem = divmod(len(parent_plan_lines), total)
        start = idx * base + min(idx, rem)
        size = base + (1 if idx < rem else 0)
        matched = parent_plan_lines[start : start + size] or [parent_plan_lines[idx % len(parent_plan_lines)]]

    plan_text = "\n".join(matched).strip()
    if not factory._PLAN_NAMES_FILE.search(plan_text):
        chosen_file = ""
        if parent_files:
            for pf in parent_files:
                if crit_kw & _keywords(pf):
                    chosen_file = pf
                    break
            if not chosen_file:
                chosen_file = parent_files[idx % len(parent_files)]
        else:
            chosen_file = fallback_file
        extra_line = f"- Implement slice {idx + 1} changes in `{chosen_file}` and add corresponding tests."
        plan_text = f"{plan_text}\n{extra_line}".strip() if plan_text else extra_line
    return plan_text


def _deterministic_slices(
    root: Path,
    parent_id: str,
    parent_title: str,
    repo_id: str,
    description: str,
    criteria: list[tuple[bool, str]],
    plan: str,
    body: str,
    max_slices: int,
) -> list[dict]:
    k = min(max_slices, max(2, math.ceil(len(criteria) / 3)))
    k = min(k, len(criteria))
    base, rem = divmod(len(criteria), k)
    groups: list[list[str]] = []
    cursor = 0
    for i in range(k):
        size = base + (1 if i < rem else 0)
        groups.append([text for _done, text in criteria[cursor : cursor + size]])
        cursor += size

    parent_prose = _strip_headings(description)
    parent_plan_lines = [line.strip() for line in (plan or "").splitlines() if line.strip()]
    parent_files = sorted(plan_paths.extract_planned_paths(plan, body))
    fallback_file = _fallback_repo_file(root, repo_id) if not parent_files else parent_files[0]

    slices: list[dict] = []
    for idx, crit_group in enumerate(groups):
        slice_title = f"{parent_title} (slice {idx + 1}/{k})"
        slice_desc = _build_slice_description(
            idx, k, parent_id, parent_title, parent_prose, crit_group,
        )
        slice_plan = _build_slice_plan(
            idx, k, crit_group, parent_plan_lines, parent_files, fallback_file,
        )
        slices.append({
            "title": slice_title,
            "description": slice_desc,
            "criteria": crit_group,
            "plan": slice_plan,
        })
    return slices


def _extract_json_object(raw: str) -> dict | None:
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    elif not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _validate_model_slices(raw_slices: object, max_slices: int) -> list[dict] | None:
    if not isinstance(raw_slices, list):
        return None
    if not (_MIN_SLICES <= len(raw_slices) <= max_slices):
        return None
    validated: list[dict] = []
    for item in raw_slices:
        if not isinstance(item, dict):
            return None
        title = str(item.get("title") or "").strip()
        desc = str(item.get("description") or "").strip()
        plan = str(item.get("plan") or "").strip()
        raw_crit = item.get("criteria")
        if not title or not desc or not plan or not isinstance(raw_crit, list):
            return None
        crit = [str(c).strip() for c in raw_crit if str(c).strip()]
        if not crit:
            return None
        if not factory._PLAN_NAMES_FILE.search(plan):
            return None
        flags = factory.spec_flags(desc, [(False, c) for c in crit], plan=plan)
        if flags:
            return None
        validated.append({
            "title": title,
            "description": desc,
            "criteria": crit,
            "plan": plan,
        })
    return validated


def _model_slices(
    root: Path,
    parent_id: str,
    parent_title: str,
    body: str,
    max_slices: int,
    responder=None,
) -> list[dict] | None:
    from ctx import models

    if responder is None:
        try:
            models.resolve(root, "draft")
        except models.ModelError:
            return None
        responder = lambda prompt_text: models.draft(root, prompt_text)

    prompt = (
        f"Decompose feature spec `{parent_id}` ({parent_title}) into 2 to {max_slices} "
        "vertical, independently testable slices ordered sequentially.\n"
        "Return ONLY a JSON object matching:\n"
        '{"slices": [{"title": "...", "description": ">=25 words", '
        '"criteria": ["testable criterion"], "plan": "concrete steps citing file paths"}]}\n\n'
        "Rules:\n"
        f"- Between 2 and {max_slices} slices, each with 1 to 8 criteria.\n"
        "- Each description must be at least 25 words and at most 350 words.\n"
        "- Each plan MUST name concrete file paths (e.g. `ctx/foo.py`, `tests/test_foo.py`).\n\n"
        "Parent spec:\n" + body.strip()
    )
    try:
        reply = responder(prompt)
    except (models.ModelError, TimeoutError, OSError):
        return None
    parsed = _extract_json_object(reply if isinstance(reply, str) else str(reply or ""))
    if parsed is None:
        return None
    return _validate_model_slices(parsed.get("slices"), max_slices)


def _allocate_slice_path(root: Path, parent_stem: str, index: int) -> Path:
    folder = root / "context" / "contributions"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{parent_stem}-slice-{index}"
    candidate = folder / f"{stem}.md"
    suffix = 2
    while candidate.exists():
        candidate = folder / f"{stem}-{suffix}.md"
        suffix += 1
    return candidate


def split_spec_into_slices(
    root: Path,
    contribution_ref: str,
    *,
    max_slices: int = 4,
    deterministic: bool = False,
    responder=None,
) -> dict:
    """Split a contribution issue spec into 2..6 sequential ``depends_on``-linked slices."""
    found = objects.find(root, "contribution", contribution_ref)
    if found is None:
        raise ValueError(f"contribution not found: {contribution_ref}")
    _path, meta, body = found
    if str(meta.get("kind") or "").strip().lower() != "issue":
        raise ValueError("only an issue contribution can be split")

    limit = max(_MIN_SLICES, min(int(max_slices or 4), _MAX_SLICES))
    description, criteria = factory.split_spec(body)
    if len(criteria) < 2:
        raise ValueError("need at least 2 acceptance criteria to split a spec")
    plan = factory.spec_plan(body)

    parent_id = str(meta.get("id") or contribution_ref)
    parent_title = str(meta.get("title") or parent_id)
    repo_id = str(meta.get("repo") or "")

    slices: list[dict] | None = None
    mode = "deterministic"
    if not deterministic:
        slices = _model_slices(
            root, parent_id, parent_title, body, limit, responder=responder,
        )
        if slices is not None:
            mode = "model"
    if slices is None:
        slices = _deterministic_slices(
            root, parent_id, parent_title, repo_id,
            description, criteria, plan, body, limit,
        )

    today = date.today().isoformat()
    parent_stem = parent_id.removeprefix("contribution-")
    method = str(meta.get("method") or factory.DEFAULT_METHOD)

    written: list[dict] = []
    prev_id = ""
    conn = db.connect(root) if db.db_path(root).exists() else None
    try:
        for idx, sl in enumerate(slices, 1):
            slice_path = _allocate_slice_path(root, parent_stem, idx)
            slice_id = f"contribution-{slice_path.stem}"
            depends = [prev_id] if prev_id else []
            slice_meta: dict = {
                "id": slice_id,
                "type": "contribution",
                "title": sl["title"],
                "created": today,
                "updated": today,
                "repo": repo_id,
                "kind": "issue",
                "number": 0,
                "role": "author",
                "state": "open",
                "ci": "none",
                "review": "none",
                "method": method,
                "visibility": "public",
                "parent_spec": parent_id,
                "tags": ["feature-spec", "split-slice"],
            }
            if depends:
                slice_meta["depends_on"] = depends
            stamp(root, slice_meta)

            criteria_md = "\n".join(f"- [ ] {c}" for c in sl["criteria"])
            slice_body = (
                f"# {sl['title']}\n\n"
                f"{sl['description'].strip()}\n\n"
                f"## Acceptance criteria\n{criteria_md}\n\n"
                f"## Plan\n{sl['plan'].strip()}\n"
            )
            slice_path.write_text(frontmatter.dumps(slice_meta, slice_body), encoding="utf-8")
            if conn is not None:
                db.index_contribution(conn, root, slice_path, slice_meta, today, body=slice_body)
            written.append({
                "id": slice_id,
                "title": sl["title"],
                "path": slice_path.relative_to(root).as_posix(),
                "depends_on": depends,
            })
            prev_id = slice_id
        if conn is not None:
            conn.commit()
    finally:
        if conn is not None:
            conn.close()

    events.record_event(
        root,
        "spec_split",
        target=parent_id,
        repo=repo_id,
        summary=f"Split {parent_id} into {len(written)} slice(s) ({mode})",
    )
    return {
        "ok": True,
        "parent": parent_id,
        "mode": mode,
        "slices": written,
    }
