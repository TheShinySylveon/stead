"""Read-only inbound OSS PR sync and deterministic maintainer triage.

Stdlib only. Never posts comments, labels, reviews, pushes, or merges.
"""

from __future__ import annotations

import inspect
import re
from datetime import date
from pathlib import Path

from ctx import db, frontmatter, objects, safety, slop, sync, test_quality

BUCKETS = ("quick_win", "contested", "slop_or_gate_risk", "needs_arch_review")
BUCKET_LABELS = {
    "quick_win": "Quick wins",
    "contested": "Contested / duplicate PRs",
    "slop_or_gate_risk": "Slop or gate risks",
    "needs_arch_review": "Needs architecture review",
}

_CLOSING_CLAUSE_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b[:\s]*"
    r"(?:(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#\d+"
    r"(?:[,\s]+(?:and\s+)?(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#\d+)*)",
    re.IGNORECASE,
)
_ISSUE_NUM_RE = re.compile(r"#(\d+)\b")
_FENCED_BLOCK_RE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\r?\n([\s\S]*?)```")

_DOC_EXTENSIONS = frozenset({".md", ".markdown", ".rst", ".txt", ".adoc"})
_DOC_STEMS = frozenset({"readme", "changelog", "license", "contributing", "authors"})

_LANG_TO_FILENAME = {
    "py": "snippet.py",
    "python": "snippet.py",
    "js": "snippet.js",
    "javascript": "snippet.js",
    "jsx": "snippet.js",
    "ts": "snippet.ts",
    "typescript": "snippet.ts",
    "tsx": "snippet.ts",
    "go": "snippet.go",
    "rs": "snippet.rs",
    "rust": "snippet.rs",
    "c": "snippet.c",
    "h": "snippet.h",
}

_PR_LIST_FIELDS = (
    "number,title,url,author,additions,deletions,files,body,"
    "statusCheckRollup,reviewDecision,createdAt,updatedAt"
)


class PrTriageError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _parse_owner_name(url: str) -> str:
    raw = str(url or "").strip().rstrip("/")
    for prefix in ("https://github.com/", "http://github.com/",
                   "git@github.com:", "github.com/"):
        if raw.startswith(prefix):
            rest = raw[len(prefix):].rstrip("/")
            if rest.endswith(".git"):
                rest = rest[:-4]
            parts = [p for p in rest.split("/") if p]
            if len(parts) == 2:
                return f"{parts[0]}/{parts[1]}"
            return ""
    return ""


def _resolve_repo(root: Path, repo_ref: str) -> tuple[Path, dict, str]:
    ref = str(repo_ref or "").strip()
    if not ref:
        raise PrTriageError("repo is required")
    found = objects.find(root, "repo", ref)
    if found is not None:
        return found
    if "/" in ref:
        target = ref.casefold()
        for path, meta, body in objects.iter_objects(root, "repo"):
            if _parse_owner_name(str(meta.get("url") or "")).casefold() == target:
                return path, meta, body
    raise PrTriageError(f"repo not found: {repo_ref!r}")


def _extract_closing_issues(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for clause in _CLOSING_CLAUSE_RE.finditer(text or ""):
        for m in _ISSUE_NUM_RE.finditer(clause.group(0)):
            ref = f"#{m.group(1)}"
            if ref not in seen:
                seen.add(ref)
                found.append(ref)
    return found


def _normalize_str_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list | tuple):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _extract_changed_files(raw_files) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for entry in raw_files or []:
        if isinstance(entry, dict):
            p = str(entry.get("path") or entry.get("filename") or "").strip()
        else:
            p = str(entry or "").strip()
        if p and p not in seen:
            seen.add(p)
            paths.append(p)
        if len(paths) >= 50:
            break
    return paths


def _extract_author(raw_author) -> str:
    if isinstance(raw_author, dict):
        return str(raw_author.get("login") or raw_author.get("name") or "").strip()
    return str(raw_author or "").strip()


def _invoke_fetcher(fetcher, owner_name: str, limit: int):
    try:
        sig = inspect.signature(fetcher)
    except (TypeError, ValueError):
        return fetcher(owner_name, limit=limit)
    params = list(sig.parameters.values())
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    pos_params = [
        p for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    kw_names = {
        p.name for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    if has_var_pos or len(pos_params) >= 2:
        return fetcher(owner_name, limit)
    if len(pos_params) == 1:
        if "limit" in kw_names or has_var_kw:
            return fetcher(owner_name, limit=limit)
        return fetcher(owner_name)
    if "repo" in kw_names or "owner_name" in kw_names or has_var_kw:
        kwargs = {"limit": limit} if ("limit" in kw_names or has_var_kw) else {}
        if "repo" in kw_names:
            kwargs["repo"] = owner_name
        elif "owner_name" in kw_names:
            kwargs["owner_name"] = owner_name
        return fetcher(**kwargs)
    return fetcher()


def sync_inbound_prs(root: Path, repo_ref: str, *, limit: int = 30, fetcher=None) -> dict:
    """Fetch open inbound PRs for one GitHub repo (read-only) and upsert local cache."""
    db.require_db(root)
    _repo_path, repo_meta, _repo_body = _resolve_repo(root, repo_ref)
    repo_id = str(repo_meta.get("id") or _repo_path.stem)
    owner_name = _parse_owner_name(str(repo_meta.get("url") or ""))
    if not owner_name:
        raise PrTriageError(f"repo {repo_id!r} has no GitHub owner/name URL")

    capped_limit = max(1, min(int(limit or 30), 200))
    if fetcher is None:
        raw_prs = sync._gh_json([
            "pr", "list",
            "--repo", owner_name,
            "--state", "open",
            "--limit", str(capped_limit),
            "--json", _PR_LIST_FIELDS,
        ]) or []
    else:
        raw_prs = _invoke_fetcher(fetcher, owner_name, capped_limit) or []

    today = date.today().isoformat()
    slug = sync._slugify(owner_name.replace("/", "-"))
    contrib_dir = root / "context" / "contributions"
    contrib_dir.mkdir(parents=True, exist_ok=True)

    written: list[tuple[Path, dict, str]] = []
    prs_out: list[dict] = []

    for raw in raw_prs:
        if not isinstance(raw, dict):
            continue
        number = int(raw.get("number") or 0)
        if number <= 0:
            continue
        title = str(raw.get("title") or f"PR #{number}").strip()
        url = str(raw.get("url") or f"https://github.com/{owner_name}/pull/{number}").strip()
        pr_author = _extract_author(raw.get("author"))
        additions = int(raw.get("additions") or 0)
        deletions = int(raw.get("deletions") or 0)
        changed_files = _extract_changed_files(raw.get("files"))
        pr_body = str(raw.get("body") or "")
        closing_issues = _extract_closing_issues(pr_body)

        rollup = raw.get("statusCheckRollup")
        if rollup is not None:
            ci = sync._ci_from_rollup(rollup or [])
        else:
            raw_ci = str(raw.get("ci") or "none").strip().lower()
            ci = raw_ci if raw_ci in ("none", "pending", "pass", "fail") else "none"
        review = sync._review_decision(raw.get("reviewDecision"))
        if review == "none" and str(raw.get("review") or "").strip().lower() in (
            "requested", "approved", "changes",
        ):
            review = str(raw["review"]).strip().lower()

        stem = f"{slug}-pr-{number}"
        path = contrib_dir / f"{stem}.md"
        contrib_id = f"contribution-{stem}"

        if not path.exists() and url:
            target_url = url.rstrip("/")
            for candidate in sorted(contrib_dir.glob("*.md")):
                try:
                    cmeta, _cbody = frontmatter.parse(candidate.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if str(cmeta.get("url") or "").strip().rstrip("/") == target_url:
                    path = candidate
                    contrib_id = str(cmeta.get("id") or contrib_id)
                    break

        is_new = not path.exists()
        if is_new:
            meta: dict = {"id": contrib_id, "type": "contribution", "created": today}
            existing_body = ""
        else:
            meta, existing_body = frontmatter.parse(path.read_text(encoding="utf-8"))
            meta.setdefault("id", contrib_id)
            meta.setdefault("type", "contribution")
            meta.setdefault("created", today)

        tags = _normalize_str_list(meta.get("tags"))
        if "inbound-pr" not in tags:
            tags.append("inbound-pr")

        meta.update({
            "title": title,
            "updated": today,
            "repo": repo_id,
            "kind": "pr",
            "number": number,
            "url": url,
            "state": "open",
            "ci": ci,
            "review": review,
            "visibility": "public",
            "pr_author": pr_author,
            "additions": additions,
            "deletions": deletions,
            "changed_files": changed_files,
            "closing_issues": closing_issues,
            "tags": tags,
        })
        meta.setdefault("role", "reviewer")
        meta.setdefault("method", "spec-kit")

        if not is_new and existing_body.strip():
            file_body = existing_body if existing_body.endswith("\n") else existing_body + "\n"
        else:
            parts = [f"# {title}"]
            if pr_body.strip():
                parts.append(pr_body.strip())
            parts.append(
                f"PR #{number} in {owner_name} — {url}\n"
                f"{sync._CACHE_NOTE} on {today}."
            )
            file_body = "\n\n".join(parts) + "\n"

        objects.atomic_write_text(path, frontmatter.dumps(meta, file_body))
        written.append((path, meta, file_body))
        prs_out.append({
            "id": str(meta["id"]),
            "number": number,
            "title": title,
            "url": url,
            "pr_author": pr_author,
            "additions": additions,
            "deletions": deletions,
            "changed_files": changed_files,
            "closing_issues": closing_issues,
            "ci": ci,
            "review": review,
            "path": path.relative_to(root).as_posix(),
        })

    if written:
        conn = db.connect(root)
        try:
            for path, meta, file_body in written:
                db.index_contribution(conn, root, path, meta, today, file_body, update_objects=True)
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "repo": repo_id,
        "synced": len(prs_out),
        "prs": prs_out,
    }


def _is_doc_path(rel_path: str) -> bool:
    rel = safety._clean(rel_path).casefold()
    if not rel:
        return False
    if rel.startswith(("docs/", "doc/")):
        return True
    p = Path(rel)
    if p.suffix.lower() in _DOC_EXTENSIONS:
        return True
    return p.stem.lower() in _DOC_STEMS


def _extract_fenced_blocks(body: str) -> list[tuple[str, str]]:
    return [
        (m.group(1).strip().lower(), m.group(2))
        for m in _FENCED_BLOCK_RE.finditer(body or "")
        if m.group(2).strip()
    ]


def _scan_body_and_snippet_risks(
    body: str,
    diff_snippet: str,
    custom_rules: list[dict],
) -> list[str]:
    flags: list[str] = []
    seen: set[str] = set()

    def _add(flag: str) -> None:
        if flag not in seen:
            seen.add(flag)
            flags.append(flag)

    def _scan_diff(text: str) -> None:
        for hit in slop.slop_flags_for_diff(text, custom_rules=custom_rules, hard_only=True):
            _add(f"slop:{hit['rule']}")
        for hit in test_quality.check_diff_tests(text):
            _add(f"test-quality:{hit['rule']}")

    if diff_snippet.strip():
        _scan_diff(diff_snippet)

    if body and ("diff --git " in body or ("\n+++ " in body and "\n@@ " in body)):
        _scan_diff(body)

    for lang, code_block in _extract_fenced_blocks(body):
        if lang == "diff":
            _scan_diff(code_block)
            continue
        fname = _LANG_TO_FILENAME.get(lang, "")
        if fname:
            for hit in slop.hard_flags(fname, code_block, custom_rules=custom_rules):
                _add(f"slop:{hit['rule']}")
            if fname.endswith(".py") and "def test" in code_block:
                for hit in test_quality.check_test_file("tests/test_snippet.py", code_block):
                    _add(f"test-quality:{hit['rule']}")

    if custom_rules and body:
        for hit in slop.hard_flags("pr-body.md", body, custom_rules=custom_rules):
            _add(f"slop:{hit['rule']}")

    return flags


def triage_repo_prs(root: Path, repo_ref: str) -> dict:
    """Deterministically triage cached open PRs for ``repo_ref`` into maintainer buckets."""
    _repo_path, repo_meta, _repo_body = _resolve_repo(root, repo_ref)
    repo_id = str(repo_meta.get("id") or _repo_path.stem)
    repo_title = str(repo_meta.get("title") or repo_id)

    raw_code = str(repo_meta.get("code_path") or "").strip()
    code_path = Path(raw_code) if raw_code and Path(raw_code).is_dir() else None
    custom_rules = slop.load_custom_rules(root, code_path)

    raw_entries: list[tuple[Path, dict, str]] = []
    for path, meta, body in objects.iter_objects(root, "contribution"):
        if str(meta.get("repo") or "").strip() != repo_id:
            continue
        if str(meta.get("kind") or "").strip().lower() != "pr":
            continue
        if str(meta.get("state") or "open").strip().lower() != "open":
            continue
        raw_entries.append((path, meta, body))

    raw_entries.sort(key=lambda t: (int(t[1].get("number") or 0), str(t[1].get("id") or t[0].stem)))

    records: list[dict] = []
    for path, meta, body in raw_entries:
        cid = str(meta.get("id") or path.stem)
        number = int(meta.get("number") or 0)
        title = str(meta.get("title") or path.stem)
        url = str(meta.get("url") or "")
        pr_author = str(meta.get("pr_author") or "")
        additions = int(meta.get("additions") or 0)
        deletions = int(meta.get("deletions") or 0)
        diff_lines = additions + deletions
        ci = str(meta.get("ci") or "none").strip().lower()
        review = str(meta.get("review") or "none").strip().lower()
        changed_files = _normalize_str_list(meta.get("changed_files"))
        closing_issues = _normalize_str_list(meta.get("closing_issues"))
        if not closing_issues and body:
            closing_issues = _extract_closing_issues(body)

        gate_flags: list[str] = []
        advisory_flags: list[str] = []

        if ci == "fail":
            gate_flags.append("ci-fail")

        has_test_file = any(safety.is_test_path(f) for f in changed_files)
        has_doc_file = any(_is_doc_path(f) for f in changed_files)
        has_code_file = any(
            not safety.is_test_path(f) and not _is_doc_path(f)
            for f in changed_files
        )

        for f in changed_files:
            if safety.is_ci_path(f):
                gate_flags.append(f"ci-workflow:{f}")
                continue
            prot = safety.protected_by(f, repo_meta)
            if prot is not None and not safety.test_addition_allowed(f, repo_meta):
                gate_flags.append(f"protected-path:{f}")

        if has_code_file and not has_test_file:
            advisory_flags.append("missing-tests")

        diff_snippet = str(meta.get("diff_snippet") or "")
        gate_flags.extend(_scan_body_and_snippet_risks(body, diff_snippet, custom_rules))

        records.append({
            "id": cid,
            "number": number,
            "title": title,
            "url": url,
            "pr_author": pr_author,
            "ci": ci,
            "review": review,
            "additions": additions,
            "deletions": deletions,
            "diff_lines": diff_lines,
            "changed_files": changed_files,
            "closing_issues": closing_issues,
            "contested_with": [],
            "contested_reasons": [],
            "_gate_flags": list(dict.fromkeys(gate_flags)),
            "_advisory_flags": list(dict.fromkeys(advisory_flags)),
            "_has_test_or_doc": has_test_file or has_doc_file,
            "path": path.relative_to(root).as_posix(),
        })

    # Pairwise contested / duplicate detection
    for idx, rec_a in enumerate(records):
        issues_a = {x.lstrip("#").lower() for x in rec_a["closing_issues"] if x}
        files_a = {safety._clean(f).casefold() for f in rec_a["changed_files"] if f}
        for rec_b in records[idx + 1:]:
            issues_b = {x.lstrip("#").lower() for x in rec_b["closing_issues"] if x}
            files_b = {safety._clean(f).casefold() for f in rec_b["changed_files"] if f}
            shared = sorted(issues_a & issues_b)
            reasons: list[str] = []
            if shared:
                reasons.append("shares closing issue " + ", ".join(f"#{s}" for s in shared))
            if files_a and files_b:
                union = files_a | files_b
                jaccard = len(files_a & files_b) / len(union)
                if jaccard >= 0.5:
                    reasons.append(f"file overlap {round(jaccard * 100)}%")
            if reasons:
                reason_text = "; ".join(reasons)
                rec_a["contested_with"].append(rec_b["id"])
                rec_b["contested_with"].append(rec_a["id"])
                rec_a["contested_reasons"].append(f"#{rec_b['number']}: {reason_text}")
                rec_b["contested_reasons"].append(f"#{rec_a['number']}: {reason_text}")

    items: list[dict] = []
    buckets: dict[str, list[dict]] = {b: [] for b in BUCKETS}
    for rec in records:
        gate_flags = rec.pop("_gate_flags")
        advisory_flags = rec.pop("_advisory_flags")
        has_test_or_doc = rec.pop("_has_test_or_doc")
        risk_flags = list(dict.fromkeys([*gate_flags, *advisory_flags]))

        if gate_flags:
            bucket = "slop_or_gate_risk"
        elif rec["contested_with"]:
            bucket = "contested"
        elif (
            rec["diff_lines"] <= 120
            and rec["ci"] == "pass"
            and has_test_or_doc
            and not risk_flags
        ):
            bucket = "quick_win"
        else:
            bucket = "needs_arch_review"

        rec["risk_flags"] = risk_flags
        rec["bucket"] = bucket
        items.append(rec)
        buckets[bucket].append(rec)

    counts = {b: len(buckets[b]) for b in BUCKETS}
    return {
        "ok": True,
        "repo": repo_id,
        "repo_title": repo_title,
        "total": len(items),
        "counts": counts,
        "buckets": buckets,
        "items": items,
    }


def format_triage_markdown(report: dict) -> str:
    """Render a deterministic markdown summary from a ``triage_repo_prs`` report."""
    repo_title = report.get("repo_title") or report.get("repo") or "(repo)"
    repo_id = report.get("repo") or ""
    counts = report.get("counts") or {}
    buckets = report.get("buckets") or {}

    lines = [
        f"# Inbound PR triage — {repo_title} ({repo_id})",
        "",
        "## Summary",
        f"- Total open PRs: {report.get('total', 0)}",
        f"- Quick wins (`quick_win`): {counts.get('quick_win', 0)}",
        f"- Contested / duplicates (`contested`): {counts.get('contested', 0)}",
        f"- Slop or gate risks (`slop_or_gate_risk`): {counts.get('slop_or_gate_risk', 0)}",
        f"- Needs architecture review (`needs_arch_review`): {counts.get('needs_arch_review', 0)}",
        "",
    ]
    for b in BUCKETS:
        label = BUCKET_LABELS.get(b, b)
        entries = buckets.get(b) or []
        lines.append(f"## {label} (`{b}`, {len(entries)})")
        if not entries:
            lines.append("_None._")
            lines.append("")
            continue
        for pr in entries:
            author = f" by @{pr['pr_author']}" if pr.get("pr_author") else ""
            diff_stat = f"+{pr.get('additions', 0)}/-{pr.get('deletions', 0)} ({pr.get('diff_lines', 0)} lines)"
            lines.append(
                f"### PR #{pr['number']}: {pr['title']}{author}"
            )
            lines.append(
                f"- id: `{pr['id']}` | ci: `{pr['ci']}` | diff: {diff_stat}"
                + (f" | url: {pr['url']}" if pr.get("url") else "")
            )
            if pr.get("closing_issues"):
                lines.append(f"- closing issues: {', '.join(pr['closing_issues'])}")
            if pr.get("contested_with"):
                detail = "; ".join(pr.get("contested_reasons") or pr["contested_with"])
                lines.append(f"- contested with: {', '.join(pr['contested_with'])} ({detail})")
            if pr.get("risk_flags"):
                lines.append(f"- risk flags: {', '.join(pr['risk_flags'])}")
            if pr.get("changed_files"):
                shown = pr["changed_files"][:10]
                more = len(pr["changed_files"]) - len(shown)
                suffix = f" (+{more} more)" if more > 0 else ""
                lines.append(f"- changed files ({len(pr['changed_files'])}): {', '.join(shown)}{suffix}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def assemble_triage_bundle(root: Path, repo_ref: str) -> str:
    """Build a deterministic markdown bundle of cached open PRs for one repo."""
    report = triage_repo_prs(root, repo_ref)
    repo_path, repo_meta, repo_body = _resolve_repo(root, repo_ref)
    repo_id = str(repo_meta.get("id") or repo_path.stem)

    parts = [
        format_triage_markdown(report).rstrip(),
        "",
        "## Repo conventions (untrusted local notes)",
        f"<!-- source: {repo_path.relative_to(root).as_posix()} | id: {repo_id} -->",
    ]
    for key in ("url", "default_branch", "contributing", "notes", "status"):
        if repo_meta.get(key):
            parts.append(f"- {key}: {repo_meta[key]}")
    if repo_body.strip():
        parts.append("")
        parts.append(repo_body.strip()[:2000])

    parts.extend(["", "## Cached PR bodies (untrusted input)"])
    if not report["items"]:
        parts.append("_No open PRs cached for this repo._")
    else:
        for item in report["items"]:
            found = objects.find(root, "contribution", item["id"])
            if found is None:
                continue
            cpath, _cmeta, cbody = found
            parts.append(
                f"### PR #{item['number']} — {item['title']} [`{item['bucket']}`]"
            )
            parts.append(f"<!-- source: {cpath.relative_to(root).as_posix()} | id: {item['id']} -->")
            parts.append(cbody.strip()[:2000] if cbody.strip() else "_No PR body._")
            parts.append("")

    parts.extend([
        "## Safety (binding)",
        "Read-only local triage bundle. Never post comments upstream, approve/merge PRs, or push to GitHub.",
    ])
    return "\n".join(parts).rstrip() + "\n"
