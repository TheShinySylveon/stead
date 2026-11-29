"""Publish a repo's opted-in ``.stead/`` directory and build a global timeline (#65).

Public/private boundary for ``publish_stead_dir``:
- Exports public contributions (issues/PRs) linked to the repo into ``.stead/specs/``.
- Exports ONLY documents explicitly opted in with ``visibility: public`` or tag
  ``publish:stead`` into ``.stead/docs/``.
- Never copies private documents, meetings, strategy notes, or secrets.
- Never pushes to git — writes clean markdown files for human inspection/commit.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from ctx import db, frontmatter, objects


class SteadPublishError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def _slug(text: str, fallback: str = "item") -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or fallback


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


def publish_stead_dir(root: Path, repo_ref: str, *,
                      target_dir: Path | None = None) -> dict:
    """Export a repo's opted-in public context into ``<code_path>/.stead/``."""
    found = objects.find(root, "repo", repo_ref)
    if found is None:
        raise SteadPublishError(f"repo not found: {repo_ref}")
    _repo_path, repo_meta, _repo_body = found
    repo_id = str(repo_meta.get("id") or repo_ref)
    project_id = str(repo_meta.get("project") or "").strip()

    if target_dir is not None:
        dest = Path(target_dir).resolve()
    else:
        code = Path(repo_meta.get("code_path") or "")
        if not repo_meta.get("code_path") or not code.is_dir():
            raise SteadPublishError(
                "set the repo code_path to a local checkout (or pass --dir) before publishing .stead/")
        dest = (code.resolve() / ".stead")

    specs_dir = dest / "specs"
    docs_dir = dest / "docs"
    specs_dir.mkdir(parents=True, exist_ok=True)
    docs_dir.mkdir(parents=True, exist_ok=True)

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
            out.write_text(frontmatter.dumps(pub_meta, body), encoding="utf-8")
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
            out.write_text(frontmatter.dumps(pub_meta, body), encoding="utf-8")
            exported_docs.append({
                "id": str(meta.get("id") or path.stem),
                "title": str(meta.get("title") or path.stem),
                "path": f"docs/{name}",
            })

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
    (dest / "README.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")

    return {
        "published": True,
        "repo": repo_id,
        "dir": str(dest),
        "specs": len(exported_specs),
        "docs": len(exported_docs),
        "files": ["README.md"] + [s["path"] for s in exported_specs] + [d["path"] for d in exported_docs],
    }


_CONTEXT_FOLDERS = (
    ("project", "context/projects"),
    ("task", "context/tasks"),
    ("document", "context/documents"),
    ("meeting", "context/meetings"),
    ("repo", "context/repos"),
    ("contribution", "context/contributions"),
)


def timeline(root: Path, *, since: str = "", repo: str = "",
             kind: str = "", limit: int = 50) -> list[dict]:
    """Chronological timeline across all context objects and factory runs (newest first)."""
    since = (since or "").strip()
    repo = (repo or "").strip()
    kind = (kind or "").strip().lower()
    limit = max(1, min(int(limit or 50), 500))

    items: list[dict] = []
    for obj_type, rel_dir in _CONTEXT_FOLDERS:
        if kind and kind != obj_type:
            continue
        folder = root / rel_dir
        if not folder.is_dir():
            continue
        for path in folder.glob("*.md"):
            try:
                meta, _body = frontmatter.parse(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if repo:
                obj_repo = str(meta.get("repo") or "").strip()
                obj_id = str(meta.get("id") or "").strip()
                tags = [str(t).strip().lower() for t in (meta.get("tags") or [])]
                if obj_repo != repo and obj_id != repo and f"repo:{repo.lower()}" not in tags:
                    continue
            when = str(meta.get("updated") or meta.get("created") or "").strip()
            if since and when < since:
                continue
            items.append({
                "when": when,
                "type": obj_type,
                "id": str(meta.get("id") or path.stem),
                "title": str(meta.get("title") or path.stem),
                "status": str(meta.get("status") or meta.get("state") or ""),
                "repo": str(meta.get("repo") or ""),
                "project": str(meta.get("project") or ""),
            })

    if not kind or kind == "run":
        conn = None
        try:
            if (root / "state.db").is_file():
                conn = db.connect(root)
                rows = conn.execute(
                    "SELECT id, factory, task_ref, mode, verdict, created FROM runs "
                    "ORDER BY created DESC LIMIT ?", (limit,)
                ).fetchall()
                for r in rows:
                    when = str(r["created"] or "")[:10]
                    if since and when < since:
                        continue
                    if repo and repo not in str(r["task_ref"] or ""):
                        continue
                    items.append({
                        "when": str(r["created"] or ""),
                        "type": "run",
                        "id": str(r["id"]),
                        "title": f"{r['factory']} ({r['task_ref'] or r['mode']})",
                        "status": str(r["verdict"] or ""),
                        "repo": "",
                        "project": "",
                    })
        except Exception:
            pass
        finally:
            if conn is not None:
                conn.close()

    items.sort(key=lambda x: (x.get("when") or "", x.get("id") or ""), reverse=True)
    return items[:limit]
