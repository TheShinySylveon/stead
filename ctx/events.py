"""Append-only context event log (`history/events.jsonl`) and quarterly compaction."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

EVENTS_REL = "history/events.jsonl"
_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")
_EVENTS_LOCK = threading.Lock()


class EventError(Exception):
    pass


def events_path(root: Path) -> Path:
    return root / EVENTS_REL


def record_event(root: Path, kind: str, *, target: str = "", repo: str = "",
                 summary: str = "", visibility: str = "public",
                 timestamp: str | None = None) -> dict:
    """Append one structured event to ``history/events.jsonl`` (public fields only)."""
    kind_s = (kind or "").strip().lower()
    if not kind_s:
        raise EventError("event kind is required")
    vis = (visibility or "public").strip().lower()
    if vis not in ("public", "private"):
        raise EventError(f"invalid visibility: {visibility!r}")
    entry = {
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind_s,
        "target": (target or "").strip(),
        "repo": (repo or "").strip(),
        "summary": (summary or "").strip()[:300],
        "visibility": vis,
    }
    path = events_path(root)
    with _EVENTS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_events(root: Path, *, visibility: str | None = None) -> list[dict]:
    path = events_path(root)
    if not path.is_file():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if visibility and rec.get("visibility") != visibility:
            continue
        out.append(rec)
    return out


def _quarter_bounds(quarter: str) -> tuple[str, str]:
    match = _QUARTER_RE.match((quarter or "").strip())
    if not match:
        raise EventError("quarter must match YYYY-QN (for example 2026-Q4)")
    year = int(match.group(1))
    q = int(match.group(2))
    start_month = (q - 1) * 3 + 1
    end_month = start_month + 2
    return f"{year:04d}-{start_month:02d}-01", f"{year:04d}-{end_month:02d}-31T23:59:59Z"


def compact_quarter(root: Path, quarter: str, *, dry_run: bool = True,
                    include_private: bool = False,
                    generate: bool = False, transport=None) -> dict:
    """Summarize events in ``quarter`` (YYYY-QN) into ``history/YYYY-QN.md``."""
    start, end = _quarter_bounds(quarter)
    vis_filter = None if include_private else "public"
    matched = [
        ev for ev in read_events(root, visibility=vis_filter)
        if start <= str(ev.get("timestamp") or "") <= end
    ]
    lines = [
        f"# History — {quarter}",
        "",
        f"Compacted from `{EVENTS_REL}` ({len(matched)} event(s)).",
        "",
    ]
    by_kind: dict[str, list[dict]] = {}
    for ev in matched:
        by_kind.setdefault(str(ev.get("kind") or "event"), []).append(ev)
    ledger_lines: list[str] = []
    for kind in sorted(by_kind):
        ledger_lines.append(f"## {kind}")
        ledger_lines.append("")
        for ev in by_kind[kind]:
            ts = str(ev.get("timestamp") or "")[:10]
            target = f" `{ev['target']}`" if ev.get("target") else ""
            repo = f" ({ev['repo']})" if ev.get("repo") else ""
            summary = f" — {ev['summary']}" if ev.get("summary") else ""
            ledger_lines.append(f"- {ts}{target}{repo}{summary}")
        ledger_lines.append("")

    generated_summary = ""
    if generate and matched:
        from ctx import models
        prompt = (
            f"Summarize the following {quarter} Stead event ledger into a concise, "
            "factual 3-6 bullet executive summary. Report only what is present; do not invent facts.\n\n"
            + "\n".join(ledger_lines)
        )
        try:
            generated_summary = models.draft(root, prompt, transport=transport).strip()
        except models.ModelError as exc:
            raise EventError(f"could not draft quarterly summary: {exc}") from exc
        if generated_summary:
            lines += ["## Executive summary", "", generated_summary, ""]

    lines.extend(ledger_lines)
    markdown = "\n".join(lines).rstrip() + "\n"
    out_path = root / "history" / f"{quarter}.md"
    if not dry_run:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
    return {
        "ok": True,
        "quarter": quarter,
        "dry_run": bool(dry_run),
        "generated": bool(generated_summary),
        "event_count": len(matched),
        "path": out_path.relative_to(root).as_posix(),
        "markdown": markdown,
    }
