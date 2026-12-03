"""Vertical spec decomposition (`stead spec split`) into dependency-linked slices."""

from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path

from ctx import db, events, factory, frontmatter, objects, plan_paths, safety
from ctx.actors import stamp

_MIN_SLICES = 2
_MAX_SLICES = 6
_FOUNDATION_EXTS = frozenset({".sql", ".proto", ".graphql", ".prisma", ".avsc"})
_FOUNDATION_NAMES = frozenset({
    "schema", "schemas", "migration", "migrations", "db", "database",
    "model", "models", "entity", "entities", "types", "storage", "store",
    "foundation",
})
_INTEGRATION_MARKERS = (
    "integration", "end-to-end", "end to end", "e2e", "smoke test",
)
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


def _parse_depends_on_indices(raw: object, current_idx: int) -> list[int] | None:
    """Validate optional 0-based ``depends_on_indices`` strictly referencing earlier slices."""
    if not isinstance(raw, list):
        return None
    out: list[int] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            return None
        if item < 0 or item >= current_idx:
            return None
        if item not in seen:
            seen.add(item)
            out.append(item)
    return sorted(out)


def _is_foundation_path(rel_path: str) -> bool:
    p = Path(rel_path)
    if p.suffix.lower() in _FOUNDATION_EXTS:
        return True
    parts = [seg.lower() for seg in p.parts]
    if any(seg in _FOUNDATION_NAMES for seg in parts[:-1]):
        return True
    stem_tokens = [tok for tok in re.split(r"[_\-.]+", p.stem.lower()) if tok]
    return any(tok in _FOUNDATION_NAMES for tok in stem_tokens)


def _slice_layer(sl: dict, paths: set[str]) -> int:
    """Classify a slice into an architectural layer: 0=foundation, 1=feature/surface, 2=integration."""
    non_test = {p for p in paths if not safety.is_test_path(p)}
    if paths and not non_test:
        return 2
    if non_test and any(_is_foundation_path(p) for p in non_test):
        return 0
    if not paths:
        title_low = str(sl.get("title") or "").lower()
        text_low = " ".join([
            title_low,
            str(sl.get("description") or "").lower(),
            " ".join(str(c).lower() for c in (sl.get("criteria") or [])),
        ])
        if any(marker in text_low for marker in _INTEGRATION_MARKERS):
            return 2
        if any(tok in _FOUNDATION_NAMES for tok in re.findall(r"[a-z0-9]+", title_low)):
            return 0
    return 1


def infer_slice_dag(slices: list[dict]) -> list[list[int]]:
    """Infer a cycle-free fan-out/fan-in dependency DAG across ordered slices.

    Returns ``deps`` of length ``len(slices)`` where ``deps[i]`` is a sorted
    list of earlier slice indices (``< i``) that slice ``i`` depends on:
    - Slices touching overlapping planned files depend on the most recent prior
      slice touching each shared file.
    - Feature/surface slices (API, CLI, UI) depend on earlier foundation slices
      (schema/db/model) while sibling slices with disjoint files run in parallel.
    - Integration/test-only slices fan in from earlier lower-layer slices.
    - Transitive reduction prunes redundant ancestor edges.
    """
    n = len(slices)
    if n == 0:
        return []

    slice_paths: list[set[str]] = []
    layers: list[int] = []
    for sl in slices:
        plan_text = str(sl.get("plan") or "")
        paths = plan_paths.extract_planned_paths(plan_text)
        if not paths:
            fallback_text = "\n".join([
                str(sl.get("title") or ""),
                str(sl.get("description") or ""),
                " ".join(str(c) for c in (sl.get("criteria") or [])),
            ])
            paths = plan_paths.extract_planned_paths(fallback_text)
        slice_paths.append(paths)
        layers.append(_slice_layer(sl, paths))

    last_touch: dict[str, int] = {}
    ancestors: list[set[int]] = []
    dag: list[list[int]] = []

    for i, sl in enumerate(slices):
        explicit_raw = sl.get("depends_on_indices")
        if explicit_raw is not None:
            parsed = _parse_depends_on_indices(explicit_raw, i)
            if parsed is not None:
                anc_i = set(parsed)
                for dep in parsed:
                    anc_i |= ancestors[dep]
                ancestors.append(anc_i)
                for fp in slice_paths[i]:
                    last_touch[fp] = i
                dag.append(parsed)
                continue

        raw_deps: set[int] = set()
        paths_i = slice_paths[i]
        for fp in paths_i:
            if fp in last_touch:
                raw_deps.add(last_touch[fp])
        if not paths_i and i > 0:
            raw_deps.add(i - 1)

        layer_i = layers[i]
        if layer_i == 1:
            for j in range(i):
                if layers[j] == 0:
                    raw_deps.add(j)
        elif layer_i == 2:
            for j in range(i):
                if layers[j] < 2:
                    raw_deps.add(j)

        direct = sorted(
            u for u in raw_deps
            if not any(u in ancestors[v] for v in raw_deps if v != u)
        )
        anc_i = set(direct)
        for dep in direct:
            anc_i |= ancestors[dep]
        ancestors.append(anc_i)
        for fp in paths_i:
            last_touch[fp] = i
        dag.append(direct)

    return dag


def _validate_model_slices(raw_slices: object, max_slices: int) -> list[dict] | None:
    if not isinstance(raw_slices, list):
        return None
    if not (_MIN_SLICES <= len(raw_slices) <= max_slices):
        return None
    validated: list[dict] = []
    for idx, item in enumerate(raw_slices):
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
        entry: dict = {
            "title": title,
            "description": desc,
            "criteria": crit,
            "plan": plan,
        }
        if "depends_on_indices" in item and item.get("depends_on_indices") is not None:
            parsed_deps = _parse_depends_on_indices(item.get("depends_on_indices"), idx)
            if parsed_deps is None:
                return None
            entry["depends_on_indices"] = parsed_deps
        validated.append(entry)
    return validated


def _model_slices(
    root: Path,
    parent_id: str,
    parent_title: str,
    body: str,
    max_slices: int,
    responder=None,
    *,
    dag: bool = False,
) -> list[dict] | None:
    from ctx import models

    if responder is None:
        try:
            models.resolve(root, "draft")
        except models.ModelError:
            return None
        responder = lambda prompt_text: models.draft(root, prompt_text)

    dag_hint = (
        ' Optionally include "depends_on_indices": [0] (0-based earlier slice indices) '
        "so disjoint sibling slices can run in parallel."
        if dag
        else ""
    )
    prompt = (
        f"Decompose feature spec `{parent_id}` ({parent_title}) into 2 to {max_slices} "
        "vertical, independently testable slices ordered topologically.\n"
        "Return ONLY a JSON object matching:\n"
        '{"slices": [{"title": "...", "description": ">=25 words", '
        '"criteria": ["testable criterion"], "plan": "concrete steps citing file paths"'
        + (', "depends_on_indices": [0]' if dag else "")
        + "}]}\n\n"
        "Rules:\n"
        f"- Between 2 and {max_slices} slices, each with 1 to 8 criteria.\n"
        "- Each description must be at least 25 words and at most 350 words.\n"
        "- Each plan MUST name concrete file paths (e.g. `ctx/foo.py`, `tests/test_foo.py`)."
        f"{dag_hint}\n\n"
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
    dag: bool = False,
    stack: bool = False,
) -> dict:
    """Split a contribution issue spec into 2..6 ``depends_on``-linked slices.

    Defaults to sequential linking for backward compatibility. Pass ``dag=True``
    (or return ``depends_on_indices`` from the model) to wire a fan-out/fan-in
    dependency DAG, and ``stack=True`` to record ``base_slice`` on single-parent
    dependencies so child slices can branch and open stacked PRs immediately.
    """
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
            root, parent_id, parent_title, body, limit, responder=responder, dag=dag,
        )
        if slices is not None:
            mode = "model"
    if slices is None:
        slices = _deterministic_slices(
            root, parent_id, parent_title, repo_id,
            description, criteria, plan, body, limit,
        )

    has_explicit_dag = any("depends_on_indices" in sl for sl in slices)
    use_dag = bool(dag or has_explicit_dag)
    if has_explicit_dag:
        dep_indices = [list(sl.get("depends_on_indices") or []) for sl in slices]
    elif dag:
        dep_indices = infer_slice_dag(slices)
    else:
        dep_indices = [[] if i == 0 else [i - 1] for i in range(len(slices))]

    today = date.today().isoformat()
    parent_stem = parent_id.removeprefix("contribution-")
    method = str(meta.get("method") or factory.DEFAULT_METHOD)

    written: list[dict] = []
    slice_ids: list[str] = []
    conn = db.connect(root) if db.db_path(root).exists() else None
    try:
        for i, sl in enumerate(slices):
            idx = i + 1
            slice_path = _allocate_slice_path(root, parent_stem, idx)
            slice_id = f"contribution-{slice_path.stem}"
            depends = [slice_ids[dep_idx] for dep_idx in dep_indices[i]]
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
            base_slice = depends[0] if (stack and len(depends) == 1) else ""
            if base_slice:
                slice_meta["base_slice"] = base_slice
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
            entry: dict = {
                "id": slice_id,
                "title": sl["title"],
                "path": slice_path.relative_to(root).as_posix(),
                "depends_on": depends,
            }
            if base_slice:
                entry["base_slice"] = base_slice
            written.append(entry)
            slice_ids.append(slice_id)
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
        "dag": use_dag,
        "stack": bool(stack),
        "slices": written,
    }
