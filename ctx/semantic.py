"""Optional zero-dependency hybrid semantic search over Stead's Markdown store.

SQLite FTS5 BM25 remains the default. When opt-in embeddings are configured
(local Ollama ``/api/embeddings`` or OpenAI-compatible ``/v1/embeddings``),
vectors are cached in a rebuildable ``object_embeddings`` table inside
``state.db`` and blended with BM25 scores via pure-Python cosine similarity.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ctx import config, db, models, objects, search

EMBEDDING_PROVIDERS = ("ollama", "openai", "custom")
DEFAULT_URLS = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "https://api.openai.com/v1",
}
DEFAULT_MODELS = {
    "ollama": "nomic-embed-text",
    "openai": "text-embedding-3-small",
}

EmbedFn = Callable[[str], list[float]]


class SemanticError(Exception):
    """Raised when embeddings configuration or indexing fails."""


def load_embeddings_config(root: Path) -> dict:
    raw = config.read_raw(root).get("embeddings")
    if not isinstance(raw, dict):
        return {
            "enabled": False,
            "provider": "ollama",
            "model": DEFAULT_MODELS["ollama"],
            "base_url": DEFAULT_URLS["ollama"],
            "key_env": "OPENAI_API_KEY",
        }
    provider = str(raw.get("provider") or "ollama").strip().lower()
    if provider not in EMBEDDING_PROVIDERS:
        provider = "ollama"
    return {
        "enabled": bool(raw.get("enabled")),
        "provider": provider,
        "model": str(raw.get("model") or DEFAULT_MODELS.get(provider, "")).strip(),
        "base_url": str(raw.get("base_url") or DEFAULT_URLS.get(provider, "")).strip().rstrip("/"),
        "key_env": str(raw.get("key_env") or "OPENAI_API_KEY").strip(),
    }


def _indexed_count(root: Path, model_name: str = "") -> int:
    db_path = root / "state.db"
    if not db_path.is_file():
        return 0
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='object_embeddings'"
        ).fetchone()
        if not row:
            return 0
        if model_name:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM object_embeddings WHERE model = ?",
                (model_name,),
            ).fetchone()
        else:
            cnt = conn.execute("SELECT COUNT(*) FROM object_embeddings").fetchone()
        return int(cnt[0]) if cnt else 0
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def public_embeddings_config(root: Path) -> dict:
    cfg = load_embeddings_config(root)
    key_env = cfg["key_env"]
    return {
        "enabled": cfg["enabled"],
        "provider": cfg["provider"],
        "model": cfg["model"],
        "base_url": cfg["base_url"],
        "key_env": key_env,
        "key_set": bool(os.environ.get(key_env, "").strip()) if cfg["provider"] != "ollama" else True,
        "indexed_count": _indexed_count(root, cfg["model"]),
        "providers": list(EMBEDDING_PROVIDERS),
    }


def save_embeddings_config(
    root: Path,
    *,
    enabled: bool | None = None,
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    key_env: str | None = None,
) -> dict:
    cur = load_embeddings_config(root)
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if provider is not None:
        prov = provider.strip().lower()
        if prov not in EMBEDDING_PROVIDERS:
            raise SemanticError(f"invalid embeddings provider {provider!r}")
        cur["provider"] = prov
        if base_url is None and prov in DEFAULT_URLS:
            cur["base_url"] = DEFAULT_URLS[prov]
        if model is None and prov in DEFAULT_MODELS:
            cur["model"] = DEFAULT_MODELS[prov]
    if model is not None and model.strip():
        cur["model"] = model.strip()
    if base_url is not None:
        cleaned = base_url.strip().rstrip("/")
        if cleaned:
            try:
                models._check_url(cleaned)
            except models.ModelError as exc:
                raise SemanticError(str(exc)) from exc
            cur["base_url"] = cleaned
    if key_env is not None and key_env.strip():
        cur["key_env"] = key_env.strip()
    config.save_blocks(root, embeddings=cur)
    return public_embeddings_config(root)


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS object_embeddings (
            rel_path TEXT PRIMARY KEY,
            model    TEXT NOT NULL,
            updated  TEXT NOT NULL,
            vector   TEXT NOT NULL
        )
        """
    )


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Pure-Python cosine similarity in [-1.0, 1.0]."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=False):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        na += fx * fx
        nb += fy * fy
    denom = math.sqrt(na) * math.sqrt(nb)
    return (dot / denom) if denom > 0.0 else 0.0


def embed_text(root: Path, text: str, *, embed_fn: EmbedFn | None = None, timeout: float = 15.0) -> list[float]:
    """Compute an embedding vector using the configured provider or injected ``embed_fn``."""
    if embed_fn is not None:
        return [float(x) for x in embed_fn(text)]
    cfg = load_embeddings_config(root)
    base = cfg["base_url"] or DEFAULT_URLS.get(cfg["provider"], "")
    if not base:
        raise SemanticError("embeddings base_url is required")
    try:
        safe_base = models._check_url(base)
    except models.ModelError as exc:
        raise SemanticError(str(exc)) from exc

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg["provider"] == "ollama":
        url = safe_base.removesuffix("/v1") + "/api/embeddings"
        payload = {"model": cfg["model"], "prompt": text[:8000]}
    else:
        url = safe_base + ("/embeddings" if safe_base.endswith("/v1") else "/v1/embeddings")
        payload = {"model": cfg["model"], "input": text[:8000]}
        key = os.environ.get(cfg["key_env"], "").strip()
        if key:
            headers["Authorization"] = f"Bearer {key}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, ValueError, TimeoutError) as exc:
        raise SemanticError(f"embedding request failed: {exc}") from exc

    if isinstance(data, dict) and isinstance(data.get("embedding"), list):
        return [float(x) for x in data["embedding"]]
    if isinstance(data, dict) and isinstance(data.get("data"), list) and data["data"]:
        first = data["data"][0]
        if isinstance(first, dict) and isinstance(first.get("embedding"), list):
            return [float(x) for x in first["embedding"]]
    raise SemanticError("embedding provider returned unexpected response shape")


def index_embeddings(
    root: Path,
    *,
    force: bool = False,
    embed_fn: EmbedFn | None = None,
) -> dict:
    """Populate or refresh ``object_embeddings`` in ``state.db`` for all Markdown objects."""
    cfg = load_embeddings_config(root)
    if not cfg["enabled"] and embed_fn is None:
        raise SemanticError("embeddings are disabled. Enable them first in Settings or `stead context embeddings set --enable`.")
    db.require_db(root)
    conn = db.connect(root)
    indexed = 0
    skipped = 0
    total = 0
    try:
        _ensure_table(conn)
        existing = {
            r[0]: (r[1], r[2])
            for r in conn.execute("SELECT rel_path, model, updated FROM object_embeddings").fetchall()
        }
        for otype in objects.TYPE_DIRS:
            for path, meta, body in objects.iter_objects(root, otype):
                total += 1
                rel = path.relative_to(root).as_posix()
                updated = str(meta.get("updated") or "")
                prev = existing.get(rel)
                if not force and prev == (cfg["model"], updated):
                    skipped += 1
                    continue
                text = f"{meta.get('title') or path.stem}\n\n{body}".strip()
                vec = embed_text(root, text, embed_fn=embed_fn)
                conn.execute(
                    "INSERT OR REPLACE INTO object_embeddings (rel_path, model, updated, vector) VALUES (?, ?, ?, ?)",
                    (rel, cfg["model"], updated, json.dumps(vec)),
                )
                indexed += 1
        conn.commit()
    finally:
        conn.close()
    return {
        "ok": True,
        "model": cfg["model"],
        "indexed": indexed,
        "skipped": skipped,
        "total": total,
    }


def hybrid_search(
    root: Path,
    query: str,
    *,
    repo: str | None = None,
    limit: int = 20,
    include_private: bool = True,
    embed_fn: EmbedFn | None = None,
) -> list[dict]:
    """Blend BM25 lexical search with cosine similarity over cached embeddings.

    Falls back gracefully to pure BM25 when embeddings are disabled or unavailable.
    """
    raw_lexical = search.search(root, query, repo=repo)
    lexical = [
        item for item in raw_lexical
        if include_private or str(item.get("visibility") or "private") == "public"
    ][:max(limit * 2, 40)]
    cfg = load_embeddings_config(root)
    if not cfg["enabled"] and embed_fn is None:
        return lexical[:limit]
    if _indexed_count(root, cfg["model"]) == 0:
        return lexical[:limit]
    try:
        q_vec = embed_text(root, query, embed_fn=embed_fn)
    except SemanticError:
        return lexical[:limit]

    conn = db.connect(root)
    sem_scores: dict[str, float] = {}
    try:
        _ensure_table(conn)
        rows = conn.execute(
            "SELECT rel_path, vector FROM object_embeddings WHERE model = ?",
            (cfg["model"],),
        ).fetchall()
        for rel_path, vec_json in rows:
            try:
                vec = json.loads(vec_json)
            except ValueError:
                continue
            sim = cosine_similarity(q_vec, vec)
            if sim > 0.0:
                sem_scores[str(rel_path)] = sim
    finally:
        conn.close()

    if not sem_scores:
        return lexical[:limit]

    by_path: dict[str, dict] = {}
    for rank, item in enumerate(lexical):
        p = str(item.get("path") or "")
        lex_norm = 1.0 / (1.0 + rank)
        by_path[p] = {**item, "_lex": lex_norm, "_sem": sem_scores.get(p, 0.0)}

    # Add top semantic-only matches that BM25 missed
    for rel_path, sim in sorted(sem_scores.items(), key=lambda kv: kv[1], reverse=True)[:limit]:
        if rel_path in by_path:
            continue
        full_path = root / rel_path
        if not full_path.is_file():
            continue
        from ctx import frontmatter
        try:
            meta, body = frontmatter.parse(full_path.read_text(encoding="utf-8"))
        except OSError:
            continue
        vis = str(meta.get("visibility") or ("public" if rel_path.startswith(("context/repos/", "context/contributions/")) else "private"))
        if not include_private and vis != "public":
            continue
        if repo and meta.get("repo") != repo and meta.get("id") != repo:
            continue
        by_path[rel_path] = {
            "id": str(meta.get("id") or full_path.stem),
            "type": str(meta.get("type") or "document"),
            "title": str(meta.get("title") or full_path.stem),
            "path": rel_path,
            "repo": str(meta.get("repo") or ""),
            "visibility": vis,
            "snippet": body.strip().replace("\n", " ")[:180],
            "_lex": 0.0,
            "_sem": sim,
        }

    ranked = []
    for item in by_path.values():
        lex = float(item.pop("_lex", 0.0))
        sem = float(item.pop("_sem", 0.0))
        score = round(0.55 * lex + 0.45 * sem, 4)
        ranked.append({**item, "hybrid_score": score, "semantic_score": round(sem, 4)})
    ranked.sort(key=lambda r: r["hybrid_score"], reverse=True)
    return ranked[:limit]
