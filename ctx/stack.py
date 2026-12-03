"""Stacked branches & PR stack management (`stead stack`).

Computes dependency-ordered stack chains across contributions, resolves stacked
base branches so child slices can build and open PRs before their parent merges
into the default branch, renders PR stack navigation tables, and topologically
restacks local build branches with clean conflict abort (never force-pushing).
"""

from __future__ import annotations

import subprocess
from collections import deque
from pathlib import Path

from ctx import objects, plan_paths, safety


class StackError(Exception):
    """Raised when a stack operation cannot proceed safely."""


def _branch_for(spec: dict) -> str:
    from ctx import agent

    return agent.branch_for(spec)


def _pr_url_for(root: Path, cid: str, meta: dict) -> str:
    from ctx import writeback

    url = writeback.contribution_pr_url(root, cid)
    if url:
        return url
    return str(meta.get("pr_url") or "").strip()


def _git_run(
    code: Path,
    args: list[str],
    *,
    runner=None,
) -> tuple[int, str, str]:
    """Run a local git command safely (hooks disabled, never pushing)."""
    if args and args[0] == "push":
        raise StackError("stack operations never push branches")
    argv = ["git", *args]
    if runner is not None:
        try:
            res = runner(argv, code)
        except subprocess.CalledProcessError as exc:
            return (
                exc.returncode or 1,
                exc.stdout or "",
                exc.stderr or str(exc),
            )
        except Exception as exc:
            return 1, "", str(exc)
        if isinstance(res, subprocess.CompletedProcess):
            return res.returncode, res.stdout or "", res.stderr or ""
        if isinstance(res, tuple) and len(res) == 3:
            return int(res[0]), str(res[1] or ""), str(res[2] or "")
        return 0, str(res or ""), ""

    try:
        with safety.hooks_disabled() as hooks_dir:
            safe_argv = safety.disable_hooks(argv, hooks_dir)
            done = subprocess.run(
                safe_argv,
                cwd=code,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)
    return done.returncode, done.stdout or "", done.stderr or ""


def _branch_exists(code: Path, branch: str, *, runner=None) -> bool:
    if not branch or not code.is_dir():
        return False
    rc, _out, _err = _git_run(
        code,
        ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        runner=runner,
    )
    return rc == 0


def _rev_parse(code: Path, ref: str, *, runner=None) -> str:
    rc, out, _err = _git_run(code, ["rev-parse", "--verify", ref], runner=runner)
    return out.strip() if rc == 0 else ""


def _is_ancestor(code: Path, ancestor: str, descendant: str, *, runner=None) -> bool:
    if not ancestor or not descendant:
        return False
    rc, _out, _err = _git_run(
        code,
        ["merge-base", "--is-ancestor", ancestor, descendant],
        runner=runner,
    )
    return rc == 0


def _merge_base(
    code: Path,
    ref_a: str,
    ref_b: str,
    *,
    fork_point: bool = False,
    runner=None,
) -> str:
    args = ["merge-base"]
    if fork_point:
        args.append("--fork-point")
    args.extend([ref_a, ref_b])
    rc, out, _err = _git_run(code, args, runner=runner)
    return out.strip() if rc == 0 else ""


def _repo_code_path(root: Path, repo_ref: str) -> tuple[dict, Path | None]:
    if not repo_ref:
        return {}, None
    found = objects.find(root, "repo", repo_ref)
    if found is None:
        return {}, None
    _rpath, rmeta, _rbody = found
    raw_code = str(rmeta.get("code_path") or "").strip()
    if not raw_code:
        return rmeta, None
    code = Path(raw_code).expanduser()
    return rmeta, (code.resolve() if code.is_dir() else None)


def _single_parent_ref(spec: dict) -> str:
    base_slice = str(spec.get("base_slice") or "").strip()
    if base_slice:
        return base_slice
    deps = plan_paths.normalize_depends_on(spec.get("depends_on"))
    if len(deps) == 1:
        return deps[0]
    return ""


def resolve_base_branch(
    root: Path,
    spec: dict,
    default_branch: str = "main",
) -> str:
    """Resolve the git base branch for building or opening a PR for ``spec``.

    1. Explicit ``base_branch`` on ``spec`` always wins.
    2. Single ``base_slice`` (or single ``depends_on`` slice in the same repo)
       whose contribution is not yet ``merged`` and whose local build branch
       exists in the repo's ``code_path`` returns that parent slice's branch.
    3. Otherwise falls back to ``default_branch``.
    """
    fallback = (default_branch or "main").strip() or "main"
    explicit = str(spec.get("base_branch") or "").strip()
    if explicit:
        return explicit

    parent_ref = _single_parent_ref(spec)
    if not parent_ref:
        return fallback

    parent_found = objects.find(root, "contribution", parent_ref)
    if parent_found is None:
        return fallback
    _ppath, parent_meta, _pbody = parent_found

    spec_repo = str(spec.get("repo") or "").strip()
    parent_repo = str(parent_meta.get("repo") or "").strip()
    if spec_repo and parent_repo and spec_repo != parent_repo:
        return fallback

    if str(parent_meta.get("state") or "").strip().lower() == "merged":
        return fallback

    _rmeta, code = _repo_code_path(root, spec_repo or parent_repo)
    if code is None:
        return fallback

    parent_branch = _branch_for(parent_meta)
    if _branch_exists(code, parent_branch):
        return parent_branch
    return fallback


def _resolve_repo_filter(root: Path, repo_ref: str) -> str:
    ref = (repo_ref or "").strip()
    if not ref:
        return ""
    found = objects.find(root, "repo", ref)
    if found is not None:
        return str(found[1].get("id") or ref)
    return ref


def stack_graph(root: Path, repo_ref: str = "") -> dict:
    """Inspect stacked contributions and compute ordered stack chains.

    Includes contributions that declare ``depends_on``, ``base_slice``, or
    ``base_branch``, as well as any parent contributions they reference.
    """
    resolved_repo = _resolve_repo_filter(root, repo_ref)

    repo_cache: dict[str, tuple[dict, Path | None]] = {}
    for _rpath, rmeta, _rbody in objects.iter_objects(root, "repo"):
        rid = str(rmeta.get("id") or "").strip()
        if not rid:
            continue
        raw_code = str(rmeta.get("code_path") or "").strip()
        code = Path(raw_code).expanduser().resolve() if raw_code and Path(raw_code).expanduser().is_dir() else None
        repo_cache[rid] = (rmeta, code)

    all_contribs: dict[str, dict] = {}
    for path, meta, _body in objects.iter_objects(root, "contribution"):
        cid = str(meta.get("id") or f"contribution-{path.stem}").strip()
        crepo = str(meta.get("repo") or "").strip()
        if resolved_repo and crepo != resolved_repo:
            continue
        all_contribs[cid] = meta

    # Find all participating contribution IDs (stack children + their referenced parents)
    participating: set[str] = set()
    referenced_parents: set[str] = set()
    for cid, meta in all_contribs.items():
        deps = plan_paths.normalize_depends_on(meta.get("depends_on"))
        base_slice = str(meta.get("base_slice") or "").strip()
        base_branch = str(meta.get("base_branch") or "").strip()
        if deps or base_slice or base_branch:
            participating.add(cid)
            for dep in deps:
                referenced_parents.add(dep)
            if base_slice:
                referenced_parents.add(base_slice)

    for pref in referenced_parents:
        if pref in all_contribs:
            participating.add(pref)
        else:
            found = objects.find(root, "contribution", pref)
            if found is not None:
                pid = str(found[1].get("id") or pref).strip()
                prepo = str(found[1].get("repo") or "").strip()
                if not resolved_repo or prepo == resolved_repo:
                    all_contribs[pid] = found[1]
                    participating.add(pid)

    # Build normalized dependency edges (child -> parents) within participating set
    edges: dict[str, list[str]] = {}
    children_map: dict[str, list[str]] = {cid: [] for cid in participating}
    for cid in sorted(participating):
        meta = all_contribs[cid]
        parents: list[str] = []
        base_slice = str(meta.get("base_slice") or "").strip()
        deps = plan_paths.normalize_depends_on(meta.get("depends_on"))
        for p in ([base_slice] if base_slice else []) + deps:
            if p and p not in parents:
                parents.append(p)
        edges[cid] = parents
        for p in parents:
            if p in children_map and cid not in children_map[p]:
                children_map[p].append(cid)

    cycle = plan_paths.detect_dependency_cycle(edges)

    nodes: dict[str, dict] = {}
    for cid in sorted(participating):
        meta = all_contribs[cid]
        rid = str(meta.get("repo") or "").strip()
        rmeta, code = repo_cache.get(rid, ({}, None))
        default_branch = str(rmeta.get("default_branch") or "main").strip() or "main"
        branch = _branch_for(meta)
        branch_exists = _branch_exists(code, branch) if code is not None else False
        deps = plan_paths.normalize_depends_on(meta.get("depends_on"))
        base_slice = str(meta.get("base_slice") or "").strip()
        base_branch = str(meta.get("base_branch") or "").strip()
        parent_id = _single_parent_ref(meta)
        effective_base = resolve_base_branch(root, meta, default_branch=default_branch)
        unmet = plan_paths.unmet_dependencies(root, meta)
        ready = len(unmet) == 0
        stack_ready = ready or (effective_base != default_branch)
        nodes[cid] = {
            "id": cid,
            "title": str(meta.get("title") or cid),
            "repo": rid,
            "state": str(meta.get("state") or "open").strip().lower(),
            "number": int(meta.get("number") or 0),
            "branch": branch,
            "branch_exists": branch_exists,
            "depends_on": deps,
            "base_slice": base_slice,
            "base_branch": base_branch,
            "parent_id": parent_id,
            "default_branch": default_branch,
            "effective_base": effective_base,
            "ready": ready,
            "stack_ready": stack_ready,
            "unmet_dependencies": unmet,
            "pr_url": _pr_url_for(root, cid, meta),
            "children": sorted(children_map.get(cid, [])),
        }

    # Group participating nodes into undirected connected components
    undirected: dict[str, set[str]] = {cid: set() for cid in participating}
    for cid, parents in edges.items():
        for p in parents:
            if p in participating:
                undirected[cid].add(p)
                undirected[p].add(cid)

    visited: set[str] = set()
    components: list[list[str]] = []
    for cid in sorted(participating):
        if cid in visited:
            continue
        comp: list[str] = []
        q: deque[str] = deque([cid])
        visited.add(cid)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nxt in sorted(undirected[cur]):
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        components.append(sorted(comp))

    stacks: list[dict] = []
    chains: list[list[dict]] = []
    for comp in components:
        comp_set = set(comp)
        indeg: dict[str, int] = {}
        local_children: dict[str, list[str]] = {c: [] for c in comp}
        for c in comp:
            in_parents = [p for p in edges.get(c, []) if p in comp_set]
            indeg[c] = len(in_parents)
            for p in in_parents:
                local_children[p].append(c)

        ready_q: list[str] = sorted(c for c in comp if indeg[c] == 0)
        ordered: list[str] = []
        while ready_q:
            cur = ready_q.pop(0)
            ordered.append(cur)
            for ch in sorted(local_children[cur]):
                indeg[ch] -= 1
                if indeg[ch] == 0:
                    ready_q.append(ch)
                    ready_q.sort()
        # Append any remaining nodes (only possible if cyclic) deterministically
        for c in comp:
            if c not in ordered:
                ordered.append(c)

        depths: dict[str, int] = {}
        items: list[dict] = []
        for pos, cid in enumerate(ordered, 1):
            in_parents = [p for p in edges.get(cid, []) if p in comp_set and p in depths]
            depth = (1 + max(depths[p] for p in in_parents)) if in_parents else 0
            depths[cid] = depth
            item = dict(nodes[cid])
            item["position"] = pos
            item["depth"] = depth
            nodes[cid]["position"] = pos
            nodes[cid]["depth"] = depth
            items.append(item)

        root_id = ordered[0] if ordered else ""
        stack_repo = nodes[root_id]["repo"] if root_id else resolved_repo
        stacks.append({
            "root": root_id,
            "repo": stack_repo,
            "items": items,
        })
        chains.append(items)

    return {
        "ok": True,
        "repo": resolved_repo,
        "nodes": nodes,
        "stacks": stacks,
        "chains": chains,
        "count": len(nodes),
        "cycle": cycle,
    }


def _escape_md_cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def render_stack_markdown(stack_items: list[dict], current_id: str) -> str:
    """Render a GitHub/GitLab PR description stack navigation table."""
    if not stack_items:
        return ""

    cur_norm = (current_id or "").strip()
    cur_candidates = {cur_norm, f"contribution-{cur_norm}"} if cur_norm else set()

    by_id: dict[str, tuple[int, dict]] = {}
    for idx, item in enumerate(stack_items, 1):
        cid = str(item.get("id") or "").strip()
        pos = int(item.get("position") or idx)
        if cid:
            by_id[cid] = (pos, item)
            stem = cid.removeprefix("contribution-")
            if stem and stem not in by_id:
                by_id[stem] = (pos, item)

    lines = [
        "### PR Stack",
        "",
        "| Step | Slice | Branch | Status |",
        "| --- | --- | --- | --- |",
    ]
    for idx, item in enumerate(stack_items, 1):
        cid = str(item.get("id") or "").strip()
        pos = int(item.get("position") or idx)
        title = _escape_md_cell(str(item.get("title") or cid or f"Slice {pos}"))
        branch = _escape_md_cell(str(item.get("branch") or ""))
        state = _escape_md_cell(str(item.get("state") or "open"))
        pr_url = str(item.get("pr_url") or "").strip()
        is_current = bool(cid and (cid in cur_candidates or cid.removeprefix("contribution-") == cur_norm))

        label = f"#{pos} {title}"
        if is_current:
            if pr_url:
                cell = f"👉 **[{label}]({pr_url})** (this PR)"
            else:
                cell = f"👉 **{label}** (this PR)"
        elif pr_url:
            cell = f"[{label}]({pr_url})"
        else:
            cell = label

        deps: list[str] = []
        base_slice = str(item.get("base_slice") or "").strip()
        raw_deps = plan_paths.normalize_depends_on(item.get("depends_on"))
        for dep in ([base_slice] if base_slice else []) + raw_deps:
            if dep and dep not in deps:
                deps.append(dep)
        if deps:
            dep_labels: list[str] = []
            for dep in deps:
                if dep in by_id:
                    dep_pos, dep_item = by_id[dep]
                    dep_title = _escape_md_cell(str(dep_item.get("title") or dep))
                    dep_labels.append(f"#{dep_pos} {dep_title}")
                else:
                    dep_labels.append(f"`{_escape_md_cell(dep)}`")
            cell += f" ← depends on {', '.join(dep_labels)}"

        branch_cell = f"`{branch}`" if branch else "—"
        lines.append(f"| #{pos} | {cell} | {branch_cell} | {state} |")

    return "\n".join(lines) + "\n"


def restack_branches(
    root: Path,
    repo_ref: str,
    *,
    dry_run: bool = False,
    runner=None,
) -> dict:
    """Topologically rebase stacked build branches onto updated parent tips.

    Runs ``git rebase --onto <new_parent_tip> <old_base> <child_branch>`` for
    each single-parent stacked child in topological order. If a rebase
    conflicts, aborts cleanly via ``git rebase --abort``, records the conflict
    details, and skips descendants of the conflicted branch. Never pushes.
    """
    found = objects.find(root, "repo", repo_ref)
    if found is None:
        raise StackError(f"repo not found: {repo_ref}")
    _rpath, repo_meta, _rbody = found
    repo_id = str(repo_meta.get("id") or repo_ref)
    raw_code = str(repo_meta.get("code_path") or "").strip()
    if not raw_code or not Path(raw_code).expanduser().is_dir():
        raise StackError(f"repo {repo_id} has no valid local code_path")
    code = Path(raw_code).expanduser().resolve()
    default_branch = str(repo_meta.get("default_branch") or "main").strip() or "main"

    graph = stack_graph(root, repo_id)
    if graph.get("cycle"):
        cycle_str = " -> ".join(graph["cycle"])
        raise StackError(f"dependency cycle detected in stack: {cycle_str}")

    if not dry_run:
        rc_st, st_out, st_err = _git_run(code, ["status", "--porcelain"], runner=runner)
        if rc_st != 0:
            raise StackError(f"git status failed in {code}: {(st_err or st_out).strip()}")
        if st_out.strip():
            raise StackError("working tree is dirty; commit or stash changes before restacking")

    orig_head = ""
    if not dry_run:
        rc_sym, sym_out, _ = _git_run(code, ["symbolic-ref", "--short", "HEAD"], runner=runner)
        if rc_sym == 0 and sym_out.strip():
            orig_head = sym_out.strip()
        else:
            orig_head = _rev_parse(code, "HEAD", runner=runner)

    rebased: list[dict] = []
    up_to_date: list[dict] = []
    conflicts: list[dict] = []
    skipped: list[dict] = []
    steps: list[dict] = []

    pre_tips: dict[str, str] = {}
    failed_ids: set[str] = set()
    nodes = graph["nodes"]

    try:
        for chain in graph["chains"]:
            for item in chain:
                cid = item["id"]
                child_branch = item["branch"]
                deps = item.get("depends_on") or []
                base_slice = str(item.get("base_slice") or "").strip()
                explicit_base = str(item.get("base_branch") or "").strip()

                if not base_slice and not explicit_base and len(deps) > 1:
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "status": "skipped",
                        "reason": "multiple dependencies (fan-in slice)",
                    }
                    skipped.append(step)
                    steps.append(step)
                    continue

                parent_id = base_slice or (deps[0] if len(deps) == 1 else "")
                if not parent_id and not explicit_base:
                    # Root of stack: record current tip for descendants if present
                    tip = _rev_parse(code, f"refs/heads/{child_branch}", runner=runner)
                    if tip:
                        pre_tips[child_branch] = tip
                    continue

                if parent_id and parent_id in failed_ids:
                    failed_ids.add(cid)
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "status": "skipped",
                        "reason": f"parent conflict: {parent_id}",
                    }
                    skipped.append(step)
                    steps.append(step)
                    continue

                if not _branch_exists(code, child_branch, runner=runner):
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "status": "skipped",
                        "reason": f"branch {child_branch} does not exist locally",
                    }
                    skipped.append(step)
                    steps.append(step)
                    continue

                parent_node = nodes.get(parent_id) if parent_id else None
                parent_branch = parent_node["branch"] if parent_node else ""
                if explicit_base:
                    target_branch = explicit_base
                elif parent_node and parent_node.get("state") == "merged":
                    target_branch = default_branch
                else:
                    target_branch = parent_branch

                if not target_branch or not _branch_exists(code, target_branch, runner=runner):
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "parent_branch": target_branch,
                        "status": "skipped",
                        "reason": f"target base branch {target_branch or '(none)'} does not exist locally",
                    }
                    skipped.append(step)
                    steps.append(step)
                    continue

                new_parent_tip = _rev_parse(code, f"refs/heads/{target_branch}", runner=runner)
                child_tip = _rev_parse(code, f"refs/heads/{child_branch}", runner=runner)
                pre_tips[child_branch] = child_tip

                if _is_ancestor(code, new_parent_tip, child_tip, runner=runner):
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "parent_branch": target_branch,
                        "status": "up_to_date",
                        "tip": child_tip,
                    }
                    up_to_date.append(step)
                    steps.append(step)
                    continue

                old_base = ""
                if (
                    parent_branch
                    and parent_branch in pre_tips
                    and pre_tips[parent_branch] != new_parent_tip
                    and _is_ancestor(code, pre_tips[parent_branch], child_tip, runner=runner)
                ):
                    old_base = pre_tips[parent_branch]
                if not old_base:
                    fork_ref = (
                        parent_branch
                        if parent_branch and _branch_exists(code, parent_branch, runner=runner)
                        else target_branch
                    )
                    old_base = _merge_base(
                        code, fork_ref, child_branch, fork_point=True, runner=runner,
                    )
                if not old_base:
                    old_base = _merge_base(
                        code, target_branch, child_branch, fork_point=False, runner=runner,
                    )
                if not old_base:
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "parent_branch": target_branch,
                        "status": "skipped",
                        "reason": "could not determine merge-base",
                    }
                    skipped.append(step)
                    steps.append(step)
                    continue

                rebase_args = ["rebase", "--onto", new_parent_tip, old_base, child_branch]
                if dry_run:
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "parent_branch": target_branch,
                        "status": "would_rebase",
                        "old_base": old_base,
                        "new_base": new_parent_tip,
                        "command": ["git", *rebase_args],
                    }
                    rebased.append(step)
                    steps.append(step)
                    continue

                rc_rb, rb_out, rb_err = _git_run(code, rebase_args, runner=runner)
                if rc_rb == 0:
                    new_child_tip = _rev_parse(code, f"refs/heads/{child_branch}", runner=runner)
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "parent_branch": target_branch,
                        "status": "rebased",
                        "old_base": old_base,
                        "new_base": new_parent_tip,
                        "old_tip": child_tip,
                        "new_tip": new_child_tip,
                    }
                    rebased.append(step)
                    steps.append(step)
                else:
                    _rc_cf, cf_out, _ = _git_run(
                        code, ["diff", "--name-only", "--diff-filter=U"], runner=runner,
                    )
                    conflict_files = [
                        line.strip() for line in cf_out.splitlines() if line.strip()
                    ]
                    rc_ab, _ab_out, _ab_err = _git_run(
                        code, ["rebase", "--abort"], runner=runner,
                    )
                    detail = (rb_err or rb_out).strip()
                    step = {
                        "id": cid,
                        "branch": child_branch,
                        "parent_id": parent_id,
                        "parent_branch": target_branch,
                        "status": "conflict",
                        "old_base": old_base,
                        "new_base": new_parent_tip,
                        "conflicts": conflict_files,
                        "error": detail,
                        "aborted": rc_ab == 0,
                    }
                    conflicts.append(step)
                    steps.append(step)
                    failed_ids.add(cid)
    finally:
        if not dry_run and orig_head:
            _git_run(code, ["checkout", "--quiet", orig_head], runner=runner)

    return {
        "ok": len(conflicts) == 0,
        "repo": repo_id,
        "code_path": str(code),
        "dry_run": bool(dry_run),
        "rebased": rebased,
        "up_to_date": up_to_date,
        "conflicts": conflicts,
        "skipped": skipped,
        "steps": steps,
    }
