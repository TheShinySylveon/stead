"""Zero-dependency outbound notifications (OS desktop, terminal bell, Slack/Discord/webhook).

Solves the "blocked agent" problem: when a background build finishes, fails,
needs spec approval, or approaches a spend cap, Stead can alert the operator
locally (OS notification / bell) or via an opt-in HTTPS webhook.

Webhook URLs are stored only in gitignored ``stead.json`` (never in ``context/``)
and are redacted in public views.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ctx import config

NOTIFY_EVENTS = (
    "spec_drafted",
    "build_completed",
    "build_failed",
    "ci_repair_needed",
    "spend_cap_warning",
)
WEBHOOK_KINDS = ("generic", "slack", "discord")


class NotifyError(Exception):
    """Raised when notification configuration is invalid."""


def _redact_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    host = parsed.netloc or ""
    tail = raw[-4:] if len(raw) >= 8 else ""
    return f"{parsed.scheme}://{host}/…{tail}" if host else "configured"


def load_notify_config(root: Path) -> dict:
    """Load raw notification settings from stead.json."""
    block = config.read_raw(root).get("notify")
    if not isinstance(block, dict):
        return {
            "desktop": False,
            "bell": False,
            "webhook_url": "",
            "webhook_kind": "generic",
            "events": list(NOTIFY_EVENTS),
        }
    raw_events = block.get("events")
    if isinstance(raw_events, list):
        events = [e for e in raw_events if e in NOTIFY_EVENTS]
    else:
        events = list(NOTIFY_EVENTS)
    kind = str(block.get("webhook_kind") or "generic").strip().lower()
    if kind not in WEBHOOK_KINDS:
        kind = "generic"
    return {
        "desktop": bool(block.get("desktop")),
        "bell": bool(block.get("bell")),
        "webhook_url": str(block.get("webhook_url") or "").strip(),
        "webhook_kind": kind,
        "events": events,
    }


def public_notify_config(root: Path) -> dict:
    """Safe notification settings for Cockpit/CLI display (redacts webhook URL)."""
    cfg = load_notify_config(root)
    return {
        "desktop": cfg["desktop"],
        "bell": cfg["bell"],
        "webhook_set": bool(cfg["webhook_url"]),
        "webhook_redacted": _redact_url(cfg["webhook_url"]),
        "webhook_kind": cfg["webhook_kind"],
        "events": cfg["events"],
        "available_events": list(NOTIFY_EVENTS),
        "available_kinds": list(WEBHOOK_KINDS),
    }


def save_notify_config(
    root: Path,
    *,
    desktop: bool | None = None,
    bell: bool | None = None,
    webhook_url: str | None = None,
    webhook_kind: str | None = None,
    events: list[str] | None = None,
    clear_webhook: bool = False,
) -> dict:
    """Persist notification settings atomically in stead.json."""
    current = load_notify_config(root)
    if desktop is not None:
        current["desktop"] = bool(desktop)
    if bell is not None:
        current["bell"] = bool(bell)
    if clear_webhook:
        current["webhook_url"] = ""
    elif webhook_url is not None:
        cleaned = webhook_url.strip()
        if cleaned:
            parsed = urllib.parse.urlparse(cleaned)
            if parsed.scheme != "https" or not parsed.netloc:
                raise NotifyError("webhook_url must be a valid https:// URL")
            from ctx.models import ModelError, _check_url
            try:
                _check_url(cleaned, allow_private=False)
            except ModelError as exc:
                raise NotifyError(str(exc)) from exc
            current["webhook_url"] = cleaned
    if webhook_kind is not None:
        kind = webhook_kind.strip().lower()
        if kind not in WEBHOOK_KINDS:
            raise NotifyError(f"invalid webhook_kind {webhook_kind!r}; expected {', '.join(WEBHOOK_KINDS)}")
        current["webhook_kind"] = kind
    if events is not None:
        invalid = [e for e in events if e not in NOTIFY_EVENTS]
        if invalid:
            raise NotifyError(f"unknown notification event(s): {', '.join(invalid)}")
        current["events"] = list(dict.fromkeys(events))

    config.save_blocks(root, notify=current)
    return public_notify_config(root)


def format_webhook_payload(
    kind: str,
    event: str,
    title: str,
    message: str,
    details: dict | None = None,
) -> dict:
    """Build a Slack, Discord, or generic JSON webhook payload."""
    details = details or {}
    if kind == "slack":
        fields = [
            {"type": "mrkdwn", "text": f"*{k}:* `{v}`"}
            for k, v in list(details.items())[:6]
        ]
        blocks = [
            {"type": "header", "text": {"type": "plain_text", "text": f"Stead: {title}"[:150]}},
            {"type": "section", "text": {"type": "mrkdwn", "text": message[:2000]}},
        ]
        if fields:
            blocks.append({"type": "section", "fields": fields})
        return {"text": f"[Stead · {event}] {title}: {message}", "blocks": blocks}
    if kind == "discord":
        color = 0xE5534B if "fail" in event or "cap" in event else 0xE3B341
        embed = {
            "title": f"Stead: {title}"[:250],
            "description": message[:2000],
            "color": color,
            "fields": [
                {"name": str(k)[:100], "value": f"`{v}`"[:500], "inline": True}
                for k, v in list(details.items())[:6]
            ],
        }
        return {"content": f"**Stead** (`{event}`)", "embeds": [embed]}
    return {
        "source": "stead",
        "event": event,
        "title": title,
        "message": message,
        "details": details,
    }


def _send_desktop(title: str, message: str) -> tuple[bool, str]:
    """Best-effort native OS desktop notification without shell interpolation."""
    clean_title = title.replace('"', "'").replace("\n", " ")[:120]
    clean_msg = message.replace('"', "'").replace("\n", " ")[:240]
    try:
        if sys.platform == "darwin" and shutil.which("osascript"):
            script = f'display notification "{clean_msg}" with title "Stead — {clean_title}"'
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True, timeout=5, check=False,
            )
            return proc.returncode == 0, (proc.stderr or "").strip()
        if sys.platform.startswith("linux") and shutil.which("notify-send"):
            proc = subprocess.run(
                ["notify-send", f"Stead — {clean_title}", clean_msg],
                capture_output=True, text=True, timeout=5, check=False,
            )
            return proc.returncode == 0, (proc.stderr or "").strip()
        if sys.platform == "win32":
            ps = shutil.which("powershell") or shutil.which("pwsh")
            if ps:
                t_ps = clean_title.replace("'", "''")
                m_ps = clean_msg.replace("'", "''")
                script = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$n = New-Object System.Windows.Forms.NotifyIcon; "
                    "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                    "$n.Visible = $true; "
                    f"$n.ShowBalloonTip(4000, 'Stead - {t_ps}', '{m_ps}', "
                    "[System.Windows.Forms.ToolTipIcon]::Info); "
                    "Start-Sleep -Milliseconds 300; $n.Dispose()"
                )
                proc = subprocess.run(
                    [ps, "-NoProfile", "-NonInteractive", "-Command", script],
                    capture_output=True, text=True, timeout=8, check=False,
                )
                return proc.returncode == 0, (proc.stderr or "").strip()
        return False, f"no desktop notifier available on {sys.platform}"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _post_webhook(url: str, payload: dict, *, timeout: float = 5.0) -> tuple[bool, str]:
    """POST JSON payload to an HTTPS webhook URL with SSRF protection."""
    from ctx.models import ModelError, _check_url
    try:
        _check_url(url, allow_private=False)
    except ModelError as exc:
        return False, str(exc)
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "Stead-Notify/1.0"},
        method="POST",
    )
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise urllib.error.HTTPError(newurl, code, "redirects disabled for webhook", headers, fp)

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            return 200 <= code < 300, f"HTTP {code}"
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        return False, str(exc)


def send_notification(
    root: Path,
    event: str,
    title: str,
    message: str,
    *,
    details: dict | None = None,
    force: bool = False,
) -> dict:
    """Deliver a notification across configured channels. Never raises on delivery error."""
    cfg = load_notify_config(root)
    if not force and event not in cfg["events"]:
        return {"ok": True, "skipped": True, "delivered": [], "errors": []}

    delivered: list[str] = []
    errors: list[str] = []

    if cfg["bell"]:
        try:
            sys.stderr.write("\a")
            sys.stderr.flush()
            delivered.append("bell")
        except OSError as exc:
            errors.append(f"bell: {exc}")

    if cfg["desktop"]:
        ok, err = _send_desktop(title, message)
        if ok:
            delivered.append("desktop")
        else:
            errors.append(f"desktop: {err}")

    if cfg["webhook_url"]:
        payload = format_webhook_payload(cfg["webhook_kind"], event, title, message, details)
        ok, info = _post_webhook(cfg["webhook_url"], payload)
        if ok:
            delivered.append(f"webhook:{cfg['webhook_kind']}")
        else:
            errors.append(f"webhook: {info}")

    return {
        "ok": not errors,
        "event": event,
        "delivered": delivered,
        "errors": errors,
    }


def test_notification(root: Path) -> dict:
    """Send a test notification across all currently enabled channels."""
    return send_notification(
        root,
        "build_completed",
        "Test notification",
        "Stead notifications are connected and working.",
        details={"status": "ok", "source": "test"},
        force=True,
    )
