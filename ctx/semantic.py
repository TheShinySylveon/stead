"""Optional hybrid semantic + GraphRAG search over Stead's Markdown store.

SQLite FTS5 BM25 remains the default with zero required third-party packages.
When opt-in embeddings are configured (local Ollama ``/api/embeddings``,
OpenAI-compatible ``/v1/embeddings``, or optional ``stead[rag]`` local
``fastembed``), Markdown documents are split into heading-aware chunks, packed
as compact IEEE 754 float32 BLOBs in ``object_embedding_chunks`` inside
``state.db``, and fused with BM25 ranks and 1-hop relation graph boosts via
Reciprocal Rank Fusion (RRF).
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import struct
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ctx import config, db, frontmatter, models, objects, search

EMBEDDING_PROVIDERS = ("ollama", "openai", "fastembed", "custom")
DEFAULT_URLS = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "https://api.openai.com/v1",
}
DEFAULT_MODELS = {
    "ollama": "nomic-embed-text",
    "openai": "text-embedding-3-small",
    "fastembed": "BAAI/bge-small-en-v1.5",
}

RRF_K = 60
GRAPH_BOOST = 0.025

_HEADING_RE = re.compile(r"^(#{2,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")

_FASTEMBED_CACHE: dict[str, object] = {}
_FASTEMBED_LOCK = threading.Lock()

EmbedFn = Callable[[str], list[float]]


class SemanticError(Exception):
    """Raised when embeddings configuration or indexing fails."""


def pack_vector(vec: list[float]) -> bytes:
    """Pack a float vector into compact little-endian IEEE 754 float32 bytes."""
    if not vec:
        return b""
    return struct.pack(f"<{len(vec)}f", *(float(x) for x in vec))


def unpack_vector(raw: bytes | bytearray | memoryview | str) -> list[float]:
    """Unpack float32 bytes or legacy JSON vector strings/bytes into ``list[float]``."""
    if isinstance(raw, memoryview):
        raw = raw.tobytes()
    elif isinstance(raw, bytearray):
        raw = bytes(raw)
    if isinstance(raw, str):
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError("vector JSON must be a list")
        return [float(x) for x in data]
    if isinstance(raw, bytes):
        if not raw:
            return []
        if raw.lstrip().startswith(b"["):
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, list):
                raise ValueError("vector JSON must be a list")
            return [float(x) for x in data]
        if len(raw) % 4 != 0:
            raise ValueError(f"invalid float32 vector byte length: {len(raw)}")
        count = len(raw) // 4
        return list(struct.unpack(f"<{count}f", raw))
    raise ValueError(f"unsupported vector payload type: {type(raw).__name__}")


def _split_paragraphs(sec_lines: list[tuple[int, str]]) -> list[tuple[int, int, list[tuple[int, str]]]]:
    """Group non-blank section lines into paragraphs with 1-based line spans."""
    paragraphs: list[tuple[int, int, list[tuple[int, str]]]] = []
    buf: list[tuple[int, str]] = []
    for lno, text in sec_lines:
        if not text.strip():
            if buf:
                paragraphs.append((buf[0][0], buf[-1][0], buf))
                buf = []
        else:
            buf.append((lno, text))
    if buf:
        paragraphs.append((buf[0][0], buf[-1][0], buf))
    return paragraphs


def _emit_oversized_paragraph(
    para_lines: list[tuple[int, str]],
    budget: int,
) -> list[tuple[int, int, str]]:
    """Split a single paragraph larger than ``budget`` into line/character windows."""
    windows: list[tuple[int, int, str]] = []
    cur_lines: list[str] = []
    cur_start: int | None = None
    cur_end = 1
    cur_len = 0

    def _flush() -> None:
        nonlocal cur_lines, cur_start, cur_len
        if cur_lines and cur_start is not None:
            windows.append((cur_start, cur_end, "\n".join(cur_lines)))
        cur_lines = []
        cur_start = None
        cur_len = 0

    for lno, line in para_lines:
        if len(line) > budget:
            _flush()
            for offset in range(0, len(line), budget):
                piece = line[offset:offset + budget]
                if piece.strip():
                    windows.append((lno, lno, piece))
            continue
        added = len(line) + (1 if cur_lines else 0)
        if cur_lines and cur_len + added > budget:
            _flush()
        if cur_start is None:
            cur_start = lno
        cur_lines.append(line)
        cur_end = lno
        cur_len += len(line) + (1 if len(cur_lines) > 1 else 0)
    _flush()
    return windows


def _chunk_oversized_section(
    heading: str,
    sec_lines: list[tuple[int, str]],
    win_prefix: str,
    budget: int,
    chunks: list[dict],
) -> None:
    paragraphs = _split_paragraphs(sec_lines)
    win_parts: list[str] = []
    win_start: int | None = None
    win_end = sec_lines[0][0]
    win_len = 0

    def _flush() -> None:
        nonlocal win_parts, win_start, win_len
        if win_parts and win_start is not None:
            body_part = "\n\n".join(win_parts)
            chunks.append({
                "chunk_index": len(chunks),
                "section": heading,
                "start_line": win_start,
                "end_line": win_end,
                "text": (win_prefix + body_part).strip(),
            })
        win_parts = []
        win_start = None
        win_len = 0

    for p_start, p_end, p_lines in paragraphs:
        p_text = "\n".join(txt for _, txt in p_lines)
        if len(p_text) > budget:
            _flush()
            for sub_start, sub_end, sub_text in _emit_oversized_paragraph(p_lines, budget):
                chunks.append({
                    "chunk_index": len(chunks),
                    "section": heading,
                    "start_line": sub_start,
                    "end_line": sub_end,
                    "text": (win_prefix + sub_text).strip(),
                })
            continue
        sep_len = 2 if win_parts else 0
        if win_parts and win_len + sep_len + len(p_text) > budget:
            _flush()
        if win_start is None:
            win_start = p_start
        win_parts.append(p_text)
        win_end = p_end
        win_len += (2 if len(win_parts) > 1 else 0) + len(p_text)
    _flush()


def chunk_markdown(title: str, body: str, *, max_chars: int = 2400) -> list[dict]:
    """Split Markdown into heading-aware chunks on ``^##+\\s+`` boundaries.

    Falls back to paragraph windows (and line/character windows if a single
    paragraph exceeds ``max_chars``) so documents larger than 8 KB are fully
    indexed without truncation.
    """
    clean_title = (title or "").strip()
    limit = max(64, int(max_chars))
    raw_lines = (body or "").splitlines()
    if not raw_lines:
        if not clean_title:
            return []
        return [{
            "chunk_index": 0,
            "section": clean_title,
            "start_line": 1,
            "end_line": 1,
            "text": clean_title,
        }]

    sections: list[tuple[str, list[tuple[int, str]]]] = []
    cur_heading = clean_title
    cur_lines: list[tuple[int, str]] = []
    in_fence = False

    for idx, line in enumerate(raw_lines, start=1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            cur_lines.append((idx, line))
            continue
        if not in_fence:
            m = _HEADING_RE.match(line)
            if m:
                if any(txt.strip() for _, txt in cur_lines):
                    sections.append((cur_heading, cur_lines))
                cur_heading = m.group(2).strip()
                cur_lines = [(idx, line)]
                continue
        cur_lines.append((idx, line))

    if any(txt.strip() for _, txt in cur_lines):
        sections.append((cur_heading, cur_lines))

    if not sections:
        if not clean_title:
            return []
        return [{
            "chunk_index": 0,
            "section": clean_title,
            "start_line": 1,
            "end_line": 1,
            "text": clean_title,
        }]

    chunks: list[dict] = []
    for heading, sec_lines in sections:
        while sec_lines and not sec_lines[0][1].strip():
            sec_lines.pop(0)
        while sec_lines and not sec_lines[-1][1].strip():
            sec_lines.pop()
        if not sec_lines:
            continue

        sec_text = "\n".join(txt for _, txt in sec_lines)
        if clean_title and heading and heading != clean_title:
            prefix = f"{clean_title}\n"
        elif clean_title and not sec_text.lstrip().startswith(clean_title):
            prefix = f"{clean_title}\n\n"
        else:
            prefix = ""

        if len(prefix) + len(sec_text) <= limit:
            chunks.append({
                "chunk_index": len(chunks),
                "section": heading,
                "start_line": sec_lines[0][0],
                "end_line": sec_lines[-1][0],
                "text": (prefix + sec_text).strip(),
            })
            continue

        if clean_title and heading and heading != clean_title:
            win_prefix = f"{clean_title} — {heading}\n\n"
        elif heading:
            win_prefix = f"{heading}\n\n"
        else:
            win_prefix = ""
        if len(win_prefix) >= limit - 32:
            win_prefix = ""
        budget = max(64, limit - len(win_prefix))
        _chunk_oversized_section(heading, sec_lines, win_prefix, budget, chunks)

    return chunks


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
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('object_embedding_chunks', 'object_embeddings')"
            ).fetchall()
        }
        if not tables:
            return 0
        if len(tables) == 2:
            if model_name:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM ("
                    "SELECT DISTINCT rel_path FROM object_embedding_chunks WHERE model = ? "
                    "UNION "
                    "SELECT DISTINCT rel_path FROM object_embeddings WHERE model = ?"
                    ")",
                    (model_name, model_name),
                ).fetchone()
            else:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM ("
                    "SELECT DISTINCT rel_path FROM object_embedding_chunks "
                    "UNION "
                    "SELECT DISTINCT rel_path FROM object_embeddings"
                    ")"
                ).fetchone()
            return int(cnt[0]) if cnt else 0
        tbl = next(iter(tables))
        if model_name:
            cnt = conn.execute(
                f"SELECT COUNT(DISTINCT rel_path) FROM {tbl} WHERE model = ?",
                (model_name,),
            ).fetchone()
        else:
            cnt = conn.execute(f"SELECT COUNT(DISTINCT rel_path) FROM {tbl}").fetchone()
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
        "key_set": (
            True
            if cfg["provider"] in ("ollama", "fastembed")
            else bool(os.environ.get(key_env, "").strip())
        ),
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
        if base_url is None:
            if prov in DEFAULT_URLS:
                cur["base_url"] = DEFAULT_URLS[prov]
            elif prov == "fastembed":
                cur["base_url"] = ""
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
            vector   BLOB NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS object_embedding_chunks (
            rel_path    TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            section     TEXT NOT NULL DEFAULT '',
            start_line  INTEGER NOT NULL DEFAULT 1,
            end_line    INTEGER NOT NULL DEFAULT 1,
            model       TEXT NOT NULL,
            updated     TEXT NOT NULL,
            vector      BLOB NOT NULL,
            PRIMARY KEY (rel_path, chunk_index)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_embedding_chunks_model ON object_embedding_chunks(model)"
    )


def remove_embeddings_for_path(root: Path, rel_path: str) -> None:
    """Remove cached embedding chunks and legacy rows for ``rel_path``."""
    db_file = db.db_path(root)
    if not db_file.is_file() or not rel_path:
        return
    norm = rel_path.replace("\\", "/")
    conn = db.connect(root)
    try:
        for tbl in ("object_embedding_chunks", "object_embeddings"):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (tbl,),
            ).fetchone()
            if exists:
                conn.execute(f"DELETE FROM {tbl} WHERE rel_path = ?", (norm,))
        conn.commit()
    except sqlite3.Error:
        pass  # best-effort cleanup when embeddings tables are absent or locked
    finally:
        conn.close()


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


def _embed_fastembed(model_name: str, text: str) -> list[float]:
    try:
        import fastembed  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SemanticError(
            "fastembed is not installed; install `stead[rag]` or choose ollama/openai"
        ) from exc
    resolved = model_name or DEFAULT_MODELS["fastembed"]
    with _FASTEMBED_LOCK:
        embedder = _FASTEMBED_CACHE.get(resolved)
        if embedder is None:
            embedder = fastembed.TextEmbedding(model_name=resolved)
            _FASTEMBED_CACHE[resolved] = embedder
    try:
        vectors = list(embedder.embed([text]))
    except Exception as exc:
        raise SemanticError(f"fastembed embedding failed: {exc}") from exc
    if not vectors:
        raise SemanticError("fastembed returned no embedding vectors")
    first = vectors[0]
    if hasattr(first, "tolist"):
        first = first.tolist()
    return [float(x) for x in first]


def embed_text(root: Path, text: str, *, embed_fn: EmbedFn | None = None, timeout: float = 15.0) -> list[float]:
    """Compute an embedding vector using the configured provider or injected ``embed_fn``."""
    if embed_fn is not None:
        return [float(x) for x in embed_fn(text)]
    cfg = load_embeddings_config(root)
    if cfg["provider"] == "fastembed":
        return _embed_fastembed(cfg["model"], text)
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
    """Populate or refresh chunked float32 embeddings in ``state.db`` for all Markdown objects."""
    cfg = load_embeddings_config(root)
    if not cfg["enabled"] and embed_fn is None:
        raise SemanticError(
            "embeddings are disabled. Enable them first in Settings or `stead context embeddings set --enable`."
        )
    db.require_db(root)
    conn = db.connect(root)
    indexed = 0
    skipped = 0
    total = 0
    chunks_indexed = 0
    seen_paths: set[str] = set()
    try:
        _ensure_table(conn)
        existing = {
            str(r[0]): (str(r[1]), str(r[2]))
            for r in conn.execute(
                "SELECT rel_path, model, updated FROM object_embedding_chunks WHERE chunk_index = 0"
            ).fetchall()
        }
        for otype in objects.TYPE_DIRS:
            for path, meta, body in objects.iter_objects(root, otype):
                total += 1
                rel = path.relative_to(root).as_posix()
                seen_paths.add(rel)
                updated = str(meta.get("updated") or "")
                prev = existing.get(rel)
                if not force and prev == (cfg["model"], updated):
                    skipped += 1
                    continue
                title = str(meta.get("title") or path.stem)
                chunks = chunk_markdown(title, body)
                if not chunks:
                    chunks = [{
                        "chunk_index": 0,
                        "section": title,
                        "start_line": 1,
                        "end_line": 1,
                        "text": title,
                    }]
                conn.execute("DELETE FROM object_embedding_chunks WHERE rel_path = ?", (rel,))
                first_blob: bytes | None = None
                for ch in chunks:
                    vec = embed_text(root, ch["text"], embed_fn=embed_fn)
                    blob = pack_vector(vec)
                    if first_blob is None:
                        first_blob = blob
                    conn.execute(
                        "INSERT INTO object_embedding_chunks "
                        "(rel_path, chunk_index, section, start_line, end_line, model, updated, vector) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            rel,
                            int(ch["chunk_index"]),
                            str(ch["section"]),
                            int(ch["start_line"]),
                            int(ch["end_line"]),
                            cfg["model"],
                            updated,
                            sqlite3.Binary(blob),
                        ),
                    )
                    chunks_indexed += 1
                if first_blob is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO object_embeddings (rel_path, model, updated, vector) "
                        "VALUES (?, ?, ?, ?)",
                        (rel, cfg["model"], updated, sqlite3.Binary(first_blob)),
                    )
                indexed += 1

        # Prune embeddings for deleted files no longer on disk.
        stored_paths = {
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT rel_path FROM object_embedding_chunks "
                "UNION SELECT DISTINCT rel_path FROM object_embeddings"
            ).fetchall()
        }
        stale_paths = stored_paths - seen_paths
        for sp in stale_paths:
            conn.execute("DELETE FROM object_embedding_chunks WHERE rel_path = ?", (sp,))
            conn.execute("DELETE FROM object_embeddings WHERE rel_path = ?", (sp,))
        conn.commit()
    finally:
        conn.close()
    return {
        "ok": True,
        "model": cfg["model"],
        "indexed": indexed,
        "skipped": skipped,
        "total": total,
        "chunks": chunks_indexed,
    }


def _try_load_sqlite_vec(conn: sqlite3.Connection) -> bool:
    """Best-effort load optional ``sqlite_vec`` extension for C-accelerated cosine distance."""
    try:
        import sqlite_vec  # type: ignore[import-not-found]
    except ImportError:
        return False
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except (AttributeError, sqlite3.Error, OSError):
        return False


def _query_semantic_scores(
    conn: sqlite3.Connection,
    model_name: str,
    q_vec: list[float],
) -> dict[str, tuple[float, str, int, int]]:
    """Return best ``(similarity, section, start_line, end_line)`` per ``rel_path``."""
    best: dict[str, tuple[float, str, int, int]] = {}
    q_blob = pack_vector(q_vec)
    dim_bytes = len(q_blob)

    vec_accelerated = False
    if dim_bytes > 0 and _try_load_sqlite_vec(conn):
        try:
            rows = conn.execute(
                "SELECT rel_path, section, start_line, end_line, "
                "(1.0 - vec_distance_cosine(vector, ?)) AS sim "
                "FROM object_embedding_chunks "
                "WHERE model = ? AND typeof(vector) = 'blob' AND length(vector) = ?",
                (sqlite3.Binary(q_blob), model_name, dim_bytes),
            ).fetchall()
            for rel_path, section, start_line, end_line, sim_val in rows:
                sim = float(sim_val) if sim_val is not None else 0.0
                if sim <= 0.0:
                    continue
                key = str(rel_path)
                prev = best.get(key)
                if prev is None or sim > prev[0]:
                    best[key] = (sim, str(section or ""), int(start_line or 1), int(end_line or 1))
            vec_accelerated = True
        except sqlite3.Error:
            vec_accelerated = False

    if not vec_accelerated:
        rows = conn.execute(
            "SELECT rel_path, section, start_line, end_line, vector "
            "FROM object_embedding_chunks WHERE model = ?",
            (model_name,),
        ).fetchall()
        for rel_path, section, start_line, end_line, raw_vec in rows:
            try:
                vec = unpack_vector(raw_vec)
            except (ValueError, TypeError):
                continue
            sim = cosine_similarity(q_vec, vec)
            if sim <= 0.0:
                continue
            key = str(rel_path)
            prev = best.get(key)
            if prev is None or sim > prev[0]:
                best[key] = (sim, str(section or ""), int(start_line or 1), int(end_line or 1))
    else:
        # Handle any non-blob legacy rows stored in object_embedding_chunks.
        rows = conn.execute(
            "SELECT rel_path, section, start_line, end_line, vector "
            "FROM object_embedding_chunks WHERE model = ? AND typeof(vector) != 'blob'",
            (model_name,),
        ).fetchall()
        for rel_path, section, start_line, end_line, raw_vec in rows:
            try:
                vec = unpack_vector(raw_vec)
            except (ValueError, TypeError):
                continue
            sim = cosine_similarity(q_vec, vec)
            if sim <= 0.0:
                continue
            key = str(rel_path)
            prev = best.get(key)
            if prev is None or sim > prev[0]:
                best[key] = (sim, str(section or ""), int(start_line or 1), int(end_line or 1))

    # Backward compatibility: include any legacy object_embeddings rows not in chunks table.
    legacy_rows = conn.execute(
        "SELECT rel_path, vector FROM object_embeddings WHERE model = ?",
        (model_name,),
    ).fetchall()
    for rel_path, raw_vec in legacy_rows:
        key = str(rel_path)
        if key in best:
            continue
        try:
            vec = unpack_vector(raw_vec)
        except (ValueError, TypeError):
            continue
        sim = cosine_similarity(q_vec, vec)
        if sim > 0.0:
            best[key] = (sim, "", 1, 1)

    return best


def _object_visibility(rel_path: str, meta: dict) -> str:
    default_vis = "public" if rel_path.startswith(("context/repos/", "context/contributions/")) else "private"
    return str(meta.get("visibility") or default_vis).strip().lower()


def _matches_repo(meta: dict, body: str, repo_filter: str | None, repo_id: str | None) -> bool:
    if not repo_filter:
        return True
    oid = str(meta.get("id") or "")
    otype = str(meta.get("type") or "")
    if otype == "repo":
        return oid == (repo_id or repo_filter)
    refs = search._repo_refs(meta, body)
    return bool((repo_id and repo_id in refs) or (repo_filter in refs))


def _load_disk_object(
    root: Path,
    rel_path: str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
) -> tuple[dict, str, str] | None:
    full_path = root / rel_path
    if not full_path.is_file():
        return None
    try:
        meta, body = frontmatter.parse(full_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if start_line is not None and end_line is not None and body:
        lines = body.splitlines()
        excerpt_lines = lines[max(0, start_line - 1):max(start_line, end_line)]
        excerpt = " ".join(" ".join(excerpt_lines).split())[:180]
    else:
        excerpt = " ".join(body.split())[:180]
    return meta, body, excerpt


def hybrid_search(
    root: Path,
    query: str,
    *,
    repo: str | None = None,
    limit: int = 20,
    include_private: bool = True,
    boost_ids: set[str] | None = None,
    embed_fn: EmbedFn | None = None,
) -> list[dict]:
    """Blend BM25 lexical ranks, chunked cosine similarity, and 1-hop graph boosts via RRF.

    Falls back gracefully to BM25 + optional ``boost_ids`` graph boosting when
    embeddings are disabled or unavailable.
    """
    lim = max(1, int(limit or 20))
    boost_set = {str(x).strip() for x in (boost_ids or ()) if str(x).strip()}
    repo_id: str | None = None
    if repo:
        found_repo = objects.find(root, "repo", repo)
        repo_id = str(found_repo[1].get("id") or repo) if found_repo else repo

    raw_lexical: list[dict] = []
    if (query or "").strip():
        try:
            raw_lexical = search.search(root, query, repo=repo)
        except ValueError:
            raw_lexical = search.fts_search(root, query, repo=repo_id, limit=max(lim * 2, 40))

    lexical: list[dict] = []
    for item in raw_lexical:
        rel_path = str(item.get("path") or "")
        loaded = _load_disk_object(root, rel_path) if rel_path else None
        if loaded is not None:
            meta, _body, fallback_snip = loaded
            vis = _object_visibility(rel_path, meta)
            title = str(item.get("title") or meta.get("title") or Path(rel_path).stem)
            repo_val = str(item.get("repo") or meta.get("repo") or "")
            snippet = str(item.get("snippet") or fallback_snip)
            oid = str(item.get("id") or meta.get("id") or Path(rel_path).stem)
            otype = str(item.get("type") or meta.get("type") or "document")
        else:
            vis = str(item.get("visibility") or "private").lower()
            title = str(item.get("title") or item.get("id") or "")
            repo_val = str(item.get("repo") or "")
            snippet = str(item.get("snippet") or "")
            oid = str(item.get("id") or "")
            otype = str(item.get("type") or "document")
        if not include_private and vis != "public":
            continue
        lexical.append({
            **item,
            "id": oid,
            "type": otype,
            "title": title,
            "path": rel_path,
            "repo": repo_val,
            "visibility": vis,
            "snippet": snippet,
        })
        if len(lexical) >= max(lim * 2, 40):
            break

    cfg = load_embeddings_config(root)
    sem_scores: dict[str, tuple[float, str, int, int]] = {}
    if (cfg["enabled"] or embed_fn is not None) and (query or "").strip() and _indexed_count(root, cfg["model"]) > 0:
        try:
            q_vec = embed_text(root, query, embed_fn=embed_fn)
        except SemanticError:
            q_vec = []
        if q_vec:
            conn = db.connect(root)
            try:
                _ensure_table(conn)
                sem_scores = _query_semantic_scores(conn, cfg["model"], q_vec)
            finally:
                conn.close()

    if not sem_scores and not boost_set:
        return lexical[:lim]

    by_path: dict[str, dict] = {}
    for rank, item in enumerate(lexical, start=1):
        p = str(item.get("path") or "")
        by_path[p] = {**item, "_lex_rank": rank, "_sem_rank": None, "_sem": 0.0}

    # Filter eligible semantic candidates first so RRF semantic ranks only count visible/in-scope objects.
    eligible_sem: list[tuple[str, float, str, int, int, dict | None]] = []
    for rel_path, (sim, section, sline, eline) in sorted(
        sem_scores.items(), key=lambda kv: kv[1][0], reverse=True
    ):
        if rel_path in by_path:
            eligible_sem.append((rel_path, sim, section, sline, eline, None))
            continue
        loaded = _load_disk_object(root, rel_path, start_line=sline, end_line=eline)
        if loaded is None:
            continue
        meta, body, excerpt = loaded
        vis = _object_visibility(rel_path, meta)
        if not include_private and vis != "public":
            continue
        oid = str(meta.get("id") or Path(rel_path).stem)
        if repo and oid not in boost_set and not _matches_repo(meta, body, repo, repo_id):
            continue
        entry = {
            "id": oid,
            "type": str(meta.get("type") or "document"),
            "title": str(meta.get("title") or Path(rel_path).stem),
            "path": rel_path,
            "repo": str(meta.get("repo") or ""),
            "visibility": vis,
            "snippet": excerpt,
            "_lex_rank": None,
            "_sem_rank": None,
            "_sem": sim,
        }
        eligible_sem.append((rel_path, sim, section, sline, eline, entry))

    for sem_rank, (rel_path, sim, section, _sline, _eline, new_entry) in enumerate(
        eligible_sem[:max(lim * 3, 60)], start=1
    ):
        if rel_path in by_path:
            by_path[rel_path]["_sem_rank"] = sem_rank
            by_path[rel_path]["_sem"] = sim
            if section:
                by_path[rel_path]["matched_section"] = section
        elif new_entry is not None:
            new_entry["_sem_rank"] = sem_rank
            if section:
                new_entry["matched_section"] = section
            by_path[rel_path] = new_entry

    # Surface visible 1-hop graph neighbors from boost_ids even if missed by lexical/semantic retrieval.
    present_ids = {str(item.get("id") or "") for item in by_path.values()}
    for bid in sorted(boost_set):
        if bid in present_ids:
            continue
        found = None
        found_type = "document"
        for otype in ("document", "contribution", "meeting", "task", "project", "repo", "actor"):
            cand = objects.find(root, otype, bid)
            if cand is not None:
                found = cand
                found_type = otype
                break
        if found is None:
            continue
        fpath, fmeta, fbody = found
        rel_path = fpath.relative_to(root).as_posix()
        if rel_path in by_path:
            continue
        vis = _object_visibility(rel_path, fmeta)
        if not include_private and vis != "public":
            continue
        oid = str(fmeta.get("id") or fpath.stem)
        present_ids.add(oid)
        by_path[rel_path] = {
            "id": oid,
            "type": found_type,
            "title": str(fmeta.get("title") or fpath.stem),
            "path": rel_path,
            "repo": str(fmeta.get("repo") or ""),
            "visibility": vis,
            "snippet": " ".join(fbody.split())[:180],
            "_lex_rank": None,
            "_sem_rank": None,
            "_sem": 0.0,
        }

    scored: list[tuple[tuple[float, float, int, str], dict]] = []
    for item in by_path.values():
        lex_rank = item.pop("_lex_rank", None)
        sem_rank = item.pop("_sem_rank", None)
        sem = float(item.pop("_sem", 0.0))
        rrf = 0.0
        if lex_rank is not None:
            rrf += 1.0 / (RRF_K + lex_rank)
        if sem_rank is not None:
            rrf += 1.0 / (RRF_K + sem_rank)
        graph_bonus = GRAPH_BOOST if str(item.get("id") or "") in boost_set else 0.0
        score = round(rrf + graph_bonus, 6)
        out_item = {
            **item,
            "hybrid_score": score,
            "semantic_score": round(sem, 4),
        }
        if graph_bonus > 0.0:
            out_item["graph_boost"] = round(graph_bonus, 4)
        sort_key = (
            -score,
            -sem,
            lex_rank if lex_rank is not None else 10**9,
            str(item.get("path") or ""),
        )
        scored.append((sort_key, out_item))

    scored.sort(key=lambda pair: pair[0])
    return [item for _key, item in scored[:lim]]
