"""HTTP transport, auth, TLS, rate limiting, and session handling for the cockpit.

Separated from ``ctx/ui.py`` so security-sensitive transport code can be audited
independently from snapshot serialization and mutation handlers.
"""

from __future__ import annotations

import email.policy
import errno
import hashlib
import hmac
import json
import os
import secrets
import ssl
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ctx.tasks import TaskRunner

LOOPBACK = ("127.0.0.1", "localhost", "::1")
SESSION_TTL = 24 * 60 * 60
MAX_SESSIONS = 2048

_GATE_STYLE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Stead</title>
<meta name="description" content="Enter the shared-server access token. It is not stored in git.">
<style>
  /* Hallmark: shape app screen, theme Console, redesign full, v2.0.0 */
  :root {
    --color-paper: oklch(17% 0.008 250); --color-paper-2: oklch(21% 0.009 250); --color-paper-3: oklch(13.5% 0.007 250);
    --color-ink: oklch(95% 0.005 250); --color-muted: oklch(71% 0.01 250);
    --color-rule: oklch(31% 0.01 250);
    --color-accent: oklch(82% 0.15 80); --color-accent-ink: oklch(18% 0.04 75); --color-focus: oklch(82% 0.15 80);
    --font-body: "Host Grotesk", "Segoe UI", ui-sans-serif, system-ui, sans-serif;
  }
  html, body { margin: 0; min-height: 100%; overflow-x: clip; }
  body { display: grid; place-items: center; background: var(--color-paper); color: var(--color-ink);
    font: 1rem/1.55 var(--font-body); }
  form { width: min(420px, 92vw); background: var(--color-paper-2); border: 1px solid var(--color-rule);
    border-radius: 10px; padding: 24px; }
  h1 { font: 500 1.728rem/1.05 var(--font-body); letter-spacing: -0.03em; margin: 0 0 8px; text-wrap: balance; }
  p { color: var(--color-muted); }
  input, button { font: inherit; width: 100%; box-sizing: border-box; margin-top: 8px;
    padding: 8px 12px; border-radius: 6px; min-height: 36px; }
  input { background: var(--color-paper-3); color: var(--color-ink); border: 1px solid var(--color-rule); }
  button { background: var(--color-accent); color: var(--color-accent-ink); border: 1px solid var(--color-accent); cursor: pointer; }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  :focus-visible { outline: 2px solid var(--color-focus); outline-offset: 2px; }
</style></head>
<body>
<form method="POST" action="/api/session">
  <h1>Stead</h1>
  __FIELDS__
  <button type="submit">Continue</button>
</form>
</body></html>
"""


def _ui():
    from ctx import ui
    return ui


def _gate_page(people: bool) -> bytes:
    if people:
        fields = (
            "<p>Sign in as yourself. The password is not stored in git.</p>"
            '<input name="name" autocomplete="username" required aria-label="Name">'
            '<input type="password" name="password" autocomplete="current-password" '
            'required aria-label="Password">'
        )
    else:
        fields = (
            "<p>No people yet. Enter the access token, then add an account. "
            "It is not stored in git.</p>"
            '<input type="password" name="token" autocomplete="current-password" '
            'required aria-label="Access token">'
        )
    return _GATE_STYLE.replace("__FIELDS__", fields).encode("utf-8")


ADMIN_ONLY_PATHS = frozenset({
    "/api/account",
    "/api/account/reset",
    "/api/account/role",
    "/api/settings",
    "/api/settings/ui",
    "/api/hook",
    "/api/model",
    "/api/model/add",
    "/api/model/bench",
    "/api/model/role",
    "/api/model/remove",
    "/api/factory/defaults",
    "/api/factory/new",
    "/api/factory/delete",
    "/api/factory/stop",
    "/api/factory/start",
    "/api/factory/watch",
    "/api/prompt/promote",
    "/api/eval/judge",
    "/api/eval/replay",
    "/api/spec/draft",
    "/api/spec/draft-all",
    "/api/review",
    "/api/repair",
    "/api/repo/detect-checks",
    "/api/build/lock/remove",
    "/api/context/publish",
    "/api/context/compact",
    "/api/schedule",
    "/api/gc",
    "/api/backup",
    "/api/init",
    "/api/doctor/fix",
    "/api/sync/context",
})


def check_permission(role: str, method: str, path: str) -> str | None:
    """Return an error message if ``role`` may not perform ``method`` on ``path``."""
    r = (role or "admin").strip().lower()
    if method != "POST" or path == "/api/session/end":
        return None
    if r == "viewer":
        return "viewer accounts are read-only"
    if r == "editor" and path in ADMIN_ONLY_PATHS:
        return "admin role required for this action"
    return None


class RateLimiter:
    """Pure-stdlib sliding-window rate limiter keyed by (client_ip, bucket)."""

    LIMITS = {"auth": (10, 60.0), "write": (60, 60.0)}
    MAX_KEYS = 10_000

    def __init__(self, limits: dict[str, tuple[int, float]] | None = None):
        self._limits = dict(limits or self.LIMITS)
        self._hits: dict[tuple[str, str], list[float]] = {}
        self._lock = threading.Lock()
        self._ops = 0

    def allow(self, client: str, bucket: str, now: float | None = None) -> tuple[bool, float]:
        max_reqs, window = self._limits.get(bucket, (60, 60.0))
        ts = time.monotonic() if now is None else now
        cutoff = ts - window
        key = (client, bucket)
        with self._lock:
            self._ops += 1
            if self._ops % 256 == 0 or len(self._hits) > self.MAX_KEYS:
                max_win = max((w for _m, w in self._limits.values()), default=60.0)
                stale = [k for k, vals in self._hits.items()
                         if not vals or vals[-1] <= ts - max_win]
                for k in stale:
                    self._hits.pop(k, None)
                while len(self._hits) >= self.MAX_KEYS:
                    self._hits.pop(next(iter(self._hits)), None)
            recent = [t for t in self._hits.get(key, []) if t > cutoff]
            if len(recent) >= max_reqs:
                self._hits[key] = recent
                retry_after = max(1.0, window - (ts - recent[0]))
                return False, retry_after
            recent.append(ts)
            self._hits[key] = recent
            return True, 0.0


class CockpitHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def _host_ok(self) -> bool:
        if getattr(self.server, "deployment", "single") == "multi":
            return True
        raw_host = (self.headers.get("Host") or "").strip()
        if not raw_host:
            return False
        try:
            host = urlparse(f"//{raw_host}").hostname or ""
        except ValueError:
            return False
        return host in LOOPBACK

    def _cookie(self, wanted: str) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == wanted:
                return value
        return ""

    def _people(self) -> int:
        from ctx.accounts import AccountError, count
        try:
            return count(self.server.root)
        except AccountError:
            return 0

    def setup(self) -> None:
        if getattr(self.server, "tls", False) and isinstance(self.connection, ssl.SSLSocket):
            self.connection.settimeout(10.0)
            self.connection.do_handshake()
            self.connection.settimeout(None)
        super().setup()

    def _client_ip(self) -> str:
        peer = (self.client_address[0] if self.client_address else "unknown")
        trusted = getattr(self.server, "trusted_proxies", frozenset())
        if trusted and peer in trusted:
            xff = (self.headers.get("X-Forwarded-For") or "").strip()
            if xff:
                parts = [p.strip() for p in xff.split(",") if p.strip()]
                for ip in reversed(parts):
                    if ip not in trusted:
                        return ip
                return parts[0]
        return peer

    def _session_entry(self) -> tuple[str, str]:
        """Return ``(actor, account_name)`` for the current session cookie, or ``("", "")``."""
        token = self._cookie("stead_session")
        if not token:
            return "", ""
        now = time.monotonic()
        with self.server.sessions_lock:
            entry = self.server.sessions.get(token)
            if not entry:
                return "", ""
            if isinstance(entry, tuple):
                if len(entry) >= 3:
                    actor, expires, acct_name = entry[0], entry[1], entry[2]
                else:
                    actor, expires, acct_name = entry[0], entry[1], ""
                if now > expires:
                    self.server.sessions.pop(token, None)
                    return "", ""
                return str(actor), str(acct_name)
            return str(entry), ""

    def _session_actor(self) -> str:
        return self._session_entry()[0]

    def _session_role(self) -> str:
        _actor, acct_name = self._session_entry()
        if not acct_name:
            return "admin"
        from ctx.accounts import AccountError, role_for
        try:
            return role_for(self.server.root, acct_name)
        except AccountError:
            return "viewer"

    def _read_body(self, limit: int | None = None) -> bytes:
        ui = _ui()
        if limit is None:
            limit = ui.MAX_BODY
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ui.UiError("invalid Content-Length", 400) from exc
        if length < 0:
            raise ui.UiError("invalid Content-Length", 400)
        if length > limit:
            raise ui.UiError("request is too large", 413)
        return self.rfile.read(length) if length else b""

    def _access_ok(self) -> bool:
        if getattr(self.server, "deployment", "single") != "multi":
            return True
        if self._session_actor():
            return True
        if self._people() > 0:
            return False
        expected = getattr(self.server, "access_token", "") or ""
        presented = self.headers.get("X-Stead-Access", "") or self._cookie("stead_access")
        if not expected or not presented:
            return False
        return secrets.compare_digest(presented, expected)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _reject(self, status: int, message: str) -> None:
        self._send(status, _ui()._json({"error": message}), "application/json; charset=utf-8")

    def _query(self) -> dict[str, str]:
        parsed = urlparse(self.path)
        raw = parse_qs(parsed.query)
        return {key: values[0] for key, values in raw.items() if values}

    def _read_json(self) -> dict:
        ui = _ui()
        raw = self._read_body(ui.MAX_BODY)
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ui.UiError("expected a JSON object") from exc
        if not isinstance(payload, dict):
            raise ui.UiError("expected a JSON object")
        return payload

    def _handle(self, method: str) -> None:
        ui = _ui()
        if not self._host_ok():
            self._reject(403, "cockpit only answers on loopback")
            return
        parsed = urlparse(self.path)
        limiter = getattr(self.server, "rate_limiter", None)
        client_ip = self._client_ip()
        if limiter is not None and method == "POST":
            bucket = "auth" if parsed.path == "/api/session" else (
                "write" if getattr(self.server, "deployment", "single") == "multi" else "")
            if bucket:
                allowed, retry_after = limiter.allow(client_ip, bucket)
                if not allowed:
                    self.send_response(429)
                    body_429 = ui._json({"error": "rate limit exceeded; slow down and try again"})
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body_429)))
                    self.send_header("Retry-After", str(max(1, int(retry_after))))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body_429)
                    return
        if method == "POST" and parsed.path == "/hook":
            self._capture_hook()
            return
        if not self._access_ok():
            if method == "GET" and parsed.path == "/":
                self._send(200, _gate_page(self._people() > 0), "text/html; charset=utf-8")
                return
            if method == "POST" and parsed.path == "/api/session":
                self._open_session()
                return
            self._reject(401, "sign in required")
            return
        if (getattr(self.server, "deployment", "single") == "multi"
                and self._session_actor()):
            perm_err = check_permission(self._session_role(), method, parsed.path)
            if perm_err:
                self._reject(403, perm_err)
                return
        if method == "POST" and parsed.path == "/api/inbox/import":
            self._import_upload()
            return
        if method == "POST" and parsed.path == "/api/session/end":
            self._end_session()
            return
        if method == "GET" and parsed.path == "/api/task/stream":
            self._stream_task()
            return
        from ctx.actors import bind, unbind
        bound = bind(self._session_actor())
        dep_token = ui._SERVER_DEPLOYMENT.set(getattr(self.server, "deployment", "single"))
        try:
            token_ok = secrets.compare_digest(
                self.headers.get("X-Ctx-Token", ""), self.server.token)
            try:
                payload = self._read_json() if method == "POST" else None
            except ui.UiError as exc:
                self._reject(exc.status, str(exc))
                return
            status, body, content_type = ui.dispatch(
                self.server.root, method, parsed.path, self._query(), payload,
                token_ok=token_ok,
                port=self.server.server_address[1],
                session_actor=self._session_actor(),
                session_role=self._session_role(),
                tasks=getattr(self.server, "tasks", None),
                tls_enabled=bool(getattr(self.server, "tls", False)))
            if status == 200 and method == "POST":
                if parsed.path == "/api/settings" and payload and payload.get("rotate"):
                    try:
                        rotated = json.loads(body.decode("utf-8")).get("access_token")
                        if rotated:
                            self.server.access_token = rotated
                    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                        pass  # token rotation response already succeeded; ignore parse noise
                elif parsed.path in ("/api/account/reset", "/api/account/role") and payload and payload.get("name"):
                    self._revoke_account_sessions(str(payload.get("name") or ""))
            if parsed.path == "/" and status == 200:
                body = body.replace(b"__CTX_TOKEN__", self.server.token.encode("ascii"), 1)
            self._send(status, body, content_type)
        finally:
            ui._SERVER_DEPLOYMENT.reset(dep_token)
            unbind(bound)

    def _revoke_account_sessions(self, name: str) -> None:
        from ctx.accounts import AccountError, public_list
        wanted = name.strip().lower()
        try:
            actor = next((a["actor"] for a in public_list(self.server.root)
                          if a.get("name") == wanted), "")
        except AccountError:
            actor = ""
        if not actor:
            return
        with self.server.sessions_lock:
            stale = [tok for tok, entry in self.server.sessions.items()
                     if (entry[0] if isinstance(entry, tuple) else entry) == actor]
            for tok in stale:
                self.server.sessions.pop(tok, None)

    def _import_upload(self) -> None:
        """Accept one .eml/.ics/.md/.txt file and put it in the inbox."""
        ui = _ui()
        if not secrets.compare_digest(
                self.headers.get("X-Ctx-Token", ""), self.server.token):
            self._reject(403, "missing or invalid token")
            return
        try:
            raw = self._read_body(ui.MAX_BODY)
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            self._reject(400, "expected a file upload")
            return
        message = email.message_from_bytes(
            f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw,
            policy=email.policy.default)
        part = next((item for item in message.iter_parts() if item.get_filename()), None)
        if part is None:
            self._reject(400, "no file in the upload")
            return
        try:
            result = ui.import_inbox_upload(
                self.server.root, part.get_filename() or "",
                part.get_payload(decode=True) or b"")
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return
        self._send(200, ui._json(result), "application/json; charset=utf-8")

    def _end_session(self) -> None:
        """Forget this browser's session. Does nothing on this computer."""
        token = self._cookie("stead_session")
        if token:
            with self.server.sessions_lock:
                self.server.sessions.pop(token, None)
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie",
                         "stead_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
        self.send_header("Set-Cookie",
                         "stead_access=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _capture_hook(self) -> None:
        """Accept signed GitHub/GitLab/Stead webhooks; write inbox note + event log."""
        ui = _ui()
        from ctx.config import ConfigError, hook_token
        try:
            expected = hook_token(self.server.root)
        except ConfigError as exc:
            self._reject(500, str(exc))
            return
        if not expected:
            self._reject(404, "webhook is off")
            return
        try:
            raw = self._read_body(256 * 1024)
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return

        # Support Stead static header, GitLab token header, or GitHub HMAC-SHA256 signature.
        presented_stead = self.headers.get("X-Stead-Hook", "")
        presented_gitlab = self.headers.get("X-Gitlab-Token", "")
        presented_sig = self.headers.get("X-Hub-Signature-256", "")
        authed = False
        if presented_stead and secrets.compare_digest(presented_stead, expected):
            authed = True
        elif presented_gitlab and secrets.compare_digest(presented_gitlab, expected):
            authed = True
        elif presented_sig.startswith("sha256="):
            digest = "sha256=" + hmac.new(
                expected.encode("utf-8"), raw, hashlib.sha256
            ).hexdigest()
            if hmac.compare_digest(presented_sig.lower(), digest.lower()):
                authed = True
        if not authed:
            self._reject(401, "valid webhook token or signature required")
            return

        # Delivery-ID replay deduplication (bounded in-memory ring).
        delivery_id = (
            self.headers.get("X-GitHub-Delivery", "").strip()
            or self.headers.get("X-Gitlab-Event-UUID", "").strip()
        )
        if delivery_id:
            seen_lock = getattr(self.server, "_hook_seen_lock", None)
            if seen_lock is None:
                seen_lock = threading.Lock()
                self.server._hook_seen_lock = seen_lock
                self.server._hook_seen = {}
            with seen_lock:
                seen: dict[str, float] = self.server._hook_seen
                if delivery_id in seen:
                    self._send(200, ui._json({"ok": True, "duplicate": True, "delivery": delivery_id}),
                               "application/json; charset=utf-8")
                    return
                seen[delivery_id] = time.time()
                if len(seen) > 1024:
                    oldest = next(iter(seen))
                    seen.pop(oldest, None)

        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._reject(400, "invalid JSON")
            return
        if not isinstance(payload, dict):
            self._reject(400, "expected a JSON object")
            return

        gh_event = (self.headers.get("X-GitHub-Event") or "").strip().lower()
        gl_event = (self.headers.get("X-Gitlab-Event") or "").strip()
        if gh_event == "ping":
            self._send(200, ui._json({"ok": True, "pong": True}), "application/json; charset=utf-8")
            return

        title, body, event_kind, repo_name = _parse_webhook_payload(payload, gh_event, gl_event)
        try:
            result = ui.capture(self.server.root, title, body, source="a webhook")
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return
        if event_kind:
            from ctx import events as events_mod
            try:
                events_mod.record_event(
                    self.server.root,
                    event_kind,
                    target=result["name"],
                    repo=repo_name,
                    summary=title[:200],
                    visibility="private",
                )
            except OSError:
                pass  # best-effort event log; inbox note already captured
        self._send(
            200,
            ui._json({"ok": True, "name": result["name"], "event": event_kind or "capture"}),
            "application/json; charset=utf-8",
        )

    def _open_session(self) -> None:
        ui = _ui()
        try:
            raw = self._read_body(16 * 1024)
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return
        ctype = self.headers.get("Content-Type", "")
        fields = self._session_fields(raw, ctype)
        if self._people() > 0:
            from ctx.accounts import verify
            person = verify(self.server.root, fields.get("name") or "", fields.get("password") or "")
            if not person or not person.get("actor"):
                self._reject(401, "name or password is wrong")
                return
            session = secrets.token_urlsafe(24)
            now = time.monotonic()
            with self.server.sessions_lock:
                # Prune expired sessions and cap total sessions in memory.
                expired = [k for k, v in self.server.sessions.items()
                           if isinstance(v, tuple) and now > v[1]]
                for k in expired:
                    self.server.sessions.pop(k, None)
                if len(self.server.sessions) >= MAX_SESSIONS:
                    oldest = next(iter(self.server.sessions))
                    self.server.sessions.pop(oldest, None)
                self.server.sessions[session] = (
                    person["actor"], now + SESSION_TTL, person["name"]
                )
            secure_attr = "; Secure" if getattr(self.server, "tls", False) else ""
            cookie = f"stead_session={session}; HttpOnly; SameSite=Lax; Path=/{secure_attr}"
            self._send_session(cookie, ctype)
            return
        expected = getattr(self.server, "access_token", "") or ""
        token = fields.get("token") or ""
        if not expected or not token or not secrets.compare_digest(token, expected):
            self._reject(401, "access token required")
            return
        secure_attr = "; Secure" if getattr(self.server, "tls", False) else ""
        cookie = f"stead_access={expected}; HttpOnly; SameSite=Lax; Path=/{secure_attr}"
        self._send_session(cookie, ctype)

    def _session_fields(self, raw: bytes, ctype: str) -> dict:
        if "application/json" in ctype:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                return {}
            return payload if isinstance(payload, dict) else {}
        parsed = parse_qs(raw.decode("utf-8", errors="replace"))
        return {key: values[0] for key, values in parsed.items() if values}

    def _send_session(self, cookie: str, ctype: str) -> None:
        if "application/json" not in ctype:
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", cookie)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _stream_task(self) -> None:
        task_id = self._query().get("id", "")
        tasks = getattr(self.server, "tasks", None)
        if tasks is None or not task_id:
            self._reject(404, "task not found")
            return
        snap = tasks.get(task_id)
        if snap is None:
            self._reject(404, "task not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        self.end_headers()
        raw_last = (self.headers.get("Last-Event-ID") or self._query().get("last_event_id") or "").strip()
        try:
            last_version = max(0, int(raw_last)) if raw_last else 0
        except ValueError:
            last_version = 0
        try:
            while True:
                version, snap = tasks.wait_change(task_id, last_version, timeout=15.0)
                if snap is None:
                    break
                if version == last_version and snap.get("status") == "running":
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                last_version = version
                status = snap.get("status") or "running"
                event_name = "progress" if status == "running" else status
                payload = json.dumps(snap, ensure_ascii=False)
                chunk = f"id: {version}\nevent: {event_name}\ndata: {payload}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()
                if status != "running":
                    break
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            # Client disconnected from the SSE stream; exit cleanly.
            pass

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")


class CockpitServer(ThreadingHTTPServer):
    def __init__(self, root: Path, address: tuple[str, int], token: str):
        self.root = root
        self.token = token
        self.tls = False
        self.tasks = TaskRunner(root)
        super().__init__(address, CockpitHandler)


def make_server(root: Path, host: str | None = None, port: int | None = None,
                deploy: bool = False, tls_cert: str | None = None,
                tls_key: str | None = None) -> CockpitServer:
    from ctx.config import ConfigError, effective
    try:
        cfg = effective(root, deploy=deploy)
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    bind = host or cfg["bind"]
    listen_port = port if port is not None else cfg["port"]
    if cfg["deployment"] == "single" and bind not in LOOPBACK:
        raise SystemExit(
            f"single-user mode only binds to loopback ({', '.join(LOOPBACK)}). "
            "Choose Shared server and run with --deploy, or use Docker.")
    from ctx.accounts import count
    if cfg["deployment"] == "multi" and not cfg["access_token"] and count(root) < 1:
        raise SystemExit(
            "multi-user mode needs a person account, or an access token until "
            "the first account exists")
    cert_path = (tls_cert or os.environ.get("STEAD_TLS_CERT") or "").strip()
    key_path = (tls_key or os.environ.get("STEAD_TLS_KEY") or "").strip()
    if bool(cert_path) != bool(key_path):
        raise SystemExit("TLS requires both --tls-cert and --tls-key (or STEAD_TLS_CERT and STEAD_TLS_KEY)")
    _ui().ensure_index(root)
    try:
        httpd = _ui().CockpitServer(root, (bind, listen_port), secrets.token_urlsafe(24))
    except OSError as exc:
        # Windows can report access denied for a port held with an exclusive bind.
        if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) not in (10013, 10048):
            raise
        raise SystemExit(
            f"Stead could not listen on {bind}:{listen_port}: the port is in use or unavailable. "
            "Run the same command with a different --port value.") from None
    if cert_path and key_path:
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
            # Defer TLS handshake to worker threads (CockpitHandler.setup) so one
            # slow/stalled client cannot block accept() for new visitors.
            httpd.socket = ctx.wrap_socket(
                httpd.socket, server_side=True, do_handshake_on_connect=False)
            httpd.tls = True
        except (ssl.SSLError, OSError) as exc:
            httpd.server_close()
            raise SystemExit(f"could not enable TLS: {exc}") from exc
    httpd.deployment = cfg["deployment"]
    httpd.access_token = cfg["access_token"]
    httpd.sessions = {}
    httpd.sessions_lock = threading.Lock()
    httpd.rate_limiter = RateLimiter()
    raw_proxies = os.environ.get("STEAD_TRUSTED_PROXIES", "")
    httpd.trusted_proxies = frozenset(p.strip() for p in raw_proxies.split(",") if p.strip())
    httpd.tasks = TaskRunner(root)
    return httpd


def _parse_webhook_payload(payload: dict, gh_event: str, gl_event: str) -> tuple[str, str, str, str]:
    """Extract ``(title, body, event_kind, repo_name)`` from Stead, GitHub, or GitLab webhooks."""
    if gh_event:
        repo = (payload.get("repository") or {}).get("full_name") or ""
        action = str(payload.get("action") or "").strip()
        if gh_event == "issues" and isinstance(payload.get("issue"), dict):
            iss = payload["issue"]
            num = iss.get("number") or ""
            ititle = str(iss.get("title") or f"Issue #{num}").strip()
            url = str(iss.get("html_url") or "")
            labels = [str(lb.get("name") or "") for lb in (iss.get("labels") or []) if isinstance(lb, dict)]
            title = f"[GitHub {repo}] Issue #{num} ({action or 'event'}): {ititle}"[:180]
            lines = [f"Event: `issues.{action}`", f"Repo: `{repo}`", f"URL: {url}"]
            if labels:
                lines.append("Labels: " + ", ".join(labels))
            if iss.get("body"):
                lines += ["", str(iss["body"])[:2000]]
            return title, "\n".join(lines), "webhook_issue", repo
        if gh_event in ("pull_request", "pull_request_review_comment") and isinstance(payload.get("pull_request"), dict):
            pr = payload["pull_request"]
            num = pr.get("number") or ""
            ptitle = str(pr.get("title") or f"PR #{num}").strip()
            url = str((payload.get("comment") or {}).get("html_url") or pr.get("html_url") or "")
            title = f"[GitHub {repo}] PR #{num} ({gh_event} {action}): {ptitle}"[:180]
            lines = [f"Event: `{gh_event}.{action}`", f"Repo: `{repo}`", f"URL: {url}"]
            cbody = (payload.get("comment") or {}).get("body") or ""
            if cbody:
                lines += ["", str(cbody)[:2000]]
            return title, "\n".join(lines), "webhook_pr", repo
        if gh_event == "check_suite" and isinstance(payload.get("check_suite"), dict):
            cs = payload["check_suite"]
            concl = str(cs.get("conclusion") or cs.get("status") or "")
            branch = str(cs.get("head_branch") or "")
            title = f"[GitHub {repo}] CI {concl} on {branch}"[:180]
            return title, f"Event: `check_suite.{action}`\nBranch: `{branch}`\nConclusion: `{concl}`", "webhook_ci", repo
        return f"[GitHub {repo}] {gh_event} {action}".strip()[:180], json.dumps(payload, indent=2)[:2000], f"webhook_{gh_event}", repo

    if gl_event:
        proj = (payload.get("project") or {}).get("path_with_namespace") or ""
        attrs = payload.get("object_attributes") if isinstance(payload.get("object_attributes"), dict) else {}
        iid = attrs.get("iid") or ""
        atitle = str(attrs.get("title") or attrs.get("status") or gl_event).strip()
        url = str(attrs.get("url") or "")
        title = f"[GitLab {proj}] {gl_event} #{iid}: {atitle}"[:180]
        body = f"Event: `{gl_event}`\nProject: `{proj}`\nURL: {url}\n\n{str(attrs.get('description') or attrs.get('note') or '')[:2000]}".strip()
        return title, body, "webhook_gitlab", proj

    return str(payload.get("title") or ""), str(payload.get("body") or ""), "", ""


def serve(root: Path, host: str | None = None, port: int | None = None,
          open_browser: bool = True, deploy: bool = False,
          tls_cert: str | None = None, tls_key: str | None = None) -> int:
    httpd = _ui().make_server(root, host, port, deploy=deploy,
                              tls_cert=tls_cert, tls_key=tls_key)
    bound_host, bound_port = httpd.server_address[:2]
    shown = "127.0.0.1" if bound_host in ("0.0.0.0", "::") else bound_host
    scheme = "https" if httpd.tls else "http"
    url = f"{scheme}://{shown}:{bound_port}/"
    print(f"Stead\n  {url}")
    if httpd.deployment == "multi":
        print("  shared server · sign in required · markdown is the source of truth · Ctrl+C to stop")
    else:
        print("  this computer · loopback only · markdown is the source of truth · Ctrl+C to stop")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0
