"""Strictly HTTPS and cryptographically verified ChatOps (Slack, Telegram, Discord).

Security invariants:
- Plaintext HTTP (``is_https=False`` or ``http://`` / ``ws://``) is UNCONDITIONALLY
  refused, even in local mode. Every inbound action requires BOTH ``is_https=True``
  and ``verified=True``.
- Signature verification uses constant-time comparison (``hmac.compare_digest`` or
  Ed25519) with a bounded 300-second replay timestamp window and delivery nonce cache.
- ``approve_spec`` requires ``expected_spec_sha`` matching the current
  ``ctx.spec.body_hash`` so a stale or tampered interactive card can never approve
  modified spec text.
- Actions are restricted to safe human-gated controls (``steer``, ``approve_spec``,
  ``stop_factory``, ``status``) and never bypass per-repo autonomy ceilings.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import math
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse

from ctx import config, models, objects, safety, spec, steer

CHATOPS_PROVIDERS = ("slack", "telegram", "discord")
ALLOWED_ACTIONS = ("steer", "approve_spec", "stop_factory", "status")
REPLAY_WINDOW_SECONDS = 300
MAX_REPLAY_ENTRIES = 4096
MIN_TELEGRAM_SECRET_LEN = 16


class ChatOpsError(Exception):
    """Base error for ChatOps domain or validation failures."""


class ChatOpsSecurityError(ChatOpsError):
    """Raised when transport encryption, signature, replay, or hash-pin checks fail."""


class _ReplayGuard:
    """Thread-safe bounded replay cache with TTL eviction."""

    def __init__(self, *, window_seconds: int = REPLAY_WINDOW_SECONDS, max_entries: int = MAX_REPLAY_ENTRIES):
        self._window = window_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._seen: OrderedDict[str, float] = OrderedDict()

    def check_and_record(self, key: str, now: float) -> bool:
        """Return True if ``key`` is fresh (and record it); False if replayed."""
        cutoff = now - self._window
        with self._lock:
            expired = [k for k, ts in self._seen.items() if ts < cutoff]
            for k in expired:
                self._seen.pop(k, None)
            if key in self._seen:
                return False
            self._seen[key] = now
            self._seen.move_to_end(key)
            while len(self._seen) > self._max_entries:
                self._seen.popitem(last=False)
            return True

    def clear(self) -> None:
        with self._lock:
            self._seen.clear()


_REPLAY_GUARD = _ReplayGuard()


def clear_replay_cache() -> None:
    """Clear in-memory delivery replay cache (intended for tests)."""
    _REPLAY_GUARD.clear()


def require_https_url(url: str) -> str:
    """Validate that a ChatOps callback/webhook URL uses https:// and passes SSRF guards."""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ChatOpsSecurityError("ChatOps URL is required and must use https://")
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ChatOpsSecurityError(f"ChatOps URL must use https:// (refused {cleaned!r})")
    try:
        return models._check_url(cleaned, allow_private=False)
    except models.ModelError as exc:
        raise ChatOpsSecurityError(str(exc)) from exc


def socket_mode_available() -> bool:
    """Return True when the optional ``websockets`` package is installed for Socket Mode."""
    try:
        return importlib.util.find_spec("websockets") is not None
    except (ImportError, ValueError):
        return False


def _discord_crypto_available() -> bool:
    """Return True when the optional ``cryptography`` package is importable."""
    try:
        return importlib.util.find_spec("cryptography") is not None
    except (ImportError, ValueError):
        return False


def load_chatops_config(root: Path) -> dict:
    """Load ChatOps enablement settings from gitignored ``stead.json``."""
    raw = config.read_raw(root).get("chatops")
    if not isinstance(raw, dict) or "enabled" not in raw:
        return {"enabled": True}
    return {"enabled": bool(raw.get("enabled"))}


def save_chatops_config(root: Path, *, enabled: bool | None = None) -> dict:
    """Atomically persist ``chatops`` settings in gitignored ``stead.json``."""
    current = load_chatops_config(root)
    if enabled is not None:
        current["enabled"] = bool(enabled)
    config.save_blocks(root, chatops=current)
    return load_chatops_config(root)


def chatops_status(root: Path, *, tls_enabled: bool = False) -> dict:
    """Return safe ChatOps readiness status (never returns secret env values)."""
    cfg = load_chatops_config(root)
    return {
        "enabled": cfg["enabled"],
        "tls_enabled": bool(tls_enabled),
        "slack_configured": bool(os.environ.get("STEAD_SLACK_SIGNING_SECRET", "").strip()),
        "telegram_configured": (
            len(os.environ.get("STEAD_TELEGRAM_SECRET_TOKEN", "").strip())
            >= MIN_TELEGRAM_SECRET_LEN
        ),
        "discord_configured": bool(os.environ.get("STEAD_DISCORD_PUBLIC_KEY", "").strip()),
        "discord_crypto_available": _discord_crypto_available(),
        "socket_mode_available": socket_mode_available(),
    }


def validate_wss_endpoint(url: str) -> str:
    """Require a ``wss://`` TLS WebSocket URL that passes Stead's SSRF guard."""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ChatOpsSecurityError("WebSocket endpoint URL is required")
    parsed = urlparse(cleaned)
    if parsed.scheme != "wss" or not parsed.netloc:
        raise ChatOpsSecurityError(f"Socket Mode endpoint must use wss:// (got {cleaned!r})")
    https_equiv = "https://" + cleaned[len("wss://"):]
    try:
        models._check_url(https_equiv, allow_private=False)
    except models.ModelError as exc:
        raise ChatOpsSecurityError(str(exc)) from exc
    return cleaned.rstrip("/")


def _parse_timestamp(timestamp: str, now: float | None) -> tuple[float, float] | None:
    ts_str = str(timestamp or "").strip()
    if not ts_str:
        return None
    try:
        ts_val = float(ts_str)
    except ValueError:
        return None
    if not math.isfinite(ts_val):
        return None
    current = time.time() if now is None else float(now)
    if abs(current - ts_val) > REPLAY_WINDOW_SECONDS:
        return None
    return ts_val, current


def verify_slack_request(
    raw_body: bytes,
    timestamp: str,
    signature: str,
    signing_secret: str,
    *,
    now: float | None = None,
) -> bool:
    """Verify Slack ``v0:{timestamp}:{body}`` HMAC-SHA256 with 300s replay + nonce guard."""
    if not isinstance(raw_body, bytes | bytearray):
        return False
    secret = str(signing_secret or "")
    sig = str(signature or "").strip()
    ts_str = str(timestamp or "").strip()
    if not secret or not sig.startswith("v0=") or not ts_str:
        return False
    parsed = _parse_timestamp(ts_str, now)
    if parsed is None:
        return False
    _ts_val, current = parsed

    base = f"v0:{ts_str}:".encode() + bytes(raw_body)
    expected = "v0=" + hmac.new(secret.encode("utf-8"), base, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return False

    body_digest = hashlib.sha256(bytes(raw_body)).hexdigest()
    replay_key = f"slack:{ts_str}:{sig}:{body_digest}"
    return _REPLAY_GUARD.check_and_record(replay_key, current)


def verify_telegram_request(
    secret_header: str,
    expected_secret: str,
    *,
    nonce: str = "",
    now: float | None = None,
) -> bool:
    """Verify Telegram ``X-Telegram-Bot-Api-Secret-Token`` in constant time (min 16 chars)."""
    if not isinstance(secret_header, str) or not isinstance(expected_secret, str):
        return False
    if len(expected_secret) < MIN_TELEGRAM_SECRET_LEN or len(secret_header) < MIN_TELEGRAM_SECRET_LEN:
        return False
    if not hmac.compare_digest(secret_header, expected_secret):
        return False
    clean_nonce = str(nonce or "").strip()
    if clean_nonce:
        current = time.time() if now is None else float(now)
        if not _REPLAY_GUARD.check_and_record(f"telegram:{clean_nonce}", current):
            return False
    return True


def verify_discord_request(
    raw_body: bytes,
    timestamp: str,
    signature_hex: str,
    public_key_hex: str,
    *,
    now: float | None = None,
) -> bool:
    """Verify Discord Ed25519 interaction signature (requires ``stead[security]``)."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise ChatOpsSecurityError(
            "install stead[security] (cryptography) for Discord Ed25519 verification"
        ) from exc

    if not isinstance(raw_body, bytes | bytearray):
        return False
    ts_str = str(timestamp or "").strip()
    parsed = _parse_timestamp(ts_str, now)
    if parsed is None:
        return False
    _ts_val, current = parsed

    try:
        sig_bytes = bytes.fromhex(str(signature_hex or "").strip())
        pub_bytes = bytes.fromhex(str(public_key_hex or "").strip())
    except ValueError:
        return False
    if len(sig_bytes) != 64 or len(pub_bytes) != 32:
        return False

    try:
        public_key = Ed25519PublicKey.from_public_bytes(pub_bytes)
        public_key.verify(sig_bytes, ts_str.encode("utf-8") + bytes(raw_body))
    except (InvalidSignature, ValueError):
        return False

    body_digest = hashlib.sha256(bytes(raw_body)).hexdigest()
    replay_key = f"discord:{ts_str}:{signature_hex.strip().lower()}:{body_digest}"
    return _REPLAY_GUARD.check_and_record(replay_key, current)


def handle_chatops_action(
    root: Path,
    *,
    provider: str,
    action: str,
    target_id: str,
    note: str = "",
    expected_spec_sha: str = "",
    is_https: bool = False,
    verified: bool = False,
) -> dict:
    """Execute one strictly HTTPS- and crypto-verified human-gated ChatOps action.

    Unconditionally refuses any request where ``is_https`` is False or ``verified``
    is False. Never elevates or bypasses per-repo autonomy ceilings.
    """
    if not is_https:
        raise ChatOpsSecurityError(
            "ChatOps action refused: HTTPS transport is required (plaintext HTTP is forbidden)"
        )
    if not verified:
        raise ChatOpsSecurityError(
            "ChatOps action refused: cryptographic request signature is not verified"
        )

    prov = str(provider or "").strip().lower()
    if prov not in CHATOPS_PROVIDERS:
        raise ChatOpsSecurityError(
            f"unsupported ChatOps provider {provider!r}; expected one of {CHATOPS_PROVIDERS}"
        )

    act = str(action or "").strip().lower()
    if act not in ALLOWED_ACTIONS:
        raise ChatOpsSecurityError(
            f"disallowed ChatOps action {action!r}; allowed actions: {ALLOWED_ACTIONS}"
        )

    if act == "steer":
        try:
            res = steer.queue_steer(root, target_id, note)
        except steer.SteerError as exc:
            raise ChatOpsError(str(exc)) from exc
        return {"ok": True, "provider": prov, "action": "steer", **res}

    if act == "approve_spec":
        pinned_sha = str(expected_spec_sha or "").strip()
        if not pinned_sha:
            raise ChatOpsSecurityError(
                "approve_spec refused: expected_spec_sha is required to pin exact spec text"
            )
        found = objects.find(root, "contribution", target_id)
        if found is None:
            raise ChatOpsError(f"contribution not found: {target_id}")
        _path, meta, body = found
        profile = str(meta.get("profile") or "standard").strip().lower()
        current_sha = spec.body_hash(body, str(meta.get("acceptance") or ""), profile=profile)
        if not hmac.compare_digest(current_sha, pinned_sha):
            raise ChatOpsSecurityError(
                "approve_spec refused: spec text changed since card was issued (spec_sha mismatch)"
            )
        try:
            approved = spec.approve(root, target_id)
        except spec.SpecError as exc:
            raise ChatOpsError(str(exc)) from exc
        return {"ok": True, "provider": prov, "action": "approve_spec", **approved}

    if act == "stop_factory":
        res = safety.set_stopped(root, True)
        return {"ok": True, "provider": prov, "action": "stop_factory", **res}

    # Read-only status summary
    repos_count = sum(1 for _ in objects.iter_objects(root, "repo"))
    contribs_count = sum(1 for _ in objects.iter_objects(root, "contribution"))
    target_info = None
    clean_target = str(target_id or "").strip()
    if clean_target:
        found = objects.find(root, "contribution", clean_target)
        if found is not None:
            _path, meta, _body = found
            target_info = {
                "id": str(meta.get("id") or clean_target),
                "title": str(meta.get("title") or ""),
                "state": str(meta.get("state") or ""),
                "repo": str(meta.get("repo") or ""),
                "spec_approved": bool(meta.get("spec_sha")),
            }
    return {
        "ok": True,
        "provider": prov,
        "action": "status",
        "factory_stopped": safety.stopped(root),
        "repos": repos_count,
        "contributions": contribs_count,
        "target": target_info,
    }
