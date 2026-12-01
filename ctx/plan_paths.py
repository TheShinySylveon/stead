"""Dependency readiness DAG and plan-aware file-overlap scheduling helpers."""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path

from ctx import objects

_URL_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_./\\-]+")

_SPECIAL_FILENAMES = frozenset({
    "makefile",
    "dockerfile",
    "rakefile",
    "gemfile",
    "procfile",
    "justfile",
    "vagrantfile",
    "jenkinsfile",
})

_FILE_EXTS = frozenset({
    "py", "pyi", "js", "mjs", "cjs", "jsx", "ts", "tsx", "go", "rs",
    "java", "kt", "kts", "rb", "php", "c", "cc", "cpp", "cxx", "h", "hpp",
    "cs", "swift", "scala", "sh", "bash", "zsh", "ps1", "sql", "html",
    "css", "scss", "json", "yaml", "yml", "toml", "xml", "md", "markdown",
    "txt", "ini", "cfg", "conf", "proto", "graphql", "vue", "svelte",
})


def normalize_depends_on(raw) -> list[str]:
    """Normalize ``depends_on`` frontmatter or CLI input into a deduplicated ID list."""
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text.lower() == "none":
            return []
        items = [part.strip() for part in text.split(",")]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(item or "").strip() for item in raw]
    else:
        text = str(raw).strip()
        items = [text] if text else []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not item or item.lower() == "none":
            continue
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def unmet_dependencies(root: Path, meta: dict) -> list[str]:
    """Return ``depends_on`` IDs whose target contribution is missing or not merged."""
    deps = normalize_depends_on(meta.get("depends_on"))
    unmet: list[str] = []
    for dep_id in deps:
        found = objects.find(root, "contribution", dep_id)
        if found is None:
            unmet.append(dep_id)
            continue
        _path, dep_meta, _body = found
        if str(dep_meta.get("state") or "").strip().lower() != "merged":
            unmet.append(dep_id)
    return unmet


def is_ready_spec(root: Path, meta: dict) -> bool:
    """True when every ``depends_on`` target contribution is merged (or none set)."""
    return not unmet_dependencies(root, meta)


def detect_dependency_cycle(edges: dict[str, list[str]]) -> list[str] | None:
    """Return a cycle path ``[a, ..., a]`` in ``edges`` via DFS, or ``None`` if acyclic."""
    state: dict[str, int] = {}  # 0/absent=unvisited, 1=visiting, 2=visited
    stack: list[str] = []
    pos: dict[str, int] = {}

    def _dfs(node: str) -> list[str] | None:
        state[node] = 1
        pos[node] = len(stack)
        stack.append(node)
        for nxt in edges.get(node, ()):
            nxt_state = state.get(nxt, 0)
            if nxt_state == 1:
                return stack[pos[nxt]:] + [nxt]
            if nxt_state == 0:
                found = _dfs(nxt)
                if found is not None:
                    return found
        stack.pop()
        pos.pop(node, None)
        state[node] = 2
        return None

    for start in edges:
        if state.get(start, 0) == 0:
            found = _dfs(start)
            if found is not None:
                return found
    return None


def _normalize_repo_rel_path(token: str) -> str | None:
    cand = token.strip("`\"'()[]{},;:").rstrip(".")
    if not cand:
        return None
    cand = cand.replace("\\", "/")
    while cand.startswith("./"):
        cand = cand[2:]
    if not cand or cand.startswith("/") or "//" in cand:
        return None
    parts = cand.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    leaf = parts[-1]
    if "/" in cand:
        if leaf.lower() in _SPECIAL_FILENAMES:
            return cand
        if "." in leaf:
            stem, _, ext = leaf.rpartition(".")
            if stem and ext and len(ext) <= 10 and any(ch.isalpha() for ch in ext) and ext.isalnum():
                return cand
        return None
    if leaf.lower() in _SPECIAL_FILENAMES:
        return cand
    if "." in leaf:
        stem, _, ext = leaf.rpartition(".")
        if stem and ext.lower() in _FILE_EXTS:
            return cand
    return None


def extract_planned_paths(plan_text: str, body_text: str = "") -> set[str]:
    """Extract normalized repo-relative file paths cited in ``plan_text`` (or ``body_text``)."""
    source = (plan_text or "").strip() or (body_text or "").strip()
    if not source:
        return set()
    cleaned = _URL_RE.sub(" ", source)
    paths: set[str] = set()
    for match in _TOKEN_RE.finditer(cleaned):
        norm = _normalize_repo_rel_path(match.group(0))
        if norm:
            paths.add(norm)
    return paths


def group_non_overlapping_queues(
    items: list[tuple[dict, dict, set[str]]],
) -> tuple[list[list[tuple[dict, dict]]], int]:
    """Group eligible specs into parallel queues by repo and planned file overlap.

    Two specs are serialized into the same queue when they target the same repo
    AND either spec cites zero extractable file paths (conservative fallback) OR
    their planned path sets intersect. Disjoint-path specs in the same repo go
    into separate queues so they can build concurrently.
    """
    n = len(items)
    if n == 0:
        return [], 0

    adj: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        meta_i, _pol_i, paths_i = items[i]
        repo_i = str(meta_i.get("repo") or "").strip()
        for j in range(i + 1, n):
            meta_j, _pol_j, paths_j = items[j]
            repo_j = str(meta_j.get("repo") or "").strip()
            if repo_i != repo_j:
                continue
            if not paths_i or not paths_j or bool(paths_i & paths_j):
                adj[i].append(j)
                adj[j].append(i)

    visited = [False] * n
    queues: list[list[tuple[dict, dict]]] = []
    for start in range(n):
        if visited[start]:
            continue
        comp: list[int] = []
        q: deque[int] = deque([start])
        visited[start] = True
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nxt in adj[cur]:
                if not visited[nxt]:
                    visited[nxt] = True
                    q.append(nxt)
        comp.sort()
        queues.append([(items[idx][0], items[idx][1]) for idx in comp])

    overlap_serialized_count = n - len(queues)
    return queues, overlap_serialized_count
