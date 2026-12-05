"""HTTP transport, auth, TLS, rate limiting, and session handling for the cockpit.

Separated from ``ctx/ui.py`` so security-sensitive transport code can be audited
independently from snapshot serialization and mutation handlers.
"""

from __future__ import annotations

import email.policy
import errno
import hashlib
import hmac
import importlib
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

from ctx import sessions as session_store
from ctx.tasks import TaskRunner

LOOPBACK = ("127.0.0.1", "localhost", "::1")
SESSION_TTL = session_store.SESSION_TTL
MAX_SESSIONS = session_store.MAX_SESSIONS
MAX_CONCURRENT_REQUESTS = 128
SOCKET_TIMEOUT = 30.0
_NON_HTML_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"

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
    return importlib.import_module("ctx.ui")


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


def _apply_html_csp(body: bytes) -> tuple[bytes, str]:
    """Attach a per-response cryptographic nonce to inline <style>/<script> tags."""
    nonce = secrets.token_urlsafe(16)
    nonce_bytes = nonce.encode("ascii")
    out = body.replace(b"<style>", b'<style nonce="' + nonce_bytes + b'">', 1)
    out = out.replace(b"<script>", b'<script nonce="' + nonce_bytes + b'">', 1)
    csp = (
        f"default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        f"style-src-elem 'self' 'nonce-{nonce}'; "
        f"style-src-attr 'unsafe-inline'; "
        f"img-src 'self' data:; "
        f"frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    )
    return out, csp


ADMIN_ONLY_PATHS = frozenset({
    "/api/account",
    "/api/account/reset",
    "/api/account/role",
    "/api/account/delete",
    "/api/account/disable",
    "/api/account/repos",
    "/api/account/sessions/revoke",
    "/api/audit",
    "/api/actor",
    "/api/actor/use",
    "/api/settings",
    "/api/settings/ui",
    "/api/settings/theme",
    "/api/settings/onboarding",
    "/api/demo/seed",
    "/api/demo/clear",
    "/api/workspace/default",
    "/api/wiki/auto",
    "/api/wiki/enrich",
    "/api/wiki/import",
    "/api/onboard/probe",
    "/api/notify/config",
    "/api/notify/test",
    "/api/embeddings/config",
    "/api/embeddings/index",
    "/api/tracker/comment",
    "/api/hooks/install",
    "/api/hook",
    "/api/model",
    "/api/model/add",
    "/api/model/bench",
    "/api/model/role",
    "/api/model/remove",
    "/api/model/test",
    "/api/model/list",
    "/api/factory/defaults",
    "/api/factory/new",
    "/api/factory/delete",
    "/api/factory/stop",
    "/api/factory/start",
    "/api/factory/watch",
    "/api/factory/publish",
    "/api/factory/merge",
    "/api/factory/comment",
    "/api/contribution/file",
    "/api/prompt/promote",
    "/api/eval/judge",
    "/api/eval/replay",
    "/api/spec/draft",
    "/api/spec/draft-all",
    "/api/spec/approve",
    "/api/spec/reject",
    "/api/spec/split",
    "/api/spec/acceptance",
    "/api/build",
    "/api/build/steer",
    "/api/build/lock/remove",
    "/api/review",
    "/api/test-quality",
    "/api/review/address",
    "/api/address",
    "/api/review-note/add",
    "/api/review-note/clear",
    "/api/repair",
    "/api/repo/detect-checks",
    "/api/improve/accept",
    "/api/improve/reject",
    "/api/improve/edit",
    "/api/slop/rules/add",
    "/api/slop/rules/remove",
    "/api/slop/check",
    "/api/task/cancel",
    "/api/context/publish",
    "/api/context/compact",
    "/api/context/mount",
    "/api/context/unmount",
    "/api/context/bench",
    "/api/schedule",
    "/api/gc",
    "/api/backup",
    "/api/restore",
    "/api/init",
    "/api/upgrade",
    "/api/doctor/fix",
    "/api/sync",
    "/api/sync/context",
    "/api/sync/tracker",
    "/api/mcp/check",
    "/api/mcp/export",
    "/api/acp/check",
    "/api/stack",
    "/api/chatops",
    "/api/chatops/status",
    "/api/chatops/config",
    "/api/otel",
    "/api/otel/config",
})

ADMIN_ONLY_GET_PATHS = frozenset({
    "/api/audit",
    "/api/otel",
    "/api/chatops/status",
})


def check_permission(role: str, method: str, path: str) -> str | None:
    """Return an error message if ``role`` may not perform ``method`` on ``path``."""
    r = (role or "admin").strip().lower()
    if path in ADMIN_ONLY_GET_PATHS and r != "admin":
        return "admin role required for this action"
    if method != "POST" or path in ("/api/session/end", "/api/account/password"):
        return None
    if r == "viewer":
        return "viewer accounts are read-only"
    if r == "editor" and path in ADMIN_ONLY_PATHS:
        return "admin role required for this action"
    return None


class RateLimiter:
    """Pure-stdlib sliding-window rate limiter keyed by (client_key, bucket)."""

    LIMITS = {"auth": (10, 60.0), "write": (60, 60.0), "read": (300, 60.0)}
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


def _parse_host(raw: str) -> tuple[str, str]:
    """Return ``(hostname_lower, netloc_lower)`` for a Host header or URL."""
    raw = (raw or "").strip()
    if not raw:
        return "", ""
    try:
        parsed = urlparse(raw if "://" in raw else f"//{raw}")
    except ValueError:
        return "", ""
    host = (parsed.hostname or "").lower()
    netloc = (parsed.netloc or "").lower()
    return host, netloc


class CockpitHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def _peer_ip(self) -> str:
        return self.client_address[0] if self.client_address else "unknown"

    def _from_trusted_proxy(self) -> bool:
        trusted = getattr(self.server, "trusted_proxies", frozenset())
        return bool(trusted and self._peer_ip() in trusted)

    def _is_https(self) -> bool:
        if getattr(self.server, "tls", False):
            return True
        if self._from_trusted_proxy():
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            return proto == "https"
        return False

    def _host_ok(self, *, allow_loopback: bool = False) -> bool:
        raw_host = (self.headers.get("Host") or "").strip()
        host, _netloc = _parse_host(raw_host)
        if not host:
            return False
        if allow_loopback and host in LOOPBACK:
            return True
        if getattr(self.server, "deployment", "single") == "multi":
            allowed = getattr(self.server, "allowed_hosts", frozenset())
            if allowed:
                return host in allowed
            return True
        return host in LOOPBACK

    def _origin_ok(self) -> bool:
        """Verify ``Origin`` or ``Referer`` host matches request ``Host`` when present."""
        raw_host = (self.headers.get("Host") or "").strip()
        req_host, req_netloc = _parse_host(raw_host)
        allowed = getattr(self.server, "allowed_hosts", frozenset())

        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            if origin.lower() == "null":
                return False
            o_host, o_netloc = _parse_host(origin)
            if not o_host:
                return False
            if o_netloc == req_netloc or o_host == req_host:
                return True
            if allowed and o_host in allowed:
                return True
            return False

        referer = (self.headers.get("Referer") or "").strip()
        if referer:
            r_host, r_netloc = _parse_host(referer)
            if not r_host:
                return False
            if r_netloc == req_netloc or r_host == req_host:
                return True
            if allowed and r_host in allowed:
                return True
            return False

        return True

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
        if getattr(self.server, "tls", False) and isinstance(self.request, ssl.SSLSocket):
            self.request.settimeout(10.0)
            self.request.do_handshake()
        super().setup()
        timeout = getattr(self.server, "socket_timeout", SOCKET_TIMEOUT)
        if timeout and self.connection is not None:
            self.connection.settimeout(timeout)

    def _client_ip(self) -> str:
        peer = self._peer_ip()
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

    def _session_info(self) -> dict | None:
        """Resolve and cache the current authenticated session for this request."""
        cached = getattr(self, "_cached_session", _UNSET)
        if cached is not _UNSET:
            return cached

        info: dict | None = None
        token = self._cookie("stead_session")
        if token:
            info = session_store.validate_session(
                self.server.root, token, ttl=SESSION_TTL,
            )
            if info is None:
                # Backward-compatible fallback for tests mutating server.sessions directly.
                now = time.monotonic()
                sessions_map = getattr(self.server, "sessions", None)
                sessions_lock = getattr(self.server, "sessions_lock", None)
                if sessions_map is not None and sessions_lock is not None:
                    with sessions_lock:
                        entry = sessions_map.get(token)
                        if entry:
                            if isinstance(entry, tuple):
                                actor = str(entry[0])
                                expires = float(entry[1])
                                acct_name = str(entry[2]) if len(entry) >= 3 else ""
                                csrf_tok = str(entry[3]) if len(entry) >= 4 else self.server.token
                                if now > expires:
                                    sessions_map.pop(token, None)
                                else:
                                    info = {
                                        "account_name": acct_name,
                                        "actor": actor,
                                        "csrf_token": csrf_tok,
                                    }
                            else:
                                info = {
                                    "account_name": "",
                                    "actor": str(entry),
                                    "csrf_token": self.server.token,
                                }

        if (info is None
                and getattr(self.server, "deployment", "single") == "multi"
                and self._from_trusted_proxy()):
            sso_hdr = getattr(self.server, "sso_header", "") or ""
            if sso_hdr:
                remote_user = (self.headers.get(sso_hdr) or "").strip()
                if remote_user:
                    from ctx.accounts import AccountError, find_active
                    try:
                        acct = find_active(self.server.root, remote_user)
                    except AccountError:
                        acct = None
                    if acct and acct.get("actor"):
                        derived_csrf = hmac.new(
                            self.server.token.encode("utf-8"),
                            f"sso:{acct['name']}".encode(),
                            hashlib.sha256,
                        ).hexdigest()[:32]
                        info = {
                            "account_name": acct["name"],
                            "actor": acct["actor"],
                            "csrf_token": derived_csrf,
                            "sso": True,
                        }

        self._cached_session = info
        return info

    def _session_entry(self) -> tuple[str, str]:
        """Return ``(actor, account_name)`` for the current session, or ``("", "")``."""
        info = self._session_info()
        if not info:
            return "", ""
        return str(info.get("actor") or ""), str(info.get("account_name") or "")

    def _session_actor(self) -> str:
        return self._session_entry()[0]

    def _session_account(self) -> str:
        return self._session_entry()[1]

    def _session_role(self) -> str:
        _actor, acct_name = self._session_entry()
        if not acct_name:
            return "admin"
        from ctx.accounts import AccountError, role_for
        try:
            return role_for(self.server.root, acct_name)
        except AccountError:
            return "viewer"

    def _expected_csrf(self) -> str:
        info = self._session_info()
        if info and info.get("csrf_token"):
            return str(info["csrf_token"])
        return self.server.token

    def _csrf_ok(self) -> bool:
        presented = self.headers.get("X-Ctx-Token", "")
        expected = self._expected_csrf()
        return bool(presented and expected and secrets.compare_digest(presented, expected))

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

    def _should_keep_alive(self, *, force_close: bool = False) -> bool:
        if force_close:
            return False
        conn_hdr = (self.headers.get("Connection") or "").lower()
        if "close" in conn_hdr:
            return False
        if self.request_version >= "HTTP/1.1":
            return True
        return "keep-alive" in conn_hdr

    def _send_security_headers(self, *, csp: str | None = None, is_sse: bool = False) -> None:
        self.send_header("Cache-Control", "no-cache" if is_sse else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", csp or _NON_HTML_CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        if self._is_https():
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        csp: str | None = None,
        extra_headers: list[tuple[str, str]] | None = None,
        force_close: bool = False,
    ) -> None:
        keep_alive = self._should_keep_alive(force_close=force_close)
        self.close_connection = not keep_alive
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers(csp=csp)
        for key, val in (extra_headers or ()):
            self.send_header(key, val)
        if keep_alive:
            timeout = int(getattr(self.server, "socket_timeout", SOCKET_TIMEOUT) or SOCKET_TIMEOUT)
            self.send_header("Connection", "keep-alive")
            self.send_header("Keep-Alive", f"timeout={timeout}")
        else:
            self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _reject(self, status: int, message: str, *, force_close: bool = False) -> None:
        self._send(
            status,
            _ui()._json({"error": message}),
            "application/json; charset=utf-8",
            force_close=force_close,
        )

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
        self._cached_session = _UNSET
        parsed = urlparse(self.path)

        # Unauthenticated liveness probe for Docker HEALTHCHECK and load balancers.
        if method == "GET" and parsed.path == "/healthz":
            if not self._host_ok(allow_loopback=True):
                self._reject(403, "host not allowed", force_close=True)
                return
            from ctx import __version__
            self._send(
                200,
                ui._json({
                    "ok": True,
                    "version": __version__,
                    "deployment": getattr(self.server, "deployment", "single"),
                }),
                "application/json; charset=utf-8",
            )
            return

        if not self._host_ok():
            msg = ("host not allowed" if getattr(self.server, "deployment", "single") == "multi"
                   else "cockpit only answers on loopback")
            self._reject(403, msg, force_close=True)
            return

        if method == "POST" and parsed.path == "/hook":
            self._capture_hook()
            return

        if method == "POST" and not self._origin_ok():
            self._reject(403, "cross-origin request blocked", force_close=True)
            return

        limiter = getattr(self.server, "rate_limiter", None)
        client_ip = self._client_ip()
        is_multi = getattr(self.server, "deployment", "single") == "multi"
        bucket = ""
        if method == "POST":
            bucket = "auth" if parsed.path == "/api/session" else ("write" if is_multi else "")
        elif method == "GET" and is_multi:
            bucket = "read"
        if limiter is not None and bucket:
            allowed, retry_after = limiter.allow(client_ip, bucket)
            if not allowed:
                self._send(
                    429,
                    ui._json({"error": "rate limit exceeded; slow down and try again"}),
                    "application/json; charset=utf-8",
                    extra_headers=[("Retry-After", str(max(1, int(retry_after))))],
                    force_close=True,
                )
                return

        if not self._access_ok():
            if method == "GET" and parsed.path == "/":
                gate_body, gate_csp = _apply_html_csp(_gate_page(self._people() > 0))
                self._send(200, gate_body, "text/html; charset=utf-8", csp=gate_csp)
                return
            if method == "POST" and parsed.path == "/api/session":
                self._open_session()
                return
            self._reject(401, "sign in required", force_close=(method == "POST"))
            return

        # Per-account sliding-window rate limit for authenticated multi-user traffic.
        acct_name = self._session_account()
        if limiter is not None and is_multi and acct_name and bucket in ("read", "write"):
            allowed, retry_after = limiter.allow(f"acct:{acct_name}", bucket)
            if not allowed:
                self._send(
                    429,
                    ui._json({"error": "account rate limit exceeded; slow down and try again"}),
                    "application/json; charset=utf-8",
                    extra_headers=[("Retry-After", str(max(1, int(retry_after))))],
                    force_close=True,
                )
                return

        if is_multi and self._session_actor():
            perm_err = check_permission(self._session_role(), method, parsed.path)
            if perm_err:
                if method == "POST":
                    self._record_audit(method, parsed.path, 403)
                self._reject(403, perm_err, force_close=(method == "POST"))
                return

        if method == "POST" and parsed.path == "/api/inbox/import":
            self._import_upload()
            return
        if method == "POST" and parsed.path == "/api/restore/upload":
            self._restore_upload()
            return
        if method == "POST" and parsed.path == "/api/session/end":
            self._end_session()
            return
        if method == "GET" and parsed.path == "/api/task/stream":
            self._stream_task()
            return

        allowed_repos: set[str] | None = None
        if is_multi and acct_name:
            from ctx.accounts import AccountError, allowed_repos_for
            try:
                allowed_repos = allowed_repos_for(self.server.root, acct_name)
            except AccountError:
                allowed_repos = None

        from ctx.actors import bind, unbind
        bound = bind(self._session_actor())
        dep_token = ui._SERVER_DEPLOYMENT.set(getattr(self.server, "deployment", "single"))
        try:
            token_ok = self._csrf_ok()
            raw_body: bytes | None = None
            try:
                if method == "POST":
                    raw_body = self._read_body(ui.MAX_BODY)
                    if not raw_body:
                        payload = {}
                    else:
                        try:
                            parsed_payload = json.loads(raw_body.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                            raise ui.UiError("expected a JSON object") from exc
                        if not isinstance(parsed_payload, dict):
                            raise ui.UiError("expected a JSON object")
                        payload = parsed_payload
                else:
                    payload = None
            except ui.UiError as exc:
                self._reject(exc.status, str(exc), force_close=True)
                return
            status, body, content_type = ui.dispatch(
                self.server.root, method, parsed.path, self._query(), payload,
                token_ok=token_ok,
                port=self.server.server_address[1],
                session_actor=self._session_actor(),
                session_role=self._session_role(),
                session_account=acct_name,
                allowed_repos=allowed_repos,
                tasks=getattr(self.server, "tasks", None),
                tls_enabled=self._is_https(),
                headers=dict(self.headers.items()),
                raw_body=raw_body)
            if is_multi and method == "POST":
                self._record_audit(method, parsed.path, status, payload=payload)
            if status == 200 and method == "POST":
                if parsed.path == "/api/settings" and payload and payload.get("rotate"):
                    try:
                        rotated = json.loads(body.decode("utf-8")).get("access_token")
                        if rotated:
                            self.server.access_token = rotated
                    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                        pass  # token rotation response already succeeded; ignore parse noise
                elif parsed.path in ("/api/account/reset", "/api/account/role", "/api/account/delete") and payload and payload.get("name"):
                    self._revoke_account_sessions(str(payload.get("name") or ""))
                elif parsed.path == "/api/account/disable" and payload and payload.get("name") and payload.get("disabled"):
                    self._revoke_account_sessions(str(payload.get("name") or ""))
                elif parsed.path == "/api/account/password":
                    acct = self._session_account()
                    if acct:
                        self._revoke_account_sessions(acct, keep_token=self._cookie("stead_session"))
                elif parsed.path == "/api/account/sessions/revoke" and payload:
                    if payload.get("all"):
                        self._clear_mem_sessions()
                    elif payload.get("name"):
                        self._clear_mem_sessions(account_name=str(payload.get("name") or ""))
                elif parsed.path == "/api/workspace/open" and not is_multi:
                    try:
                        switched = json.loads(body.decode("utf-8")).get("root")
                        if switched:
                            self.server.switch_root(Path(switched))
                    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, OSError):
                        pass  # switch response already succeeded; ignore parse noise
            csp = None
            if parsed.path == "/" and status == 200:
                body = body.replace(b"__CTX_TOKEN__", self._expected_csrf().encode("ascii"), 1)
                body, csp = _apply_html_csp(body)
            self._send(status, body, content_type, csp=csp)
        finally:
            ui._SERVER_DEPLOYMENT.reset(dep_token)
            unbind(bound)

    def _record_audit(self, method: str, path: str, status: int, *,
                      payload: dict | None = None, target: str = "",
                      account: str | None = None, actor: str | None = None,
                      role: str | None = None) -> None:
        from ctx.audit import record_audit
        try:
            record_audit(
                self.server.root,
                account=self._session_account() if account is None else account,
                actor=self._session_actor() if actor is None else actor,
                role=self._session_role() if role is None else role,
                client_ip=self._client_ip(),
                method=method,
                path=path,
                status=status,
                target=target,
                payload=payload,
            )
        except OSError:
            pass  # audit log is best-effort; do not break an already-completed request

    def _clear_mem_sessions(self, *, account_name: str = "") -> None:
        sessions_map = getattr(self.server, "sessions", None)
        sessions_lock = getattr(self.server, "sessions_lock", None)
        if sessions_map is None or sessions_lock is None:
            return
        wanted = account_name.strip().lower()
        with sessions_lock:
            if not wanted:
                sessions_map.clear()
                return
            stale = [
                tok for tok, entry in sessions_map.items()
                if isinstance(entry, tuple) and len(entry) >= 3 and str(entry[2]).lower() == wanted
            ]
            for tok in stale:
                sessions_map.pop(tok, None)

    def _revoke_account_sessions(self, name: str, *, keep_token: str = "") -> None:
        wanted = name.strip().lower()
        if not wanted:
            return
        session_store.revoke_account_sessions(
            self.server.root, wanted, keep_token=keep_token,
        )
        sessions_map = getattr(self.server, "sessions", None)
        sessions_lock = getattr(self.server, "sessions_lock", None)
        if sessions_map is not None and sessions_lock is not None:
            with sessions_lock:
                stale = [
                    tok for tok, entry in sessions_map.items()
                    if tok != keep_token
                    and isinstance(entry, tuple) and len(entry) >= 3
                    and str(entry[2]).lower() == wanted
                ]
                for tok in stale:
                    sessions_map.pop(tok, None)

    def _import_upload(self) -> None:
        """Accept one .eml/.ics/.md/.txt file and put it in the inbox."""
        ui = _ui()
        if not self._csrf_ok():
            self._reject(403, "missing or invalid token", force_close=True)
            return
        try:
            raw = self._read_body(ui.MAX_BODY)
        except ui.UiError as exc:
            self._reject(exc.status, str(exc), force_close=True)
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

    def _restore_upload(self) -> None:
        """Restore an uploaded Stead backup .zip archive into the active workspace (local mode only)."""
        ui = _ui()
        if getattr(self.server, "deployment", "single") == "multi" or ui.shared_server(self.server.root):
            self._reject(403, "backup archive upload restore is only available in local mode", force_close=True)
            return
        if not self._csrf_ok():
            self._reject(403, "missing or invalid token", force_close=True)
            return
        try:
            raw = self._read_body(ui.MAX_BACKUP_UPLOAD)
        except ui.UiError as exc:
            self._reject(exc.status, str(exc), force_close=True)
            return
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            self._reject(400, "expected a multipart file upload")
            return
        message = email.message_from_bytes(
            f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw,
            policy=email.policy.default)
        file_part = None
        fields: dict[str, str] = {}
        for item in message.iter_parts():
            if item.get_filename():
                file_part = item
            else:
                name = item.get_param("name", header="content-disposition")
                if name:
                    val = item.get_payload(decode=True)
                    fields[str(name)] = (val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val or "")).strip()
        if file_part is None:
            self._reject(400, "no backup archive file in the upload")
            return
        def _truthy(key: str) -> bool:
            return fields.get(key, "").lower() in ("1", "true", "yes", "on")
        try:
            result = ui.restore_backup_upload(
                self.server.root,
                file_part.get_filename() or "",
                file_part.get_payload(decode=True) or b"",
                force=_truthy("force"),
                passphrase_env=fields.get("passphrase_env") or "STEAD_BACKUP_PASSPHRASE",
                include_private_config=_truthy("include_private_config"),
                save_default=_truthy("save_default"),
            )
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return
        self._send(200, ui._json(result), "application/json; charset=utf-8")

    def _end_session(self) -> None:
        """Forget this browser's session. Does nothing on this computer."""
        token = self._cookie("stead_session")
        if token:
            session_store.revoke_session(self.server.root, token)
            sessions_map = getattr(self.server, "sessions", None)
            sessions_lock = getattr(self.server, "sessions_lock", None)
            if sessions_map is not None and sessions_lock is not None:
                with sessions_lock:
                    sessions_map.pop(token, None)
        secure_attr = "; Secure" if self._is_https() else ""
        self._send(
            200,
            b'{"ok": true}',
            "application/json; charset=utf-8",
            extra_headers=[
                ("Set-Cookie", f"stead_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0{secure_attr}"),
                ("Set-Cookie", f"stead_access=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0{secure_attr}"),
            ],
        )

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
            self._reject(exc.status, str(exc), force_close=True)
            return

        # Support Stead static header, GitLab token header, GitHub HMAC-SHA256, or Linear HMAC-SHA256.
        presented_stead = self.headers.get("X-Stead-Hook", "")
        presented_gitlab = self.headers.get("X-Gitlab-Token", "")
        presented_sig = self.headers.get("X-Hub-Signature-256", "")
        presented_linear_sig = self.headers.get("Linear-Signature", "")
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
        elif presented_linear_sig:
            from ctx import tracker
            if tracker.verify_linear_signature(raw, presented_linear_sig, expected):
                authed = True
        if not authed:
            self._reject(401, "valid webhook token or signature required")
            return

        # Delivery-ID replay deduplication (bounded in-memory ring).
        delivery_id = (
            self.headers.get("X-GitHub-Delivery", "").strip()
            or self.headers.get("X-Gitlab-Event-UUID", "").strip()
            or self.headers.get("Linear-Delivery", "").strip()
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

        title, body, event_kind, repo_name = _parse_webhook_payload(
            payload, gh_event, gl_event, is_linear=bool(presented_linear_sig),
        )
        try:
            result = ui.capture(self.server.root, title, body, source="a webhook")
        except ui.UiError as exc:
            self._reject(exc.status, str(exc))
            return
        tracker_res: dict | None = None
        tracker_kind = _detect_tracker_webhook_kind(payload, is_linear=bool(presented_linear_sig))
        if tracker_kind:
            from ctx import tracker
            try:
                tracker_res = tracker.ingest_tracker_webhook(self.server.root, tracker_kind, payload)
            except tracker.TrackerError as exc:
                tracker_res = {"ok": False, "tracker": tracker_kind, "error": str(exc)}
        if event_kind:
            from ctx import events as events_mod
            try:
                events_mod.record_event(
                    self.server.root,
                    event_kind,
                    target=result["name"],
                    repo=(tracker_res.get("repo") if isinstance(tracker_res, dict) and tracker_res.get("repo") else repo_name),
                    summary=title[:200],
                    visibility="private",
                )
            except OSError:
                pass  # best-effort event log; inbox note already captured
        resp_body: dict = {"ok": True, "name": result["name"], "event": event_kind or "capture"}
        if tracker_res is not None:
            resp_body["tracker"] = tracker_res
        self._send(
            200,
            ui._json(resp_body),
            "application/json; charset=utf-8",
        )

    def _open_session(self) -> None:
        ui = _ui()
        try:
            raw = self._read_body(16 * 1024)
        except ui.UiError as exc:
            self._reject(exc.status, str(exc), force_close=True)
            return
        ctype = self.headers.get("Content-Type", "")
        fields = self._session_fields(raw, ctype)
        secure_attr = "; Secure" if self._is_https() else ""
        if self._people() > 0:
            from ctx.accounts import verify
            person = verify(self.server.root, fields.get("name") or "", fields.get("password") or "")
            if not person or not person.get("actor"):
                self._record_audit("POST", "/api/session", 401, target=str(fields.get("name") or ""),
                                   account=str(fields.get("name") or ""), actor="", role="")
                self._reject(401, "name or password is wrong")
                return
            created = session_store.create_session(
                self.server.root, person["name"], person["actor"], ttl=SESSION_TTL,
            )
            self._record_audit("POST", "/api/session", 200, target=person["name"],
                               account=person["name"], actor=person["actor"], role=person.get("role", ""))
            cookie = (
                f"stead_session={created['token']}; HttpOnly; SameSite=Strict; "
                f"Path=/; Max-Age={SESSION_TTL}{secure_attr}"
            )
            self._send_session(cookie, ctype, csrf_token=created["csrf_token"])
            return
        expected = getattr(self.server, "access_token", "") or ""
        token = fields.get("token") or ""
        if not expected or not token or not secrets.compare_digest(token, expected):
            self._reject(401, "access token required")
            return
        cookie = (
            f"stead_access={expected}; HttpOnly; SameSite=Strict; "
            f"Path=/; Max-Age={SESSION_TTL}{secure_attr}"
        )
        self._send_session(cookie, ctype, csrf_token=self.server.token)

    def _session_fields(self, raw: bytes, ctype: str) -> dict:
        if "application/json" in ctype:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                return {}
            return payload if isinstance(payload, dict) else {}
        parsed = parse_qs(raw.decode("utf-8", errors="replace"))
        return {key: values[0] for key, values in parsed.items() if values}

    def _send_session(self, cookie: str, ctype: str, *, csrf_token: str = "") -> None:
        if "application/json" not in ctype:
            self._send(
                303,
                b"",
                "text/plain; charset=utf-8",
                extra_headers=[("Location", "/"), ("Set-Cookie", cookie)],
            )
            return
        payload: dict = {"ok": True}
        if csrf_token:
            payload["csrf_token"] = csrf_token
        self._send(
            200,
            _ui()._json(payload),
            "application/json; charset=utf-8",
            extra_headers=[("Set-Cookie", cookie)],
        )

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
        self.close_connection = True
        if self.connection is not None:
            self.connection.settimeout(None)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("X-Accel-Buffering", "no")
        self._send_security_headers(is_sse=True)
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
                chunk = f"id: {version}\nevent: {event_name}\ndata: {payload}\n\n".encode()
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


_UNSET = object()


class CockpitServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, root: Path, address: tuple[str, int], token: str,
                 *, max_concurrent: int = MAX_CONCURRENT_REQUESTS,
                 socket_timeout: float = SOCKET_TIMEOUT):
        self.root = root
        self.token = token
        self.tls = False
        self.deployment = "single"
        self.access_token = ""
        self.sessions: dict = {}
        self.sessions_lock = threading.Lock()
        self.rate_limiter = RateLimiter()
        self.trusted_proxies: frozenset[str] = frozenset()
        self.allowed_hosts: frozenset[str] = frozenset()
        self.sso_header = ""
        self.socket_timeout = float(socket_timeout)
        self._conn_sem = threading.BoundedSemaphore(max(1, int(max_concurrent)))
        self.tasks = TaskRunner(root)
        super().__init__(address, CockpitHandler)

    def switch_root(self, new_root: Path) -> None:
        """Live-switch the active local workspace directory and bind a fresh TaskRunner."""
        resolved = Path(new_root).expanduser().resolve()
        self.root = resolved
        self.tasks = TaskRunner(resolved)

    def process_request_thread(self, request, client_address) -> None:
        acquired = self._conn_sem.acquire(blocking=True, timeout=5.0)
        if not acquired:
            self.shutdown_request(request)
            return
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()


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
    raw_hosts = os.environ.get("STEAD_ALLOWED_HOSTS", "")
    httpd.allowed_hosts = frozenset(
        _parse_host(h)[0] for h in raw_hosts.split(",") if _parse_host(h)[0]
    )
    httpd.sso_header = os.environ.get("STEAD_SSO_HEADER", "").strip()
    httpd.tasks = TaskRunner(root)
    return httpd


def _detect_tracker_webhook_kind(payload: dict, *, is_linear: bool = False) -> str:
    """Detect whether ``payload`` is a Linear or Jira issue webhook."""
    if not isinstance(payload, dict):
        return ""
    if is_linear or (
        str(payload.get("type") or "").strip().lower() == "issue"
        and isinstance(payload.get("data"), dict)
        and str(payload.get("action") or "").strip().lower() in ("create", "update", "remove")
    ):
        return "linear"
    jira_event = str(payload.get("webhookEvent") or "").strip().lower()
    if jira_event.startswith("jira:issue_") and isinstance(payload.get("issue"), dict):
        return "jira"
    return ""


def _parse_webhook_payload(
    payload: dict,
    gh_event: str,
    gl_event: str,
    *,
    is_linear: bool = False,
) -> tuple[str, str, str, str]:
    """Extract ``(title, body, event_kind, repo_name)`` from Stead, GitHub, GitLab, Linear, or Jira webhooks."""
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

    tracker_kind = _detect_tracker_webhook_kind(payload, is_linear=is_linear)
    if tracker_kind == "linear":
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        action = str(payload.get("action") or "event").strip()
        ident = str(data.get("identifier") or data.get("id") or "issue").strip()
        ititle = str(data.get("title") or ident).strip()
        url = str(data.get("url") or payload.get("url") or "").strip()
        team = data.get("team") if isinstance(data.get("team"), dict) else {}
        team_key = str(team.get("key") or "").strip()
        title = f"[Linear {ident}] ({action}): {ititle}"[:180]
        lines = [f"Event: `linear.{action}`", f"Identifier: `{ident}`"]
        if url:
            lines.append(f"URL: {url}")
        if data.get("description"):
            lines += ["", str(data["description"])[:2000]]
        return title, "\n".join(lines), "webhook_linear", team_key

    if tracker_kind == "jira":
        issue = payload.get("issue") if isinstance(payload.get("issue"), dict) else {}
        fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
        event_name = str(payload.get("webhookEvent") or "jira:issue").strip()
        key = str(issue.get("key") or "issue").strip()
        summary = str(fields.get("summary") or key).strip()
        proj = (fields.get("project") or {}).get("key") if isinstance(fields.get("project"), dict) else ""
        title = f"[Jira {key}] ({event_name}): {summary}"[:180]
        lines = [f"Event: `{event_name}`", f"Key: `{key}`"]
        if fields.get("description"):
            lines += ["", str(fields["description"])[:2000]]
        return title, "\n".join(lines), "webhook_jira", str(proj or "")

    return str(payload.get("title") or ""), str(payload.get("body") or ""), "", ""


def serve(root: Path, host: str | None = None, port: int | None = None,
          open_browser: bool = True, deploy: bool = False,
          tls_cert: str | None = None, tls_key: str | None = None) -> int:
    httpd = _ui().make_server(root, host, port, deploy=deploy,
                              tls_cert=tls_cert, tls_key=tls_key)
    if httpd.deployment != "multi":
        from ctx import config as _cfg, onboard as _onboard
        if not _onboard.is_stead_source_checkout(root):
            try:
                _cfg.record_recent_workspace(root)
            except OSError:
                pass  # best-effort recent workspace tracking
    bound_host, bound_port = httpd.server_address[:2]
    shown = "127.0.0.1" if bound_host in ("0.0.0.0", "::") else bound_host
    scheme = "https" if httpd.tls else "http"
    url = f"{scheme}://{shown}:{bound_port}/"
    print(f"Stead\n  {url}\n  workspace: {root.resolve()}")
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
