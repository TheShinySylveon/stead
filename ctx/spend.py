"""Cumulative spend ledger and daily/monthly spend cap enforcement (#53).

Tracks provider-reported token usage and USD spend across builds in a local,
gitignored JSONL ledger (``private/spend.jsonl``). Prefers provider-reported
cost fields (for example OpenRouter's ``usage.cost``) when present, falling
back to the configured per-1M token pricing.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, UTC
from pathlib import Path

from ctx.autonomy import factory_defaults

_SPEND_LOCK = threading.Lock()
_SUMMARY_CACHE: dict[tuple[str, str, str, int, int], dict] = {}


class SpendCapError(Exception):
    """Raised when a daily or monthly cumulative spend cap is reached."""


def ledger_path(root: Path) -> Path:
    return root / "private" / "spend.jsonl"


def compute_cost_usd(prompt_tokens: int, completion_tokens: int,
                     settings: dict | None = None,
                     provider_cost_usd: float | None = None,
                     *, cached_tokens: int = 0) -> float:
    """Return USD cost, preferring provider-reported cost when present."""
    if provider_cost_usd is not None and provider_cost_usd >= 0:
        return round(float(provider_cost_usd), 6)
    s = settings or {}
    in_price = float(s.get("input_price_per_mtok", s.get("input_price", 0.0)) or 0.0)
    out_price = float(s.get("output_price_per_mtok", s.get("output_price", 0.0)) or 0.0)
    if in_price <= 0 and out_price <= 0:
        return 0.0
    total_in = max(0, int(prompt_tokens))
    cached = min(max(0, int(cached_tokens)), total_in) if cached_tokens > 0 else 0
    uncached = total_in - cached
    usd = (
        (uncached / 1_000_000.0) * in_price
        + (cached / 1_000_000.0) * (0.1 * in_price)
        + (max(0, int(completion_tokens)) / 1_000_000.0) * out_price
    )
    return round(usd, 6)


def record_spend(root: Path, *, provider: str = "", model: str = "",
                 prompt_tokens: int = 0, completion_tokens: int = 0,
                 cached_tokens: int = 0,
                 cost_usd: float = 0.0, provider_reported: bool = False,
                 estimated: bool = False, role: str = "build",
                 contribution: str = "", now: datetime | None = None) -> dict:
    """Append one usage/spend entry to ``private/spend.jsonl``."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    entry = {
        "timestamp": ts.isoformat(),
        "day": ts.strftime("%Y-%m-%d"),
        "month": ts.strftime("%Y-%m"),
        "provider": str(provider or ""),
        "model": str(model or ""),
        "role": str(role or "build"),
        "contribution": str(contribution or ""),
        "prompt_tokens": max(0, int(prompt_tokens)),
        "completion_tokens": max(0, int(completion_tokens)),
        "cached_tokens": max(0, int(cached_tokens)),
        "cost_usd": round(max(0.0, float(cost_usd)), 6),
        "provider_reported": bool(provider_reported),
        "estimated": bool(estimated),
    }
    path = ledger_path(root)
    with _SPEND_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    return entry


def summarize_spend(root: Path, *, now: datetime | None = None) -> dict:
    """Aggregate today's, this month's, and all-time spend from the ledger."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    today = ts.strftime("%Y-%m-%d")
    month = ts.strftime("%Y-%m")
    path = ledger_path(root)
    cache_key: tuple[str, str, str, int, int] | None = None
    if path.is_file():
        try:
            st = path.stat()
            cache_key = (str(path.resolve()), today, month, st.st_mtime_ns, st.st_size)
            with _SPEND_LOCK:
                cached = _SUMMARY_CACHE.get(cache_key)
                if cached is not None:
                    return {
                        **cached,
                        "by_role": {k: dict(v) for k, v in cached["by_role"].items()},
                    }
        except OSError:
            cache_key = None
    day_usd = 0.0
    month_usd = 0.0
    total_usd = 0.0
    day_tokens = 0
    month_tokens = 0
    total_tokens = 0
    cached_tokens = 0
    entries = 0
    provider_reported = 0
    by_role: dict[str, dict[str, float | int]] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            entries += 1
            if item.get("provider_reported"):
                provider_reported += 1
            usd = float(item.get("cost_usd") or 0.0)
            toks = int(item.get("prompt_tokens") or 0) + int(item.get("completion_tokens") or 0)
            cached_tokens += max(0, int(item.get("cached_tokens") or 0))
            role = str(item.get("role") or "build")
            bucket = by_role.setdefault(role, {"usd": 0.0, "tokens": 0, "entries": 0})
            bucket["usd"] = round(float(bucket["usd"]) + usd, 6)
            bucket["tokens"] = int(bucket["tokens"]) + toks
            bucket["entries"] = int(bucket["entries"]) + 1
            total_usd += usd
            total_tokens += toks
            if item.get("month") == month:
                month_usd += usd
                month_tokens += toks
            if item.get("day") == today:
                day_usd += usd
                day_tokens += toks
    result = {
        "day": today,
        "month": month,
        "day_usd": round(day_usd, 6),
        "month_usd": round(month_usd, 6),
        "total_usd": round(total_usd, 6),
        "day_tokens": day_tokens,
        "month_tokens": month_tokens,
        "total_tokens": total_tokens,
        "cached_tokens": cached_tokens,
        "entries": entries,
        "provider_reported_entries": provider_reported,
        "by_role": by_role,
    }
    if cache_key is not None:
        with _SPEND_LOCK:
            if len(_SUMMARY_CACHE) > 64:
                _SUMMARY_CACHE.clear()
            _SUMMARY_CACHE[cache_key] = {
                **result,
                "by_role": {k: dict(v) for k, v in by_role.items()},
            }
    return result


def check_spend_caps(root: Path, *, extra_usd: float = 0.0,
                     now: datetime | None = None) -> dict:
    """Enforce configured daily and monthly USD spend caps. Raises SpendCapError."""
    defaults = factory_defaults(root)
    day_cap = float(defaults.get("max_spend_per_day_usd") or 0.0)
    month_cap = float(defaults.get("max_spend_per_month_usd") or 0.0)
    summary = summarize_spend(root, now=now)
    if day_cap > 0 and (summary["day_usd"] + extra_usd) >= day_cap:
        msg = (
            f"daily spend cap reached: ${summary['day_usd'] + extra_usd:.4f} / ${day_cap:.2f} USD "
            f"on {summary['day']}. Raise max_spend_per_day_usd in Settings or with "
            "`stead factory defaults --max-spend-per-day`."
        )
        try:
            from ctx.notify import send_notification
            send_notification(root, "spend_cap_warning", "Daily spend cap reached", msg)
        except Exception:  # noqa: BLE001 — notification is best-effort
            pass
        raise SpendCapError(msg)
    if month_cap > 0 and (summary["month_usd"] + extra_usd) >= month_cap:
        msg = (
            f"monthly spend cap reached: ${summary['month_usd'] + extra_usd:.4f} / ${month_cap:.2f} USD "
            f"in {summary['month']}. Raise max_spend_per_month_usd in Settings or with "
            "`stead factory defaults --max-spend-per-month`."
        )
        try:
            from ctx.notify import send_notification
            send_notification(root, "spend_cap_warning", "Monthly spend cap reached", msg)
        except Exception:  # noqa: BLE001 — notification is best-effort
            pass
        raise SpendCapError(msg)
    return summary
