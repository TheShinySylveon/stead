"""Publish a repo's opted-in ``.stead/`` directory and build a global timeline (#65).

Public/private boundary for ``publish_stead_dir``:
- Exports public contributions (issues/PRs) linked to the repo into ``.stead/specs/``.
- Exports ONLY documents explicitly opted in with ``visibility: public`` or tag
  ``publish:stead`` into ``.stead/docs/``.
- Tracks previously exported files in ``.stead/.stead-manifest.json`` and removes
  prior exports that are no longer eligible (e.g. a document whose public opt-in
  was removed) without touching unrelated user files.
- Rejects symbolic links along all output paths and verifies every write stays
  inside the intended ``.stead/`` directory.
- Never copies private documents, meetings, strategy notes, or secrets, and never
  pushes to git.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path

from ctx import db, frontmatter, objects

MANIFEST_NAME = ".stead-manifest.json"


class SteadPublishError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _slug(text: str, fallback: str = "item") -> str:
    """Return a filesystem-safe, collision-free filename stem for ``text``."""
    raw = str(text or "")
    cleaned = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-") or fallback
    if len(cleaned) <= 60:
        return cleaned
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned[:51]}-{digest}"


def _ensure_safe_dir(path: Path, anchor: Path) -> None:
    if path.is_symlink():
        raise SteadPublishError(f"refusing to write through symbolic link: {path}")
    path.mkdir(parents=True, exist_ok=True)
    resolved = path.resolve()
    if not resolved.is_relative_to(anchor):
        raise SteadPublishError(f"output directory escapes target root: {path}")


def _safe_write(target: Path, content: str, anchor: Path) -> None:
    if target.is_symlink():
        raise SteadPublishError(f"refusing to overwrite symbolic link: {target}")
    if target.parent.is_symlink():
        raise SteadPublishError(f"refusing to write inside symbolic link directory: {target.parent}")
    resolved_parent = target.parent.resolve()
    if not resolved_parent.is_relative_to(anchor):
        raise SteadPublishError(f"output file escapes target root: {target}")
    target.write_text(content, encoding="utf-8")


def _is_opted_in_doc(meta: dict, repo_id: str, project_id: str) -> bool:
    """True only when a document is explicitly public/opted-in AND linked to the repo."""
    tags = [str(t).strip().lower() for t in (meta.get("tags") or [])]
    vis = str(meta.get("visibility") or "").strip().lower()
    opted_in = vis == "public" or "publish:stead" in tags
    if not opted_in:
        return False
    doc_repo = str(meta.get("repo") or "").strip()
    doc_proj = str(meta.get("project") or "").strip()
    return (
        doc_repo == repo_id
        or f"repo:{repo_id.lower()}" in tags
        or (bool(project_id) and doc_proj == project_id)
    )


def _check_dlp(label: str, text: str) -> None:
    from ctx import safety
    hits = safety.scan_secrets(text)
    if hits:
        rules = ", ".join(sorted({h["rule"] for h in hits}))
        raise SteadPublishError(
            f"refusing to publish {label} to .stead/: detected secret pattern ({rules})"
        )


def publish_stead_dir(root: Path, repo_ref: str, *,
                      target_dir: Path | None = None,
                      dry_run: bool = False) -> dict:
    """Export a repo's opted-in public context into ``<code_path>/.stead/``."""
    found = objects.find(root, "repo", repo_ref)
    if found is None:
        raise SteadPublishError(f"repo not found: {repo_ref}")
    _repo_path, repo_meta, _repo_body = found
    repo_id = str(repo_meta.get("id") or repo_ref)
    project_id = str(repo_meta.get("project") or "").strip()

    if target_dir is not None:
        raw_dest = Path(target_dir)
        if raw_dest.is_symlink():
            raise SteadPublishError(f"refusing to publish into symbolic link: {raw_dest}")
        if not dry_run:
            raw_dest.mkdir(parents=True, exist_ok=True)
        dest = raw_dest.resolve()
    else:
        code = Path(repo_meta.get("code_path") or "")
        if not repo_meta.get("code_path") or not code.is_dir():
            raise SteadPublishError(
                "set the repo code_path to a local checkout (or pass --dir) before publishing .stead/")
        code_resolved = code.resolve()
        raw_dest = code_resolved / ".stead"
        if raw_dest.is_symlink():
            raise SteadPublishError(f"refusing to publish into symbolic link: {raw_dest}")
        if not dry_run:
            raw_dest.mkdir(parents=True, exist_ok=True)
        dest = raw_dest.resolve()
        if not dest.is_relative_to(code_resolved):
            raise SteadPublishError(f".stead directory escapes repo checkout: {raw_dest}")

    specs_dir = dest / "specs"
    docs_dir = dest / "docs"
    if not dry_run:
        _ensure_safe_dir(specs_dir, dest)
        _ensure_safe_dir(docs_dir, dest)

    # Load prior export manifest so removed/un-opted-in files are pruned safely.
    manifest_path = dest / MANIFEST_NAME
    prior_files: set[str] = set()
    if manifest_path.is_file() and not manifest_path.is_symlink():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("files"), list):
                prior_files = {str(p) for p in loaded["files"] if isinstance(p, str)}
        except (OSError, json.JSONDecodeError):
            prior_files = set()

    exported_specs: list[dict] = []
    contrib_dir = root / "context" / "contributions"
    if contrib_dir.is_dir():
        for path in sorted(contrib_dir.glob("*.md")):
            try:
                meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if str(meta.get("repo") or "").strip() != repo_id:
                continue
            if str(meta.get("visibility") or "public").strip().lower() == "private":
                continue
            name = f"{_slug(str(meta.get('id') or path.stem))}.md"
            out = specs_dir / name
            pub_meta = {
                k: meta[k] for k in ("id", "type", "title", "kind", "number", "state", "url", "updated")
                if k in meta
            }
            payload_text = frontmatter.dumps(pub_meta, body)
            _check_dlp(f"specs/{name}", payload_text)
            if not dry_run:
                _safe_write(out, payload_text, dest)
            exported_specs.append({
                "id": str(meta.get("id") or path.stem),
                "title": str(meta.get("title") or path.stem),
                "path": f"specs/{name}",
            })

    exported_docs: list[dict] = []
    documents_dir = root / "context" / "documents"
    if documents_dir.is_dir():
        for path in sorted(documents_dir.glob("*.md")):
            try:
                meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not _is_opted_in_doc(meta, repo_id, project_id):
                continue
            name = f"{_slug(str(meta.get('id') or path.stem))}.md"
            out = docs_dir / name
            pub_meta = {
                k: meta[k] for k in ("id", "type", "title", "status", "updated", "tags")
                if k in meta
            }
            pub_meta["visibility"] = "public"
            payload_text = frontmatter.dumps(pub_meta, body)
            _check_dlp(f"docs/{name}", payload_text)
            if not dry_run:
                _safe_write(out, payload_text, dest)
            exported_docs.append({
                "id": str(meta.get("id") or path.stem),
                "title": str(meta.get("title") or path.stem),
                "path": f"docs/{name}",
            })

    # Export public repo.md summary, autonomy.toml, opted-in decisions/, roadmap.md, glossary.md, and public repo events.
    repo_md_lines = [
        f"# {repo_meta.get('title') or repo_id}",
        "",
        f"- id: `{repo_id}`",
    ]
    for rk in ("url", "kind", "default_branch", "status", "reach", "trigger", "forge"):
        if repo_meta.get(rk):
            repo_md_lines.append(f"- {rk}: `{repo_meta[rk]}`")
    if repo_meta.get("notes"):
        repo_md_lines += ["", str(repo_meta["notes"]).strip()]
    repo_md_text = "\n".join(repo_md_lines) + "\n"
    _check_dlp("repo.md", repo_md_text)
    if not dry_run:
        _safe_write(dest / "repo.md", repo_md_text, dest)

    def _toml_val(val) -> str:
        if isinstance(val, bool):
            return "true" if val else "false"
        s = str(val or "").replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'

    autonomy_lines = [
        "# Public autonomy policy exported by Stead (no secrets or local host paths).",
        f"repo = {_toml_val(repo_id)}",
        f"trigger = {_toml_val(repo_meta.get('trigger') or 'on-demand')}",
        f"reach = {_toml_val(repo_meta.get('reach') or 'observe')}",
        f"forge = {_toml_val(repo_meta.get('forge') or 'github')}",
        f"checks_isolation = {_toml_val(repo_meta.get('checks_isolation') or 'host')}",
        f"require_tests = {_toml_val(str(repo_meta.get('require_tests') or 'true').lower() in ('1', 'true', 'yes', 'on'))}",
        f"allow_test_edits = {_toml_val(str(repo_meta.get('allow_test_edits') or '').lower() in ('1', 'true', 'yes', 'on'))}",
        f"allow_ci_edits = {_toml_val(str(repo_meta.get('allow_ci_edits') or '').lower() in ('1', 'true', 'yes', 'on'))}",
    ]
    autonomy_text = "\n".join(autonomy_lines) + "\n"
    _check_dlp("autonomy.toml", autonomy_text)
    if not dry_run:
        _safe_write(dest / "autonomy.toml", autonomy_text, dest)

    extra_exported: list[str] = ["repo.md", "autonomy.toml"]
    exported_decisions: list[dict] = []
    decisions_dir = dest / "decisions"
    wrote_glossary = False
    wrote_roadmap = False
    for _doc_path, dmeta, dbody in objects.iter_objects(root, "document"):
        if not _is_opted_in_doc(dmeta, repo_id, project_id):
            continue
        tags = [str(t).strip().lower() for t in (dmeta.get("tags") or [])]
        title_l = str(dmeta.get("title") or "").lower()
        if not wrote_glossary and ("glossary" in tags or "glossary" in title_l):
            glossary_text = dbody.strip() + "\n"
            _check_dlp("glossary.md", glossary_text)
            if not dry_run:
                _safe_write(dest / "glossary.md", glossary_text, dest)
            extra_exported.append("glossary.md")
            wrote_glossary = True
        if not wrote_roadmap and ("roadmap" in tags or "roadmap" in title_l):
            roadmap_text = dbody.strip() + "\n"
            _check_dlp("roadmap.md", roadmap_text)
            if not dry_run:
                _safe_write(dest / "roadmap.md", roadmap_text, dest)
            extra_exported.append("roadmap.md")
            wrote_roadmap = True
        if "decision" in tags or "adr" in tags:
            dname = f"{_slug(str(dmeta.get('id') or _doc_path.stem))}.md"
            pub_dmeta = {
                k: dmeta[k] for k in ("id", "type", "title", "status", "updated", "tags")
                if k in dmeta
            }
            pub_dmeta["visibility"] = "public"
            dec_text = frontmatter.dumps(pub_dmeta, dbody)
            _check_dlp(f"decisions/{dname}", dec_text)
            if not dry_run:
                _ensure_safe_dir(decisions_dir, dest)
                _safe_write(decisions_dir / dname, dec_text, dest)
            rel_dec = f"decisions/{dname}"
            extra_exported.append(rel_dec)
            exported_decisions.append({
                "id": str(dmeta.get("id") or _doc_path.stem),
                "title": str(dmeta.get("title") or _doc_path.stem),
                "path": rel_dec,
            })

    from ctx import events as events_mod
    pub_events = [
        ev for ev in events_mod.read_events(root, visibility="public")
        if str(ev.get("repo") or "").strip() == repo_id
    ]
    if pub_events:
        ev_text = "\n".join(json.dumps(ev, ensure_ascii=False) for ev in pub_events) + "\n"
        _check_dlp("history/events.jsonl", ev_text)
        if not dry_run:
            _ensure_safe_dir(dest / "history", dest)
            _safe_write(dest / "history" / "events.jsonl", ev_text, dest)
        extra_exported.append("history/events.jsonl")

    from ctx import slop as slop_mod
    custom_slop = slop_mod.load_custom_rules(root)
    if custom_slop:
        slop_text = json.dumps(custom_slop, indent=2) + "\n"
        _check_dlp("slop-rules.json", slop_text)
        if not dry_run:
            _safe_write(dest / "slop-rules.json", slop_text, dest)
        extra_exported.append("slop-rules.json")

    current_managed = (
        {s["path"] for s in exported_specs}
        | {d["path"] for d in exported_docs}
        | set(extra_exported)
    )
    _CLEANABLE_EXACT = {
        "repo.md", "autonomy.toml", "glossary.md", "roadmap.md",
        "history/events.jsonl", "slop-rules.json",
    }
    if not dry_run:
        for stale_rel in prior_files - current_managed:
            if not stale_rel.startswith(("specs/", "docs/", "decisions/")) and stale_rel not in _CLEANABLE_EXACT:
                continue
            stale_path = dest / stale_rel
            if stale_path.is_file() and not stale_path.is_symlink():
                if stale_path.resolve().is_relative_to(dest):
                    try:
                        stale_path.unlink()
                    except OSError:
                        pass  # best-effort removal of previously exported file

        _safe_write(
            manifest_path,
            json.dumps({"repo": repo_id, "files": sorted(current_managed)}, indent=2) + "\n",
            dest,
        )

    today = date.today().isoformat()
    index_lines = [
        f"# {repo_meta.get('title') or repo_id} — `.stead/` context",
        "",
        f"Published from Stead on {today}. Contains only public specs and explicitly opted-in documents (`visibility: public` or `publish:stead`).",
        "",
        "## Public specs & contributions",
        "",
    ]
    if exported_specs:
        for item in exported_specs:
            index_lines.append(f"- [{item['title']}]({item['path']})")
    else:
        index_lines.append("- _(none)_")
    index_lines += ["", "## Opted-in public documents", ""]
    if exported_docs:
        for item in exported_docs:
            index_lines.append(f"- [{item['title']}]({item['path']})")
    else:
        index_lines.append("- _(none)_")
    if not dry_run:
        _safe_write(dest / "README.md", "\n".join(index_lines) + "\n", dest)

    return {
        "published": not dry_run,
        "dry_run": bool(dry_run),
        "repo": repo_id,
        "dir": str(dest),
        "specs": len(exported_specs),
        "docs": len(exported_docs),
        "decisions": len(exported_decisions),
        "events": len(pub_events),
        "files": ["README.md"] + extra_exported + [s["path"] for s in exported_specs] + [d["path"] for d in exported_docs],
    }


def hydrate_stead_dir(root: Path, repo_ref: str = "") -> dict:
    """Offline non-destructive hydration of ``<code_path>/.stead/`` files into ``context/``.

    Imports public specs (``specs/*.md``), docs (``docs/*.md``), and decisions
    (``decisions/*.md``) that are not already present in ``context/``. Never
    overwrites existing local context objects and never touches the network.
    """
    repos: list[tuple[Path, dict, str]] = []
    if repo_ref:
        found = objects.find(root, "repo", repo_ref)
        if found is None:
            raise SteadPublishError(f"repo not found: {repo_ref}")
        repos.append(found)
    else:
        repos.extend(objects.iter_objects(root, "repo"))

    imported: list[str] = []
    skipped = 0
    today = date.today().isoformat()
    for _rpath, rmeta, _rbody in repos:
        repo_id = str(rmeta.get("id") or "").strip()
        raw_code = str(rmeta.get("code_path") or "").strip()
        if not repo_id or not raw_code:
            continue
        stead_dir = Path(raw_code) / ".stead"
        if not stead_dir.is_dir() or stead_dir.is_symlink():
            continue
        resolved_stead = stead_dir.resolve()
        sources = (
            (resolved_stead / "specs", "contribution", root / "context" / "contributions"),
            (resolved_stead / "docs", "document", root / "context" / "documents"),
            (resolved_stead / "decisions", "document", root / "context" / "documents"),
        )
        for src_dir, otype, dst_dir in sources:
            if not src_dir.is_dir() or src_dir.is_symlink():
                continue
            for md_file in sorted(src_dir.glob("*.md")):
                if md_file.is_symlink() or not md_file.resolve().is_relative_to(resolved_stead):
                    continue
                try:
                    meta, body = frontmatter.parse(md_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                obj_id = str(meta.get("id") or md_file.stem).strip()
                if not obj_id or objects.find(root, otype, obj_id) is not None:
                    skipped += 1
                    continue
                new_meta = dict(meta)
                new_meta["id"] = obj_id
                new_meta["type"] = otype
                new_meta["title"] = str(new_meta.get("title") or obj_id)
                new_meta["repo"] = repo_id
                new_meta["visibility"] = "public"
                new_meta.setdefault("created", str(new_meta.get("updated") or today))
                new_meta.setdefault("updated", today)
                new_meta["hydrated_from"] = ".stead"
                if otype == "contribution":
                    new_meta.setdefault("kind", "issue")
                    new_meta.setdefault("state", "open")
                elif src_dir.name == "decisions":
                    tags = list(new_meta.get("tags") or [])
                    if "decision" not in [str(t).lower() for t in tags]:
                        tags.append("decision")
                    new_meta["tags"] = tags
                dst_dir.mkdir(parents=True, exist_ok=True)
                stem = _slug(obj_id)
                out_path = dst_dir / f"{stem}.md"
                if out_path.exists():
                    skipped += 1
                    continue
                objects.write_object(root, otype, out_path, new_meta, body)
                imported.append(obj_id)
    return {"ok": True, "imported": imported, "imported_count": len(imported), "skipped": skipped}


_CONTEXT_FOLDERS = (
    ("project", "context/projects"),
    ("task", "context/tasks"),
    ("document", "context/documents"),
    ("meeting", "context/meetings"),
    ("repo", "context/repos"),
    ("contribution", "context/contributions"),
)


def _repo_for_run(root: Path, task_ref: str, project_id: str,
                  contrib_repos: dict[str, str], repo_projects: dict[str, str]) -> str:
    """Resolve the repository ID associated with a factory run via relations."""
    ref = (task_ref or "").strip()
    if ref in contrib_repos:
        return contrib_repos[ref]
    if ref.startswith("repo-"):
        return ref
    proj = (project_id or "").strip()
    if proj:
        for rid, rproj in repo_projects.items():
            if rproj == proj:
                return rid
    return ""


def timeline(root: Path, *, since: str = "", repo: str = "",
             kind: str = "", limit: int = 50,
             include_private: bool = True) -> list[dict]:
    """Chronological timeline across all context objects and factory runs (newest first)."""
    since = (since or "").strip()
    repo = (repo or "").strip()
    kind = (kind or "").strip().lower()
    limit = max(1, min(int(limit or 50), 500))

    contrib_repos: dict[str, str] = {}
    repo_projects: dict[str, str] = {}
    items: list[dict] = []

    for obj_type, rel_dir in _CONTEXT_FOLDERS:
        folder = root / rel_dir
        if not folder.is_dir():
            continue
        for path in folder.glob("*.md"):
            try:
                meta, _body = frontmatter.parse(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            obj_id = str(meta.get("id") or path.stem).strip()
            obj_repo = str(meta.get("repo") or "").strip()
            obj_proj = str(meta.get("project") or "").strip()
            if obj_type == "contribution" and obj_id and obj_repo:
                contrib_repos[obj_id] = obj_repo
            elif obj_type == "repo" and obj_id and obj_proj:
                repo_projects[obj_id] = obj_proj
            default_vis = "public" if obj_type in ("repo", "contribution") else "private"
            vis = str(meta.get("visibility") or default_vis).strip().lower()
            if not include_private and vis != "public":
                continue
            if kind and kind != obj_type:
                continue
            if repo:
                tags = [str(t).strip().lower() for t in (meta.get("tags") or [])]
                if obj_repo != repo and obj_id != repo and f"repo:{repo.lower()}" not in tags:
                    continue
            when = str(meta.get("updated") or meta.get("created") or "").strip()
            if since and when < since:
                continue
            items.append({
                "when": when,
                "type": obj_type,
                "id": obj_id,
                "title": str(meta.get("title") or path.stem),
                "status": str(meta.get("status") or meta.get("state") or ""),
                "repo": obj_repo,
                "project": obj_proj,
                "visibility": vis,
            })

    if (not kind or kind == "run") and include_private:
        conn = None
        try:
            if (root / "state.db").is_file():
                conn = db.connect(root)
                # Filter in Python before limiting so older matching runs for a repo are never dropped.
                rows = conn.execute(
                    "SELECT id, factory, task_ref, project, mode, verdict, created FROM runs "
                    "ORDER BY created DESC"
                ).fetchall()
                matched_runs = 0
                for r in rows:
                    when = str(r["created"] or "")[:10]
                    if since and when < since:
                        continue
                    run_repo = _repo_for_run(
                        root, str(r["task_ref"] or ""), str(r["project"] or ""),
                        contrib_repos, repo_projects,
                    )
                    if repo and run_repo != repo:
                        continue
                    items.append({
                        "when": str(r["created"] or ""),
                        "type": "run",
                        "id": str(r["id"]),
                        "title": f"{r['factory']} ({r['task_ref'] or r['mode']})",
                        "status": str(r["verdict"] or ""),
                        "repo": run_repo,
                        "project": str(r["project"] or ""),
                    })
                    matched_runs += 1
                    if matched_runs >= limit:
                        break
        except Exception:
            pass  # runs table may be unavailable on an uninitialized store
        finally:
            if conn is not None:
                conn.close()

    if not kind or kind == "event":
        from ctx import events as events_mod
        ev_vis = None if include_private else "public"
        for idx, ev in enumerate(events_mod.read_events(root, visibility=ev_vis)):
            when = str(ev.get("timestamp") or "")
            if since and when[:10] < since:
                continue
            ev_repo = str(ev.get("repo") or "").strip()
            if repo and ev_repo != repo:
                continue
            ev_kind = str(ev.get("kind") or "event")
            ev_target = str(ev.get("target") or f"event-{idx}")
            items.append({
                "when": when,
                "type": "event",
                "id": f"{ev_kind}:{ev_target}",
                "title": str(ev.get("summary") or f"{ev_kind} {ev_target}").strip(),
                "status": ev_kind,
                "repo": ev_repo,
                "project": "",
            })

    items.sort(key=lambda x: (x.get("when") or "", x.get("id") or ""), reverse=True)
    return items[:limit]
