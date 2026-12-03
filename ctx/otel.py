"""Zero-dependency OpenTelemetry (``gen_ai.*``) OTLP/HTTP JSON span exporter.

Telemetry configuration lives only in gitignored ``stead.json`` under ``"otel"``
(never in tracked context markdown). Outbound endpoints are validated through
``ctx.models._check_url(..., allow_private=False)`` to block SSRF targets, and
cross-host redirects are refused. Telemetry failures are always reported cleanly
as result dicts and never raise into an active build.
"""

from __future__ import annotations

import copy
import http.client
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from ctx import __version__, config, models

DEFAULT_SERVICE_NAME = "stead"
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+\-.^_`|~]+$")
_SPAN_KIND_CLIENT = 3
_STATUS_CODE_OK = 1
_STATUS_CODE_ERROR = 2


class OtelError(Exception):
    """Raised when OpenTelemetry configuration is invalid."""


def _validate_endpoint(endpoint: str) -> str:
    cleaned = str(endpoint or "").strip()
    if not cleaned:
        raise OtelError("otel endpoint is required")
    try:
        return models._check_url(cleaned, allow_private=False)
    except models.ModelError as exc:
        raise OtelError(str(exc)) from exc


def load_otel_config(root: Path) -> dict:
    """Load OTLP telemetry settings from gitignored ``stead.json``."""
    raw = config.read_raw(root).get("otel")
    if not isinstance(raw, dict):
        return {
            "enabled": False,
            "endpoint": "",
            "headers_env": "",
            "service_name": DEFAULT_SERVICE_NAME,
            "include_prompts": False,
        }
    service_name = str(raw.get("service_name") or DEFAULT_SERVICE_NAME).strip() or DEFAULT_SERVICE_NAME
    return {
        "enabled": bool(raw.get("enabled")),
        "endpoint": str(raw.get("endpoint") or "").strip(),
        "headers_env": str(raw.get("headers_env") or "").strip(),
        "service_name": service_name,
        "include_prompts": bool(raw.get("include_prompts", False)),
    }


def public_otel_config(root: Path) -> dict:
    """Safe OTel settings view (never returns secret header values)."""
    cfg = load_otel_config(root)
    env_name = cfg["headers_env"]
    return {
        "enabled": cfg["enabled"],
        "endpoint": cfg["endpoint"],
        "headers_env": env_name,
        "headers_set": bool(env_name and os.environ.get(env_name, "").strip()),
        "service_name": cfg["service_name"],
        "include_prompts": cfg["include_prompts"],
    }


def save_otel_config(
    root: Path,
    *,
    enabled: bool | None = None,
    endpoint: str | None = None,
    headers_env: str | None = None,
    service_name: str | None = None,
    include_prompts: bool | None = None,
) -> dict:
    """Validate and atomically persist ``otel`` settings in ``stead.json``."""
    current = load_otel_config(root)
    if enabled is not None:
        current["enabled"] = bool(enabled)
    if endpoint is not None:
        cleaned = str(endpoint).strip()
        current["endpoint"] = _validate_endpoint(cleaned) if cleaned else ""
    if headers_env is not None:
        env_name = str(headers_env).strip()
        if env_name and not _ENV_NAME_RE.match(env_name):
            raise OtelError(f"invalid headers_env variable name: {env_name!r}")
        current["headers_env"] = env_name
    if service_name is not None:
        svc = str(service_name).strip()
        if not svc or any(ch in svc for ch in "\r\n"):
            raise OtelError("service_name must be a non-empty single-line string")
        current["service_name"] = svc
    if include_prompts is not None:
        current["include_prompts"] = bool(include_prompts)

    if current["enabled"] and current["endpoint"]:
        current["endpoint"] = _validate_endpoint(current["endpoint"])

    config.save_blocks(root, otel=current)
    return public_otel_config(root)


def _parse_headers_env(env_name: str) -> dict[str, str]:
    """Parse OTLP headers from an environment variable (``k=v,k2=v2`` or JSON dict)."""
    if not env_name or not _ENV_NAME_RE.match(env_name):
        return {}
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return {}
    parsed: dict[str, str] = {}
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            obj = {}
        if isinstance(obj, dict):
            for k, v in obj.items():
                ks = str(k).strip()
                vs = str(v).strip()
                if ks and _HEADER_NAME_RE.match(ks) and "\r" not in vs and "\n" not in vs:
                    parsed[ks] = vs
        return parsed
    for part in raw.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        ks = k.strip()
        vs = v.strip()
        if ks and _HEADER_NAME_RE.match(ks) and "\r" not in vs and "\n" not in vs:
            parsed[ks] = vs
    return parsed


def _otlp_value(value: object) -> dict:
    """Convert a Python scalar into an OTLP/HTTP JSON AnyValue object."""
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


def _attr(key: str, value: object) -> dict:
    return {"key": str(key), "value": _otlp_value(value)}


def build_genai_span(
    *,
    operation: str,
    provider: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_tokens: int = 0,
    cost_usd: float = 0.0,
    contribution: str = "",
    status_ok: bool = True,
    error_message: str = "",
    start_ns: int | None = None,
    end_ns: int | None = None,
    extra_attrs: dict | None = None,
    service_name: str = DEFAULT_SERVICE_NAME,
    trace_id: str | None = None,
    span_id: str | None = None,
) -> dict:
    """Build an OTLP/HTTP JSON ``resourceSpans`` payload for a GenAI invocation."""
    now_ns = time.time_ns()
    resolved_end = int(end_ns) if end_ns is not None else now_ns
    resolved_start = int(start_ns) if start_ns is not None else resolved_end
    if resolved_end < resolved_start:
        resolved_end = resolved_start

    op_name = str(operation or "chat").strip() or "chat"
    prov_name = str(provider or "").strip()
    model_name = str(model or "").strip()
    span_name = f"{op_name} {model_name}".strip() if model_name else op_name

    attributes: list[dict] = [
        _attr("gen_ai.operation.name", op_name),
        _attr("gen_ai.system", prov_name),
        _attr("gen_ai.request.model", model_name),
        _attr("gen_ai.usage.input_tokens", int(input_tokens)),
        _attr("gen_ai.usage.output_tokens", int(output_tokens)),
        _attr("stead.contribution.id", str(contribution or "")),
        _attr("stead.cost_usd", float(cost_usd)),
        _attr("stead.cached_tokens", int(cached_tokens)),
    ]
    if isinstance(extra_attrs, dict):
        seen_keys = {a["key"] for a in attributes}
        for k, v in extra_attrs.items():
            key_s = str(k).strip()
            if not key_s or v is None or key_s in seen_keys:
                continue
            attributes.append(_attr(key_s, v))
            seen_keys.add(key_s)

    status: dict = {
        "code": _STATUS_CODE_OK if status_ok else _STATUS_CODE_ERROR,
    }
    if not status_ok and error_message:
        status["message"] = str(error_message)[:500]

    svc = str(service_name or DEFAULT_SERVICE_NAME).strip() or DEFAULT_SERVICE_NAME
    tid = (trace_id or secrets.token_hex(16)).lower()
    sid = (span_id or secrets.token_hex(8)).lower()

    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        _attr("service.name", svc),
                        _attr("service.version", __version__),
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {
                            "name": "stead.otel",
                            "version": __version__,
                        },
                        "spans": [
                            {
                                "traceId": tid,
                                "spanId": sid,
                                "name": span_name,
                                "kind": _SPAN_KIND_CLIENT,
                                "startTimeUnixNano": str(resolved_start),
                                "endTimeUnixNano": str(resolved_end),
                                "attributes": attributes,
                                "status": status,
                            }
                        ],
                    }
                ],
            }
        ]
    }


def _apply_service_name(span_payload: dict, service_name: str) -> dict:
    """Stamp configured ``service.name`` onto a shallow-copied payload when needed."""
    payload = copy.deepcopy(span_payload)
    rspans = payload.get("resourceSpans")
    if not isinstance(rspans, list):
        return payload
    for rs in rspans:
        if not isinstance(rs, dict):
            continue
        res = rs.setdefault("resource", {})
        attrs = res.setdefault("attributes", [])
        if not isinstance(attrs, list):
            continue
        found = False
        for item in attrs:
            if isinstance(item, dict) and item.get("key") == "service.name":
                item["value"] = _otlp_value(service_name)
                found = True
                break
        if not found:
            attrs.insert(0, _attr("service.name", service_name))
    return payload


class _NoCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse cross-host redirects and validate same-host redirects via SSRF guard."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_p = urlparse(req.full_url)
        new_p = urlparse(newurl)
        if (old_p.scheme.lower(), old_p.netloc.lower()) != (
            new_p.scheme.lower(),
            new_p.netloc.lower(),
        ):
            raise urllib.error.HTTPError(
                newurl,
                code,
                "cross-host redirects are disabled for OTLP export",
                headers,
                fp,
            )
        models._check_url(newurl, allow_private=False)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OTEL_OPENER = urllib.request.build_opener(_NoCrossHostRedirect)


def export_span(
    root: Path,
    span_payload: dict,
    *,
    transport=None,
    timeout: float = 5.0,
) -> dict:
    """Export one OTLP/HTTP JSON span payload.

    Never raises on network, SSRF, configuration, or serialization errors so
    telemetry problems cannot interrupt a Stead build.
    """
    try:
        cfg = load_otel_config(root)
    except (OSError, config.ConfigError, ValueError) as exc:
        return {"ok": False, "exported": False, "error": str(exc)}

    if not cfg["enabled"]:
        return {"ok": True, "exported": False, "skipped": True, "reason": "disabled"}

    if not cfg["endpoint"]:
        return {
            "ok": False,
            "exported": False,
            "skipped": True,
            "error": "otel endpoint is not configured",
        }

    try:
        safe_url = _validate_endpoint(cfg["endpoint"])
    except OtelError as exc:
        return {"ok": False, "exported": False, "error": str(exc)}

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"Stead-OTel/{__version__}",
    }
    headers.update(_parse_headers_env(cfg["headers_env"]))

    payload = (
        _apply_service_name(span_payload, cfg["service_name"])
        if isinstance(span_payload, dict)
        else {}
    )

    if transport is not None:
        try:
            resp = transport(safe_url, payload, headers)
        except Exception as exc:  # noqa: BLE001 - telemetry must never crash a build
            return {"ok": False, "exported": False, "endpoint": safe_url, "error": str(exc)}
        if isinstance(resp, dict):
            status = int(resp.get("status", 200))
            ok = bool(resp.get("ok", 200 <= status < 300))
            return {
                "ok": ok,
                "exported": ok,
                "endpoint": safe_url,
                "status": status,
                **({"error": str(resp["error"])} if resp.get("error") else {}),
            }
        if isinstance(resp, int):
            ok = 200 <= resp < 300
            return {"ok": ok, "exported": ok, "endpoint": safe_url, "status": resp}
        return {"ok": True, "exported": True, "endpoint": safe_url, "status": 200}

    try:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(safe_url, data=body, headers=headers, method="POST")
        with _OTEL_OPENER.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
        ok = 200 <= status < 300
        return {"ok": ok, "exported": ok, "endpoint": safe_url, "status": status}
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "exported": False,
            "endpoint": safe_url,
            "status": exc.code,
            "error": f"HTTP {exc.code}: {exc.reason}",
        }
    except (
        OSError,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        models.ModelError,
        ValueError,
        TypeError,
    ) as exc:
        return {"ok": False, "exported": False, "endpoint": safe_url, "error": str(exc)}
