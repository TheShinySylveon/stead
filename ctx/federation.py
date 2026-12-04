"""External peer ``.stead/`` directory mounts & read-only federated queries.

Mounts are stored in ``context/mounts.json`` and combined with auto-discovered
``<code_path>/.stead/`` directories on active repos in ``context/repos/*.md``.

Security boundary:
- Scans ONLY allowlisted public ``.stead/`` files (``repo.md``, ``glossary.md``,
  ``roadmap.md``, ``specs/*.md``, ``decisions/*.md``, ``history/*.md``, and
  ``history/events.jsonl``).
- Refuses symbolic links and verifies every resolved path stays inside its
  ``.stead/`` root, preventing symlink escapes into private parent workspaces.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from ctx import frontmatter, objects, search as search_mod

MOUNTS_REL = Path("context") / "mounts.json"
_REPO_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,80}$")
_ROOT_ALLOWLIST = ("repo.md", "glossary.md", "roadmap.md")
_SUBDIR_ALLOWLIST = ("specs", "decisions", "history")


class FederationError(Exception):
    pass


def _validate_repo_id(repo_id: str) -> str:
    rid = str(repo_id or "").strip()
    if not _REPO_ID_RE.match(rid):
        raise FederationError(
            "repo_id must match ^[a-z0-9][a-z0-9_-]{1,80}$ (e.g. repo-peer-app)"
        )
    return rid


def _mounts_file(root: Path) -> Path:
    return root / MOUNTS_REL


def _read_mounts_store(root: Path) -> dict[str, str]:
    path = _mounts_file(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FederationError(f"cannot read {MOUNTS_REL.as_posix()}: {exc}") from exc
    out: dict[str, str] = {}
    if isinstance(data, dict):
        raw = data.get("mounts", data)
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                    out[k.strip()] = v.strip()
        elif isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict):
                    rid = str(entry.get("repo_id") or entry.get("repo") or "").strip()
                    p = str(entry.get("path") or "").strip()
                    if rid and p:
                        out[rid] = p
    return out


def _write_mounts_store(root: Path, mounts: dict[str, str]) -> None:
    payload = {
        "mounts": [
            {"repo_id": rid, "path": mounts[rid]}
            for rid in sorted(mounts)
        ]
    }
    objects.atomic_write_text(
        _mounts_file(root),
        json.dumps(payload, indent=2) + "\n",
    )


def _resolve_stead_dir(path: str | Path) -> Path:
    raw = Path(str(path or "")).expanduser()
    if not str(path or "").strip():
        raise FederationError("path is required")
    if raw.is_symlink():
        raise FederationError(f"refusing symbolic link mount path: {raw}")
    if not raw.exists():
        raise FederationError(f"mount path does not exist: {path}")
    if not raw.is_dir():
        raise FederationError(f"mount path is not a directory: {path}")

    raw_resolved = raw.resolve()
    if raw_resolved.name == ".stead":
        return raw_resolved

    candidate = raw / ".stead"
    if candidate.is_symlink():
        raise FederationError(f"refusing symbolic link .stead directory: {candidate}")
    if not candidate.is_dir():
        raise FederationError(f"no .stead directory found at {raw_resolved}")
    stead_resolved = candidate.resolve()
    if not stead_resolved.is_relative_to(raw_resolved):
        raise FederationError(f".stead directory escapes checkout root: {candidate}")
    return stead_resolved


def mount_stead(root: Path, repo_id: str, path: str | Path) -> dict:
    """Register a peer ``.stead/`` directory in ``context/mounts.json``."""
    rid = _validate_repo_id(repo_id)
    stead_dir = _resolve_stead_dir(path)
    mounts = _read_mounts_store(root)
    mounts[rid] = str(stead_dir)
    _write_mounts_store(root, mounts)
    return {"ok": True, "repo": rid, "path": str(stead_dir)}


def unmount_stead(root: Path, repo_id: str) -> bool:
    """Remove an explicit mount from ``context/mounts.json``."""
    rid = _validate_repo_id(repo_id)
    mounts = _read_mounts_store(root)
    if rid not in mounts:
        return False
    mounts.pop(rid)
    _write_mounts_store(root, mounts)
    return True


def list_mounts(root: Path) -> list[dict]:
    """Return explicit mounts plus auto-discovered ``<code_path>/.stead`` dirs."""
    explicit = _read_mounts_store(root)
    entries: dict[str, dict] = {}
    for rid, raw_path in explicit.items():
        p = Path(raw_path)
        exists = False
        resolved_str = raw_path
        if p.is_dir() and not p.is_symlink():
            exists = True
            resolved_str = str(p.resolve())
        entries[rid] = {
            "repo": rid,
            "repo_id": rid,
            "path": resolved_str,
            "auto": False,
            "exists": exists,
        }

    for _rpath, rmeta, _rbody in objects.iter_objects(root, "repo"):
        rid = str(rmeta.get("id") or "").strip()
        if not rid or rid in entries:
            continue
        status = str(rmeta.get("status") or "active").strip().lower()
        if status != "active":
            continue
        raw_code = str(rmeta.get("code_path") or "").strip()
        if not raw_code:
            continue
        code_path = Path(raw_code)
        if not code_path.is_dir() or code_path.is_symlink():
            continue
        code_resolved = code_path.resolve()
        stead_dir = code_path / ".stead"
        if not stead_dir.is_dir() or stead_dir.is_symlink():
            continue
        stead_resolved = stead_dir.resolve()
        if not stead_resolved.is_relative_to(code_resolved):
            continue
        entries[rid] = {
            "repo": rid,
            "repo_id": rid,
            "path": str(stead_resolved),
            "auto": True,
            "exists": True,
        }

    return [entries[k] for k in sorted(entries)]


def _safe_child(stead_dir: Path, target: Path) -> Path | None:
    """Return resolved ``target`` only if neither it nor its parents symlink-escape ``stead_dir``."""
    if target.is_symlink():
        return None
    try:
        rel = target.relative_to(stead_dir)
    except ValueError:
        return None
    cur = stead_dir
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    try:
        resolved = target.resolve()
        resolved.relative_to(stead_dir)
    except (OSError, ValueError):
        return None
    return resolved


def _iter_allowlisted_md(stead_dir: Path) -> list[tuple[str, Path]]:
    """Return (rel_posix, resolved_path) pairs for allowlisted markdown files."""
    if stead_dir.is_symlink() or not stead_dir.is_dir():
        return []
    anchor = stead_dir.resolve()
    found: list[tuple[str, Path]] = []
    for name in _ROOT_ALLOWLIST:
        cand = anchor / name
        if cand.is_file():
            safe = _safe_child(anchor, cand)
            if safe is not None:
                found.append((name, safe))
    for sub in _SUBDIR_ALLOWLIST:
        sdir = anchor / sub
        if not sdir.is_dir() or sdir.is_symlink():
            continue
        safe_dir = _safe_child(anchor, sdir)
        if safe_dir is None:
            continue
        for md in sorted(safe_dir.glob("*.md")):
            if not md.is_file():
                continue
            safe = _safe_child(anchor, md)
            if safe is not None:
                found.append((f"{sub}/{md.name}", safe))
    return found


def _filter_mounts(root: Path, repos: list[str] | None) -> list[dict]:
    mounts = list_mounts(root)
    if not repos:
        return mounts
    wanted = {str(r or "").strip().lower() for r in repos if str(r or "").strip()}
    if not wanted:
        return mounts
    return [
        m for m in mounts
        if m["repo"].lower() in wanted or m["repo"].removeprefix("repo-").lower() in wanted
    ]


def _parse_optional_frontmatter(text: str) -> tuple[dict, str]:
    stripped = text.lstrip()
    if stripped.startswith("---"):
        try:
            return frontmatter.parse(text)
        except ValueError:
            # Treat malformed YAML frontmatter as plain markdown body.
            pass
    return {}, text


def search_mounts(
    root: Path,
    query: str,
    *,
    repos: list[str] | None = None,
    limit: int = 30,
) -> list[dict]:
    """Search allowlisted public files across mounted peer ``.stead/`` directories."""
    q = (query or "").strip()
    if not q:
        raise ValueError("query must not be empty")
    q_lower = q.lower()
    lim = max(1, int(limit or 30))
    hits: list[dict] = []

    for mount in _filter_mounts(root, repos):
        if not mount.get("exists"):
            continue
        stead_dir = Path(mount["path"])
        repo_id = mount["repo"]
        for rel_posix, md_path in _iter_allowlisted_md(stead_dir):
            try:
                text = md_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            meta, body = _parse_optional_frontmatter(text)
            title = str(meta.get("title") or rel_posix).strip()
            if q_lower in title.lower():
                snippet = search_mod._snippet(title, q)
            elif q_lower in body.lower():
                snippet = search_mod._snippet(body, q)
            else:
                snippet = ""
            if not snippet:
                continue
            default_type = "contribution" if rel_posix.startswith("specs/") else "document"
            obj_id = str(meta.get("id") or f"mount-{repo_id}-{md_path.stem}").strip()
            hits.append({
                "id": obj_id,
                "type": str(meta.get("type") or default_type),
                "title": title,
                "path": f"mount:{repo_id}/{rel_posix}",
                "snippet": snippet,
                "repo": repo_id,
                "mounted": True,
                "visibility": "public",
            })
            if len(hits) >= lim:
                return hits
    return hits


def timeline_mounts(
    root: Path,
    *,
    since: str = "",
    repos: list[str] | None = None,
    kind: str = "",
    limit: int = 30,
) -> list[dict]:
    """Build a read-only chronological timeline from mounted peer ``.stead/`` directories."""
    since = (since or "").strip()
    kind = (kind or "").strip().lower()
    lim = max(1, int(limit or 30))
    items: list[dict] = []

    for mount in _filter_mounts(root, repos):
        if not mount.get("exists"):
            continue
        stead_dir = Path(mount["path"])
        anchor = stead_dir.resolve()
        repo_id = mount["repo"]

        if kind != "event":
            for rel_posix, md_path in _iter_allowlisted_md(anchor):
                try:
                    text = md_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                meta, _body = _parse_optional_frontmatter(text)
                default_type = "contribution" if rel_posix.startswith("specs/") else "document"
                otype = str(meta.get("type") or default_type).strip().lower()
                if kind and kind != otype:
                    continue
                when = str(meta.get("updated") or meta.get("created") or "").strip()
                if not when:
                    try:
                        when = date.fromtimestamp(md_path.stat().st_mtime).isoformat()
                    except OSError:
                        when = ""
                if since and when[:10] < since:
                    continue
                obj_id = str(meta.get("id") or f"mount-{repo_id}-{md_path.stem}").strip()
                items.append({
                    "when": when,
                    "type": otype,
                    "id": obj_id,
                    "title": str(meta.get("title") or rel_posix).strip(),
                    "status": str(meta.get("status") or meta.get("state") or ""),
                    "repo": repo_id,
                    "project": "",
                    "mounted": True,
                    "visibility": "public",
                })

        if not kind or kind == "event":
            ev_path = anchor / "history" / "events.jsonl"
            if ev_path.is_file():
                safe_ev = _safe_child(anchor, ev_path)
                if safe_ev is not None:
                    try:
                        lines = safe_ev.read_text(encoding="utf-8").splitlines()
                    except (OSError, UnicodeDecodeError):
                        lines = []
                    for idx, raw_line in enumerate(lines):
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(ev, dict):
                            continue
                        if str(ev.get("visibility") or "public").strip().lower() != "public":
                            continue
                        when = str(ev.get("timestamp") or ev.get("when") or "").strip()
                        if since and when[:10] < since:
                            continue
                        ev_kind = str(ev.get("kind") or "event").strip()
                        ev_target = str(ev.get("target") or f"event-{idx}").strip()
                        items.append({
                            "when": when,
                            "type": "event",
                            "id": f"{ev_kind}:{ev_target}",
                            "title": str(ev.get("summary") or f"{ev_kind} {ev_target}").strip(),
                            "status": ev_kind,
                            "repo": repo_id,
                            "project": "",
                            "mounted": True,
                            "visibility": "public",
                        })

    items.sort(key=lambda x: (x.get("when") or "", x.get("id") or ""), reverse=True)
    return items[:lim]
