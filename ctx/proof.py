"""Acceptance Proof-of-Work capture stored under gitignored ``private/proofs/``."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, UTC
from pathlib import Path

from ctx import objects, safety, util

PROOF_OUTPUT_MAX_CHARS = 4_000


def _canonical_contribution_id(root: Path, contribution_ref: str) -> str:
    found = objects.find(root, "contribution", contribution_ref)
    if found is not None:
        return str(found[1].get("id") or contribution_ref)
    return str(contribution_ref or "").strip()


def _safe_proof_id(cid: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", (cid or "").strip()).strip("-")
    if not safe or safe in {".", ".."}:
        raise ValueError(f"invalid contribution id for proof: {cid!r}")
    return safe


def proof_path(root: Path, contribution_ref: str) -> Path:
    """Path to the gitignored JSON proof record for ``contribution_ref``."""
    cid = _canonical_contribution_id(root, contribution_ref)
    safe = _safe_proof_id(cid)
    proofs_dir = (root / "private" / "proofs").resolve()
    target = (proofs_dir / f"{safe}.json").resolve()
    target.relative_to(proofs_dir)
    return target


def record_proof(
    root: Path,
    contribution_ref: str,
    *,
    command: str,
    exit_code: int,
    ok: bool,
    duration_ms: int,
    output: str,
    commit: str = "",
) -> dict:
    """Scrub secrets, cap output at 4,000 chars, and atomically record proof."""
    cid = _canonical_contribution_id(root, contribution_ref)
    raw_cmd = (command or "").strip()
    command_sha = hashlib.sha256(raw_cmd.encode("utf-8")).hexdigest()[:16]
    scrubbed_cmd = safety.redact_secrets(raw_cmd)
    scrubbed_out = safety.redact_secrets(output or "")
    if len(scrubbed_out) > PROOF_OUTPUT_MAX_CHARS:
        output_excerpt = scrubbed_out[-PROOF_OUTPUT_MAX_CHARS:]
    else:
        output_excerpt = scrubbed_out

    record = {
        "contribution": cid,
        "command": scrubbed_cmd,
        "command_sha": command_sha,
        "exit_code": int(exit_code),
        "ok": bool(ok),
        "duration_ms": max(0, int(duration_ms)),
        "output_excerpt": output_excerpt,
        "commit": str(commit or "").strip(),
        "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    target = proof_path(root, cid)
    util.atomic_write_json(target, record, mode=0o600, prefix=".proof-")
    return record


def load_proof(root: Path, contribution_ref: str) -> dict | None:
    """Return the latest recorded acceptance proof for ``contribution_ref``, or None."""
    try:
        target = proof_path(root, contribution_ref)
    except ValueError:
        return None
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
