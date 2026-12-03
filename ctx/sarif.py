"""Zero-dependency OASIS SARIF 2.1.0 interchange formatter.

Normalizes static findings from Stead's deterministic gates (``ctx.slop``,
``ctx.test_quality``, ``ctx.drift``, and ``ctx.review.static_findings``) into
a valid SARIF 2.1.0 document suitable for GitHub Code Scanning, VS Code, or
other SARIF consumers.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from ctx import __version__

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
INFORMATION_URI = "https://github.com/TheShinySylveon/stead"


def _normalize_uri(raw: object) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    text = text.lstrip("/")
    return text or "."


def _normalize_line(raw: object) -> int:
    if raw is None or raw == "" or isinstance(raw, bool):
        return 1
    try:
        line = int(raw)
    except (TypeError, ValueError):
        return 1
    return max(1, line)


def _normalize_level(finding: dict) -> str:
    if finding.get("hard") is True:
        return "error"
    severity = str(finding.get("severity") or "").strip().lower()
    if severity in {"hard", "error"}:
        return "error"
    return "warning"


def normalize_finding(finding: dict) -> dict:
    """Normalize one finding dict from slop/test_quality/drift/review into a canonical shape."""
    if not isinstance(finding, dict):
        raise ValueError("each SARIF finding must be a dict")
    rule_id = (
        str(
            finding.get("rule")
            or finding.get("kind")
            or finding.get("ruleId")
            or finding.get("id")
            or ""
        ).strip()
        or "stead.finding"
    )
    message = (
        str(
            finding.get("message")
            or finding.get("detail")
            or finding.get("text")
            or ""
        ).strip()
        or rule_id
    )
    uri = _normalize_uri(
        finding.get("path") or finding.get("file") or finding.get("uri") or ""
    )
    line = _normalize_line(
        finding.get("line")
        if finding.get("line") not in (None, "")
        else finding.get("start_line")
        if finding.get("start_line") not in (None, "")
        else finding.get("startLine")
    )
    level = _normalize_level(finding)

    props: dict = {}
    for key in ("function", "count", "repo", "severity"):
        val = finding.get(key)
        if val not in (None, ""):
            props[key] = val

    out: dict = {
        "ruleId": rule_id,
        "level": level,
        "message": message,
        "uri": uri,
        "startLine": line,
    }
    if props:
        out["properties"] = props
    return out


def to_sarif(
    tool_name: str,
    findings: Iterable[dict],
    *,
    version: str = __version__,
) -> dict:
    """Build a valid OASIS SARIF 2.1.0 dict from Stead gate findings."""
    driver_name = str(tool_name or "").strip() or "stead"
    driver_version = str(version or "").strip() or __version__

    rules_by_id: dict[str, dict] = {}
    results: list[dict] = []

    for raw in findings or []:
        if not isinstance(raw, dict):
            continue
        norm = normalize_finding(raw)
        rule_id = norm["ruleId"]
        level = norm["level"]

        existing_rule = rules_by_id.get(rule_id)
        if existing_rule is None:
            rules_by_id[rule_id] = {
                "id": rule_id,
                "shortDescription": {"text": norm["message"]},
                "defaultConfiguration": {"level": level},
            }
        elif level == "error":
            existing_rule["defaultConfiguration"]["level"] = "error"

        result_entry: dict = {
            "ruleId": rule_id,
            "level": level,
            "message": {"text": norm["message"]},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": norm["uri"]},
                        "region": {"startLine": norm["startLine"]},
                    }
                }
            ],
        }
        if "properties" in norm:
            result_entry["properties"] = norm["properties"]
        results.append(result_entry)

    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": driver_name,
                        "version": driver_version,
                        "informationUri": INFORMATION_URI,
                        "rules": list(rules_by_id.values()),
                    }
                },
                "results": results,
            }
        ],
    }


def to_sarif_json(
    tool_name: str,
    findings: Iterable[dict],
    *,
    version: str = __version__,
    indent: int = 2,
) -> str:
    """Serialize ``to_sarif()`` output to formatted JSON."""
    return json.dumps(to_sarif(tool_name, findings, version=version), indent=indent) + "\n"
