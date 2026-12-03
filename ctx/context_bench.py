"""Golden-task context retrieval benchmark (``stead context bench``).

Evaluates ``ctx.bundle.assemble_bundle()`` against deterministic golden cases
describing which context objects must be retrieved, which must never leak
(e.g., private docs into OSS bundles), and the character budget ceiling.
"""

from __future__ import annotations

import json
from pathlib import Path

from ctx import bundle

DEFAULT_EVALS_REL = "context/retrieval-evals.json"


class ContextBenchError(Exception):
    """Raised when retrieval benchmark inputs are malformed."""


def evals_path(root: Path) -> Path:
    """Default location of golden retrieval cases in a workspace."""
    return Path(root) / DEFAULT_EVALS_REL


def _clean_str_list(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _normalize_case(raw: object, idx: int) -> dict:
    if not isinstance(raw, dict):
        raise ContextBenchError(f"retrieval eval case #{idx} must be a JSON object")
    contribution = str(raw.get("contribution") or "").strip()
    if not contribution:
        raise ContextBenchError(f"retrieval eval case #{idx} is missing 'contribution'")
    case_id = str(raw.get("id") or f"case-{idx}").strip() or f"case-{idx}"
    raw_budget = raw.get("budget", bundle.DEFAULT_BUDGET)
    try:
        budget = int(raw_budget)
    except (TypeError, ValueError) as exc:
        raise ContextBenchError(f"case {case_id!r} has invalid budget {raw_budget!r}") from exc
    return {
        "id": case_id,
        "contribution": contribution,
        "budget": budget,
        "must_include": _clean_str_list(raw.get("must_include")),
        "must_exclude": _clean_str_list(raw.get("must_exclude")),
        "include_private": bool(raw.get("include_private", False)),
    }


def load_eval_cases(root: Path, *, path: Path | None = None) -> list[dict]:
    """Load golden retrieval cases from ``context/retrieval-evals.json`` (or ``path``).

    Returns ``[]`` if the file does not exist.
    """
    target = Path(path) if path is not None else evals_path(root)
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContextBenchError(f"could not read retrieval evals from {target}: {exc}") from exc
    if isinstance(data, dict) and isinstance(data.get("cases"), list):
        raw_cases = data["cases"]
    elif isinstance(data, list):
        raw_cases = data
    else:
        raise ContextBenchError(f"{target} must contain a JSON array or {{\"cases\": [...]}}")
    return [_normalize_case(item, idx + 1) for idx, item in enumerate(raw_cases)]


def evaluate_case(root: Path, case: dict) -> dict:
    """Run ``assemble_bundle`` on one golden retrieval case and score it."""
    norm = _normalize_case(case, 1)
    must_include = norm["must_include"]
    must_exclude = norm["must_exclude"]
    budget = norm["budget"]

    try:
        assembled = bundle.assemble_bundle(
            root,
            norm["contribution"],
            budget=budget,
            include_private=norm["include_private"],
        )
    except bundle.BundleError as exc:
        return {
            "id": norm["id"],
            "contribution": norm["contribution"],
            "budget": budget,
            "used_chars": 0,
            "retrieved": [],
            "matched_include": [],
            "missing_include": list(must_include),
            "leaked_exclude": [],
            "recall": 0.0,
            "leak_free": True,
            "budget_ok": False,
            "token_efficiency": 0.0,
            "passed": False,
            "error": str(exc),
        }

    items = assembled.get("items") or []
    retrieved_ids: list[str] = []
    retrieved_lookup: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        iid = str(item.get("id") or "").strip()
        ipath = str(item.get("path") or "").strip()
        if iid:
            if iid not in retrieved_ids:
                retrieved_ids.append(iid)
            retrieved_lookup.add(iid)
        if ipath:
            retrieved_lookup.add(ipath)

    matched_include = [ref for ref in must_include if ref in retrieved_lookup]
    missing_include = [ref for ref in must_include if ref not in retrieved_lookup]
    leaked_exclude = [ref for ref in must_exclude if ref in retrieved_lookup]

    recall = round(len(matched_include) / len(must_include), 4) if must_include else 1.0
    leak_free = len(leaked_exclude) == 0
    used_chars = int(assembled.get("used_chars") or 0)
    budget_ok = used_chars <= budget

    if must_include:
        must_set = set(must_include)
        useful_chars = sum(
            int(item.get("chars") or 0)
            for item in items
            if isinstance(item, dict)
            and (
                str(item.get("id") or "").strip() in must_set
                or str(item.get("path") or "").strip() in must_set
            )
        )
        token_efficiency = (
            round(min(1.0, useful_chars / used_chars), 4) if used_chars > 0 else 0.0
        )
    else:
        token_efficiency = 1.0 if budget_ok else 0.0

    passed = bool(recall == 1.0 and leak_free and budget_ok)
    return {
        "id": norm["id"],
        "contribution": norm["contribution"],
        "budget": budget,
        "used_chars": used_chars,
        "retrieved": retrieved_ids,
        "matched_include": matched_include,
        "missing_include": missing_include,
        "leaked_exclude": leaked_exclude,
        "recall": recall,
        "leak_free": leak_free,
        "budget_ok": budget_ok,
        "token_efficiency": token_efficiency,
        "passed": passed,
    }


def run_bench(
    root: Path,
    *,
    cases: list[dict] | None = None,
    path: Path | None = None,
) -> dict:
    """Evaluate all golden retrieval cases and return per-case + aggregate metrics."""
    if cases is None:
        loaded = load_eval_cases(root, path=path)
    else:
        loaded = [_normalize_case(item, idx + 1) for idx, item in enumerate(cases)]

    results = [evaluate_case(root, case) for case in loaded]
    total = len(results)
    if total == 0:
        return {
            "ok": True,
            "total": 0,
            "passed_count": 0,
            "failed_count": 0,
            "recall": 1.0,
            "leak_free": True,
            "budget_ok": True,
            "token_efficiency": 0.0,
            "passed": True,
            "cases": [],
        }

    passed_count = sum(1 for r in results if r["passed"])
    avg_recall = round(sum(r["recall"] for r in results) / total, 4)
    all_leak_free = all(r["leak_free"] for r in results)
    all_budget_ok = all(r["budget_ok"] for r in results)
    avg_efficiency = round(sum(r["token_efficiency"] for r in results) / total, 4)
    all_passed = passed_count == total

    return {
        "ok": all_passed,
        "total": total,
        "passed_count": passed_count,
        "failed_count": total - passed_count,
        "recall": avg_recall,
        "leak_free": all_leak_free,
        "budget_ok": all_budget_ok,
        "token_efficiency": avg_efficiency,
        "passed": all_passed,
        "cases": results,
    }
