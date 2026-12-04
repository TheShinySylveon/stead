"""External issue tracker adapters (Linear GraphQL & Jira REST).

Design rules:
- Default sync is READ-ONLY: GraphQL ``query`` (Linear) and ``GET /rest/api/3/search``
  with automatic HTTP 410 fallback to ``/rest/api/3/search/jql`` (Jira).
- Inbound webhooks (``ingest_tracker_webhook``) safely upsert contributions while
  preserving local Stead fields (``spec_sha``, ``spec_approved``, ``acceptance``, body).
- Write operations (``comment_tracker_issue`` and ``transition_issue``) are strictly
  opt-in per repo (``allow_tracker_comment: true`` / ``allow_tracker_transition: true``)
  and confirmation-gated.
- Credentials come ONLY from environment variables (never stored in markdown/config):
  - Linear: ``STEAD_LINEAR_API_KEY`` or ``LINEAR_API_KEY``
  - Jira: ``STEAD_JIRA_TOKEN`` or ``JIRA_API_TOKEN`` (+ optional ``STEAD_JIRA_EMAIL`` / ``JIRA_EMAIL``)
- Remote URLs are validated with ``ctx.models._check_url(url, allow_private=False)``
  and must use ``https://``.
- An injectable ``transport`` callable lets unit tests exercise full request
  construction and response parsing in-memory with zero network/socket I/O.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode, urlparse

from ctx import db, frontmatter, models, objects, safety

TRACKER_KINDS = ("", "none", "linear", "jira")
LINEAR_DEFAULT_URL = "https://api.linear.app/graphql"
TRACKER_TIMEOUT = 30
_MAX_PAGES = 20
_PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

DEFAULT_TRACKER_STATE_MAP: dict[str, str] = {
    "drafted": "In Progress",
    "published": "In Review",
    "merged": "Done",
}

TransportFn = Callable[[str, str, dict[str, str], bytes | None], dict]


class TrackerError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def validate_tracker_url(url: str) -> str:
    """Require an https:// URL that passes Stead's SSRF guard (no private/metadata hosts)."""
    cleaned = str(url or "").strip().rstrip("/")
    if not cleaned:
        raise TrackerError("tracker_url is required")
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        raise TrackerError(f"tracker_url must use https:// (got {cleaned!r})")
    try:
        return models._check_url(cleaned, allow_private=False)
    except models.ModelError as exc:
        raise TrackerError(str(exc)) from exc


def validate_tracker_project(project: str) -> str:
    """Validate a tracker team/project key (safe for GraphQL/JQL interpolation)."""
    cleaned = str(project or "").strip()
    if not cleaned or not _PROJECT_RE.match(cleaned):
        raise TrackerError(
            "tracker_project must be an alphanumeric team/project key (e.g. ENG)"
        )
    return cleaned


class _TrackerRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate redirect targets through SSRF guard and strip auth across hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_tracker_url(newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and urlparse(req.full_url).netloc != urlparse(newurl).netloc:
            for key in list(redirected.headers):
                if key.lower() == "authorization":
                    redirected.remove_header(key)
            for key in list(redirected.unredirected_hdrs):
                if key.lower() == "authorization":
                    del redirected.unredirected_hdrs[key]
        return redirected


def _default_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
) -> dict:
    """Stdlib HTTPS JSON transport enforcing SSRF + https:// scheme checks."""
    safe_url = validate_tracker_url(url)
    req = urllib.request.Request(safe_url, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(_TrackerRedirectHandler())
    try:
        with opener.open(req, timeout=TRACKER_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise TrackerError(f"tracker HTTP {exc.code}: {detail}", status_code=exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TrackerError(f"tracker request failed: {exc}") from exc
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise TrackerError("tracker returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise TrackerError("tracker returned non-object JSON payload")
    return data


def _is_http_410(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 410:
        return True
    if isinstance(exc, TrackerError):
        if exc.status_code == 410:
            return True
        msg = str(exc)
        if "HTTP 410" in msg or "410 Gone" in msg:
            return True
    return False


def _extract_number(key: str, raw_num=None) -> int:
    if raw_num is not None:
        try:
            val = int(raw_num)
            if val >= 0:
                return val
        except (TypeError, ValueError):
            pass  # non-numeric raw_num falls back to trailing digits in key
    text = str(key or "").strip()
    idx = len(text)
    while idx > 0 and text[idx - 1].isdigit():
        idx -= 1
    return int(text[idx:]) if idx < len(text) else 0


def _adf_to_text(node) -> str:
    """Convert Atlassian Document Format (ADF) JSON or plain string into plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        parts = [_adf_to_text(item) for item in node]
        return "\n".join(p for p in parts if p)
    if not isinstance(node, dict):
        return str(node)
    ntype = str(node.get("type") or "")
    if ntype == "text":
        return str(node.get("text") or "")
    if ntype == "hardBreak":
        return "\n"
    content = node.get("content")
    if not isinstance(content, list):
        return str(node.get("text") or "")
    if ntype in ("paragraph", "heading", "blockquote", "listItem", "codeBlock"):
        inner = "".join(_adf_to_text(child) for child in content)
        return inner.strip()
    parts = [_adf_to_text(child) for child in content]
    return "\n\n".join(p for p in parts if p)


def _normalize_linear_node(node: dict, *, fallback_url: str = "", force_closed: bool = False) -> dict | None:
    if not isinstance(node, dict):
        return None
    ext_key = str(node.get("identifier") or "").strip()
    if not ext_key:
        team_obj = node.get("team") if isinstance(node.get("team"), dict) else {}
        tkey = str(team_obj.get("key") or "").strip()
        num_raw = node.get("number")
        if tkey and num_raw is not None:
            ext_key = f"{tkey}-{num_raw}"
    if not ext_key:
        return None
    state_obj = node.get("state") if isinstance(node.get("state"), dict) else {}
    state_type = str(state_obj.get("type") or "").strip().lower()
    state_name = str(state_obj.get("name") or "").strip().lower()
    norm_state = (
        "closed"
        if force_closed
        or state_type in ("completed", "canceled")
        or state_name in ("done", "closed", "canceled", "cancelled")
        else "open"
    )
    num = _extract_number(ext_key, node.get("number"))
    return {
        "external_key": ext_key,
        "number": num,
        "title": str(node.get("title") or ext_key).strip(),
        "description": str(node.get("description") or "").strip(),
        "url": str(node.get("url") or fallback_url or "").strip(),
        "state": norm_state,
        "tracker_state": str(state_obj.get("name") or "").strip(),
    }


def _normalize_jira_issue(item: dict, *, base_url: str = "", force_closed: bool = False) -> dict | None:
    if not isinstance(item, dict):
        return None
    ext_key = str(item.get("key") or "").strip()
    if not ext_key:
        return None
    fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
    status_obj = fields.get("status") if isinstance(fields.get("status"), dict) else {}
    cat_obj = (
        status_obj.get("statusCategory")
        if isinstance(status_obj.get("statusCategory"), dict)
        else {}
    )
    cat_key = str(cat_obj.get("key") or "").strip().lower()
    status_name = str(status_obj.get("name") or "").strip().lower()
    norm_state = (
        "closed"
        if force_closed
        or cat_key == "done"
        or status_name in ("done", "closed", "resolved")
        else "open"
    )
    desc = _adf_to_text(fields.get("description")).strip()
    clean_base = base_url.rstrip("/")
    browse_url = str(
        fields.get("url")
        or (f"{clean_base}/browse/{ext_key}" if clean_base else "")
        or item.get("self")
        or ""
    ).strip()
    return {
        "external_key": ext_key,
        "number": _extract_number(ext_key),
        "title": str(fields.get("summary") or ext_key).strip(),
        "description": desc,
        "url": browse_url,
        "state": norm_state,
        "tracker_state": str(status_obj.get("name") or "").strip(),
    }


class TrackerAdapter(Protocol):
    kind: str

    def fetch_issues(
        self,
        *,
        project: str,
        url: str = "",
        limit: int = 50,
        transport: TransportFn | None = None,
        cursor: str = "",
    ) -> list[dict]:
        """Fetch open issues read-only and return normalized issue dicts."""


class LinearTrackerAdapter:
    """Read-only adapter for Linear GraphQL API with cursor pagination."""

    kind = "linear"

    _QUERY = (
        "query($teamKey: String!, $first: Int!, $after: String) {"
        " issues(filter: {"
        " team: { key: { eq: $teamKey } },"
        " state: { type: { nin: [\"completed\", \"canceled\"] } }"
        " }, first: $first, after: $after) {"
        " nodes { identifier number title description url state { name type } updatedAt }"
        " pageInfo { hasNextPage endCursor }"
        " }"
        "}"
    )

    def fetch_issues(
        self,
        *,
        project: str,
        url: str = "",
        limit: int = 50,
        transport: TransportFn | None = None,
        cursor: str = "",
    ) -> list[dict]:
        team_key = validate_tracker_project(project)
        endpoint = validate_tracker_url(url or LINEAR_DEFAULT_URL)
        api_key = (
            os.environ.get("STEAD_LINEAR_API_KEY", "").strip()
            or os.environ.get("LINEAR_API_KEY", "").strip()
        )
        if not api_key:
            raise TrackerError(
                "Linear API key missing; set STEAD_LINEAR_API_KEY or LINEAR_API_KEY"
            )
        sender = transport or _default_transport
        max_items = max(1, min(int(limit or 50), 250))
        headers = {
            "Authorization": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        out: list[dict] = []
        current_cursor = str(cursor or "").strip()
        seen_cursors: set[str] = set()

        for _page in range(_MAX_PAGES):
            remaining = max_items - len(out)
            if remaining <= 0:
                break
            variables: dict = {
                "teamKey": team_key,
                "first": remaining,
            }
            if current_cursor:
                variables["after"] = current_cursor
            payload = json.dumps({
                "query": self._QUERY,
                "variables": variables,
            }).encode("utf-8")
            resp = sender("POST", endpoint, headers, payload)
            if resp.get("errors"):
                first_err = resp["errors"][0] if isinstance(resp["errors"], list) else resp["errors"]
                msg = first_err.get("message") if isinstance(first_err, dict) else str(first_err)
                raise TrackerError(f"Linear GraphQL error: {msg}")
            issues_obj = (resp.get("data") or {}).get("issues") or {}
            nodes = issues_obj.get("nodes") or []
            if not isinstance(nodes, list):
                raise TrackerError("unexpected Linear response shape")
            for node in nodes:
                parsed = _normalize_linear_node(node)
                if parsed is not None:
                    out.append(parsed)
                    if len(out) >= max_items:
                        break
            page_info = issues_obj.get("pageInfo") if isinstance(issues_obj.get("pageInfo"), dict) else {}
            has_next = bool(page_info.get("hasNextPage"))
            end_cursor = str(page_info.get("endCursor") or "").strip()
            if not has_next or not end_cursor or end_cursor in seen_cursors:
                break
            seen_cursors.add(end_cursor)
            current_cursor = end_cursor
        return out


class JiraTrackerAdapter:
    """Read-only adapter for Jira Cloud/Server REST v3 search & /search/jql APIs."""

    kind = "jira"

    def fetch_issues(
        self,
        *,
        project: str,
        url: str = "",
        limit: int = 50,
        transport: TransportFn | None = None,
        use_jql_endpoint: bool = False,
        cursor: str = "",
    ) -> list[dict]:
        proj_key = validate_tracker_project(project)
        base_url = validate_tracker_url(url)
        token = (
            os.environ.get("STEAD_JIRA_TOKEN", "").strip()
            or os.environ.get("JIRA_API_TOKEN", "").strip()
        )
        if not token:
            raise TrackerError(
                "Jira token missing; set STEAD_JIRA_TOKEN or JIRA_API_TOKEN"
            )
        email = (
            os.environ.get("STEAD_JIRA_EMAIL", "").strip()
            or os.environ.get("JIRA_EMAIL", "").strip()
        )
        if email:
            cred = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
            auth_header = f"Basic {cred}"
        else:
            auth_header = f"Bearer {token}"

        jql = f'project = "{proj_key}" AND statusCategory != Done ORDER BY updated DESC'
        max_items = max(1, min(int(limit or 50), 100))
        headers = {
            "Authorization": auth_header,
            "Accept": "application/json",
        }
        sender = transport or _default_transport
        out: list[dict] = []
        next_token = str(cursor or "").strip()
        jql_mode = bool(use_jql_endpoint or next_token)
        seen_tokens: set[str] = set()

        for _page in range(_MAX_PAGES):
            remaining = max_items - len(out)
            if remaining <= 0:
                break
            params: dict[str, str] = {
                "jql": jql,
                "maxResults": str(remaining),
                "fields": "summary,description,status,updated",
            }
            if jql_mode and next_token:
                params["nextPageToken"] = next_token
            path_suffix = "/rest/api/3/search/jql" if jql_mode else "/rest/api/3/search"
            endpoint = f"{base_url}{path_suffix}?{urlencode(params)}"
            try:
                resp = sender("GET", endpoint, headers, None)
            except (TrackerError, urllib.error.HTTPError) as exc:
                if not jql_mode and _is_http_410(exc):
                    jql_mode = True
                    fallback_endpoint = f"{base_url}/rest/api/3/search/jql?{urlencode(params)}"
                    resp = sender("GET", fallback_endpoint, headers, None)
                else:
                    raise
            issues = resp.get("issues") or []
            if not isinstance(issues, list):
                raise TrackerError("unexpected Jira response shape")
            for item in issues:
                parsed = _normalize_jira_issue(item, base_url=base_url)
                if parsed is not None:
                    out.append(parsed)
                    if len(out) >= max_items:
                        break
            token_next = str(resp.get("nextPageToken") or "").strip()
            is_last = bool(resp.get("isLast")) if "isLast" in resp else False
            if is_last or not token_next or token_next in seen_tokens:
                break
            seen_tokens.add(token_next)
            next_token = token_next
            jql_mode = True
        return out


_ADAPTERS: dict[str, TrackerAdapter] = {
    "linear": LinearTrackerAdapter(),
    "jira": JiraTrackerAdapter(),
}


def adapter_for(kind: str) -> TrackerAdapter | None:
    """Return the adapter for ``kind``, or None when tracker sync is disabled."""
    norm = str(kind or "").strip().lower()
    if norm in ("", "none"):
        return None
    adapter = _ADAPTERS.get(norm)
    if adapter is None:
        raise TrackerError(
            f"unknown tracker {kind!r} (expected one of linear, jira, none)"
        )
    return adapter


_SLUG_CHARS: dict[str, str] = {c: c for c in "abcdefghijklmnopqrstuvwxyz0123456789-"}


def _key_slug(key: str) -> str:
    parts: list[str] = []
    prev_dash = True
    for ch in str(key or "").lower():
        mapped = _SLUG_CHARS.get(ch)
        if mapped is None or mapped == "-":
            if not prev_dash:
                parts.append("-")
                prev_dash = True
        else:
            parts.append(mapped)
            prev_dash = False
    if parts and parts[-1] == "-":
        parts.pop()
    return "".join(parts) or "issue"


def _upsert_tracker_contribution(
    root: Path,
    rid: str,
    rmeta: dict,
    tracker_kind: str,
    issue: dict,
    today: str,
) -> tuple[str, Path, dict, str, bool, bool]:
    """Safely upsert a tracker issue into ``context/contributions/`` preserving local Stead fields."""
    repo_slug = rid.removeprefix("repo-")
    repo_kind = str(rmeta.get("kind") or "oss").strip().lower()
    vis = "private" if repo_kind == "own" else "public"
    ext_key = str(issue["external_key"])
    safe_repo = _key_slug(repo_slug)
    safe_tracker = _key_slug(tracker_kind)
    safe_ext = _key_slug(ext_key)
    stem = f"contribution-{safe_repo}-{safe_tracker}-{safe_ext}"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,160}", stem):
        raise TrackerError(f"invalid contribution stem: {stem!r}")
    filename = f"{stem}.md"
    contribs_dir = root / "context" / "contributions"
    contribs_dir.mkdir(parents=True, exist_ok=True)
    existing_path: Path | None = None
    for child in contribs_dir.iterdir():
        if child.name == filename and child.is_file():
            existing_path = child
            break
    if existing_path is not None:
        existed = True
        old_meta, old_body = frontmatter.parse(existing_path.read_text(encoding="utf-8"))
    else:
        existed = False
        old_meta, old_body = {}, ""

    contrib_id = str(old_meta.get("id") or stem)
    meta: dict = {
        **old_meta,
        "id": contrib_id,
        "type": "contribution",
        "title": issue["title"],
        "created": old_meta.get("created") or today,
        "updated": today,
        "repo": rid,
        "kind": "issue",
        "number": int(issue.get("number") or 0),
        "external_tracker": tracker_kind,
        "external_key": ext_key,
        "role": old_meta.get("role") or "author",
        "state": issue.get("state") or "open",
        "ci": old_meta.get("ci") or "none",
        "review": old_meta.get("review") or "none",
        "method": old_meta.get("method") or "spec-kit",
        "visibility": vis,
    }
    if issue.get("url"):
        meta["url"] = issue["url"]

    preserve_body = existed and (bool(old_meta.get("spec_sha")) or bool(old_body.strip()))
    if preserve_body:
        body = old_body
    else:
        desc = str(issue.get("description") or "").strip()
        body = (
            f"# {issue['title']}\n\n{desc}\n"
            if desc
            else f"# {issue['title']}\n\nCached read-only from {tracker_kind.title()} ({ext_key}).\n"
        )

    if existing_path is not None:
        write_path = existing_path
    else:
        base_dir = os.path.abspath(os.fspath(contribs_dir))
        norm_path = os.path.normpath(os.path.join(base_dir, filename))
        if not norm_path.startswith(base_dir + os.sep):
            raise TrackerError(f"refusing path outside contributions dir: {stem!r}")
        write_path = Path(norm_path)

    objects.atomic_write_text(write_path, frontmatter.dumps(meta, body))
    rel_cpath = contribs_dir / filename
    return contrib_id, rel_cpath, meta, body, existed, preserve_body


def sync_tracker(
    root: Path,
    repo_ref: str | None = None,
    *,
    limit: int = 50,
    transport: TransportFn | None = None,
) -> dict:
    """Read-only sync of Linear/Jira issues into ``context/contributions/``.

    Preserves local user/Stead fields (``role``, ``method``, ``profile``, ``tags``,
    ``related``, ``depends_on``, ``acceptance``, ``spec_sha``, ``spec_approved``,
    ``created``) and preserves an existing body whenever ``spec_sha`` is set or
    the body already has non-empty content.
    """
    db.require_db(root)
    today = date.today().isoformat()
    target_rid = ""
    if repo_ref:
        found = objects.find(root, "repo", repo_ref)
        if found is None:
            raise TrackerError(f"repo not found: {repo_ref}")
        target_rid = str(found[1].get("id") or found[0].stem)

    synced_repos: list[str] = []
    synced_ids: list[str] = []
    fetched = n_new = n_updated = 0

    for _rpath, rmeta, _rbody in objects.iter_objects(root, "repo"):
        rid = str(rmeta.get("id") or "")
        if target_rid and rid != target_rid:
            continue
        tracker_kind = str(rmeta.get("tracker") or "").strip().lower()
        adapter = adapter_for(tracker_kind)
        if adapter is None:
            continue
        tracker_project = str(rmeta.get("tracker_project") or "").strip()
        tracker_url = str(rmeta.get("tracker_url") or "").strip()
        if not tracker_project:
            raise TrackerError(f"{rid}: tracker_project is required for {tracker_kind} sync")
        if tracker_kind == "jira" and not tracker_url:
            raise TrackerError(f"{rid}: tracker_url is required for jira sync")

        synced_repos.append(rid)
        issues = adapter.fetch_issues(
            project=tracker_project,
            url=tracker_url,
            limit=limit,
            transport=transport,
        )

        for issue in issues:
            fetched += 1
            contrib_id, _cpath, _meta, _body, existed, _preserved = _upsert_tracker_contribution(
                root, rid, rmeta, tracker_kind, issue, today,
            )
            synced_ids.append(contrib_id)
            if existed:
                n_updated += 1
            else:
                n_new += 1

    conn = db.connect(root)
    try:
        counts = db.reindex_github(conn, root)
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "repos": synced_repos,
        "fetched": fetched,
        "new": n_new,
        "updated": n_updated,
        "contributions": synced_ids,
        "indexed_repos": counts["repos"],
        "indexed_contributions": counts["contributions"],
    }


def verify_linear_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Verify a Linear webhook ``Linear-Signature`` HMAC-SHA256 header in constant time."""
    if not isinstance(raw_body, bytes | bytearray):
        return False
    sig = str(signature_header or "").strip()
    sec = str(secret or "")
    if not sig or not sec:
        return False
    if sig.lower().startswith("sha256="):
        sig = sig[7:].strip()
    expected = hmac.new(sec.encode("utf-8"), bytes(raw_body), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), sig.lower())


def _project_from_key(ext_key: str) -> str:
    head, sep, _rest = str(ext_key or "").strip().partition("-")
    return head.strip() if sep else ""


def _resolve_webhook_repo(
    root: Path,
    kind: str,
    project_key: str,
    repo_ref: str = "",
) -> tuple[str, dict]:
    if repo_ref:
        found = objects.find(root, "repo", repo_ref)
        if found is None:
            raise TrackerError(f"repo not found: {repo_ref}")
        rmeta = found[1]
        rid = str(rmeta.get("id") or found[0].stem)
        return rid, rmeta
    proj_norm = str(project_key or "").strip().upper()
    for rpath, rmeta, _rbody in objects.iter_objects(root, "repo"):
        if str(rmeta.get("tracker") or "").strip().lower() != kind:
            continue
        rproj = str(rmeta.get("tracker_project") or "").strip().upper()
        if proj_norm and rproj == proj_norm:
            return str(rmeta.get("id") or rpath.stem), rmeta
    raise TrackerError(
        f"no repo configured for {kind} project {project_key!r}; pass repo_ref or configure tracker_project"
    )


def ingest_tracker_webhook(
    root: Path,
    kind: str,
    payload: dict,
    *,
    repo_ref: str = "",
) -> dict:
    """Parse a real-time Linear or Jira webhook payload and safely upsert the contribution.

    Preserves local Stead fields (``spec_sha``, ``spec_approved``, ``acceptance``,
    local body, ``role``, ``method``, ``profile``, ``tags``).
    """
    norm_kind = str(kind or "").strip().lower()
    if norm_kind not in ("linear", "jira"):
        raise TrackerError(f"unsupported tracker webhook kind: {kind!r}")
    if not isinstance(payload, dict):
        raise TrackerError("webhook payload must be a JSON object")

    if norm_kind == "linear":
        entity_type = str(payload.get("type") or "Issue").strip()
        if entity_type.lower() != "issue":
            return {"ok": True, "ignored": True, "reason": f"unsupported Linear type {entity_type!r}"}
        action = str(payload.get("action") or "update").strip().lower()
        if action not in ("create", "update", "remove"):
            return {"ok": True, "ignored": True, "reason": f"unsupported Linear action {action!r}"}
        data = payload.get("data")
        if not isinstance(data, dict):
            raise TrackerError("Linear webhook payload missing 'data' object")
        issue = _normalize_linear_node(
            data,
            fallback_url=str(payload.get("url") or "").strip(),
            force_closed=(action == "remove"),
        )
        if issue is None:
            raise TrackerError("Linear webhook issue missing identifier")
        team_obj = data.get("team") if isinstance(data.get("team"), dict) else {}
        project_key = str(team_obj.get("key") or _project_from_key(issue["external_key"])).strip()
        rid, rmeta = _resolve_webhook_repo(root, "linear", project_key, repo_ref=repo_ref)
    else:
        event_name = str(payload.get("webhookEvent") or "").strip().lower()
        if event_name and event_name not in (
            "jira:issue_created",
            "jira:issue_updated",
            "jira:issue_deleted",
        ):
            return {"ok": True, "ignored": True, "reason": f"unsupported Jira event {event_name!r}"}
        issue_obj = payload.get("issue")
        if not isinstance(issue_obj, dict):
            raise TrackerError("Jira webhook payload missing 'issue' object")
        fields = issue_obj.get("fields") if isinstance(issue_obj.get("fields"), dict) else {}
        proj_obj = fields.get("project") if isinstance(fields.get("project"), dict) else {}
        ext_key = str(issue_obj.get("key") or "").strip()
        project_key = str(proj_obj.get("key") or _project_from_key(ext_key)).strip()
        rid, rmeta = _resolve_webhook_repo(root, "jira", project_key, repo_ref=repo_ref)
        issue = _normalize_jira_issue(
            issue_obj,
            base_url=str(rmeta.get("tracker_url") or "").strip(),
            force_closed=(event_name == "jira:issue_deleted"),
        )
        if issue is None:
            raise TrackerError("Jira webhook issue missing key")

    today = date.today().isoformat()
    contrib_id, cpath, meta, body, existed, preserve_body = _upsert_tracker_contribution(
        root, rid, rmeta, norm_kind, issue, today,
    )
    if db.db_path(root).is_file():
        conn = db.connect(root)
        try:
            db.index_contribution(conn, root, cpath, meta, today, body=body)
            conn.commit()
        finally:
            conn.close()
        db.upsert_object(root, "contribution", cpath, meta, body)

    return {
        "ok": True,
        "ignored": False,
        "tracker": norm_kind,
        "repo": rid,
        "contribution": contrib_id,
        "external_key": issue["external_key"],
        "action": "updated" if existed else "created",
        "state": meta["state"],
        "spec_preserved": preserve_body,
    }


_ISSUE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def comment_tracker_issue(
    root: Path,
    repo_id: str,
    issue_key: str,
    body: str,
    *,
    dry_run: bool = False,
    transport: TransportFn | None = None,
) -> dict:
    """Opt-in, confirmation-gated comment back to a Linear or Jira issue.

    Requires ``allow_tracker_comment: true`` on the repo frontmatter.
    """
    found = objects.find(root, "repo", repo_id)
    if found is None:
        raise TrackerError(f"repo not found: {repo_id}")
    _path, meta, _body = found
    if not meta.get("allow_tracker_comment"):
        raise TrackerError(
            f"repo {repo_id} does not allow tracker comments. Set `allow_tracker_comment: true` "
            "(in Repos → Configure or `stead repo set ID --set allow_tracker_comment=true`) to opt in."
        )
    kind = str(meta.get("tracker") or "").strip().lower()
    if kind not in ("linear", "jira"):
        raise TrackerError(f"repo {repo_id} has no configured linear or jira tracker")
    key = str(issue_key or "").strip()
    if not key or not _ISSUE_KEY_RE.match(key):
        raise TrackerError(f"invalid tracker issue key: {issue_key!r}")
    comment_body = str(body or "").strip()
    if not comment_body:
        raise TrackerError("comment body cannot be empty")
    if len(comment_body) > 10000:
        raise TrackerError("comment body exceeds 10,000 characters")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "tracker": kind,
            "repo": repo_id,
            "issue_key": key,
            "body_preview": comment_body[:240],
        }

    send = transport or _default_transport
    if kind == "linear":
        token = (os.environ.get("STEAD_LINEAR_API_KEY") or os.environ.get("LINEAR_API_KEY") or "").strip()
        if not token:
            raise TrackerError("Linear comment requires STEAD_LINEAR_API_KEY or LINEAR_API_KEY")
        url = validate_tracker_url(str(meta.get("tracker_url") or LINEAR_DEFAULT_URL))
        payload = {
            "query": (
                "mutation($issueId: String!, $body: String!) { "
                "commentCreate(input: { issueId: $issueId, body: $body }) { "
                "success comment { id url } } }"
            ),
            "variables": {"issueId": key, "body": comment_body},
        }
        resp = send(
            "POST",
            url,
            {"Authorization": token, "Content-Type": "application/json"},
            json.dumps(payload).encode("utf-8"),
        )
        if resp.get("errors"):
            raise TrackerError(f"Linear comment failed: {resp['errors']}")
        created = ((resp.get("data") or {}).get("commentCreate") or {})
        if not created.get("success"):
            raise TrackerError("Linear commentCreate returned success=false")
        comment = created.get("comment") or {}
        return {
            "ok": True,
            "tracker": "linear",
            "repo": repo_id,
            "issue_key": key,
            "comment_id": str(comment.get("id") or ""),
            "url": str(comment.get("url") or ""),
        }

    # Jira REST v3 comment
    token = (os.environ.get("STEAD_JIRA_TOKEN") or os.environ.get("JIRA_API_TOKEN") or "").strip()
    if not token:
        raise TrackerError("Jira comment requires STEAD_JIRA_TOKEN or JIRA_API_TOKEN")
    base = validate_tracker_url(str(meta.get("tracker_url") or ""))
    email = (os.environ.get("STEAD_JIRA_EMAIL") or os.environ.get("JIRA_EMAIL") or "").strip()
    if email:
        auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
    else:
        auth = f"Bearer {token}"
    url = f"{base}/rest/api/3/issue/{key}/comment"
    adf = {
        "body": {
            "type": "doc",
            "version": 1,
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": comment_body}]}
            ],
        }
    }
    resp = send(
        "POST",
        url,
        {"Authorization": auth, "Content-Type": "application/json", "Accept": "application/json"},
        json.dumps(adf).encode("utf-8"),
    )
    return {
        "ok": True,
        "tracker": "jira",
        "repo": repo_id,
        "issue_key": key,
        "comment_id": str(resp.get("id") or ""),
        "url": str(resp.get("self") or ""),
    }


def _resolve_tracker_state_map(raw_map) -> dict[str, str]:
    merged = dict(DEFAULT_TRACKER_STATE_MAP)
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            ks = str(k or "").strip().lower()
            vs = str(v or "").strip()
            if ks and vs:
                merged[ks] = vs
        return merged
    if isinstance(raw_map, str):
        text = raw_map.strip()
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                return _resolve_tracker_state_map(parsed)
        for part in text.split(","):
            if "=" in part:
                k, _, v = part.partition("=")
            elif ":" in part:
                k, _, v = part.partition(":")
            else:
                continue
            ks, vs = k.strip().lower(), v.strip()
            if ks and vs:
                merged[ks] = vs
        return merged
    if isinstance(raw_map, list):
        for item in raw_map:
            text = str(item or "").strip()
            if "=" in text:
                k, _, v = text.partition("=")
            elif ":" in text:
                k, _, v = text.partition(":")
            else:
                continue
            ks, vs = k.strip().lower(), v.strip()
            if ks and vs:
                merged[ks] = vs
    return merged


def transition_issue(
    root: Path,
    contribution_ref: str,
    target_stage: str,
    *,
    confirm: bool = False,
    transport: TransportFn | None = None,
) -> dict:
    """Opt-in, confirmation-gated upstream state transition for a Linear or Jira issue.

    Refuses unless BOTH ``confirm=True`` AND the owning repo frontmatter has
    ``allow_tracker_transition: true``.
    """
    if not confirm:
        raise TrackerError(
            "tracker state transition refused: explicit confirm=True is required"
        )
    found_c = objects.find(root, "contribution", contribution_ref)
    if found_c is None:
        raise TrackerError(f"contribution not found: {contribution_ref}")
    _cpath, cmeta, _cbody = found_c
    contrib_id = str(cmeta.get("id") or contribution_ref)
    repo_id = str(cmeta.get("repo") or "").strip()
    if not repo_id:
        raise TrackerError(f"contribution {contrib_id} has no owning repo")
    found_r = objects.find(root, "repo", repo_id)
    if found_r is None:
        raise TrackerError(f"repo not found: {repo_id}")
    _rpath, rmeta, _rbody = found_r

    if not safety.truthy(rmeta.get("allow_tracker_transition")):
        raise TrackerError(
            f"repo {repo_id} does not allow tracker transitions. "
            "Set `allow_tracker_transition: true` on the repo to opt in."
        )

    kind = str(cmeta.get("external_tracker") or rmeta.get("tracker") or "").strip().lower()
    if kind not in ("linear", "jira"):
        raise TrackerError(f"contribution {contrib_id} is not linked to a linear or jira tracker")
    key = str(cmeta.get("external_key") or "").strip()
    if not key or not _ISSUE_KEY_RE.match(key):
        raise TrackerError(f"invalid tracker issue key on {contrib_id}: {key!r}")

    stage = str(target_stage or "").strip().lower()
    state_map = _resolve_tracker_state_map(rmeta.get("tracker_state_map"))
    target_state = state_map.get(stage)
    if not target_state:
        raise TrackerError(
            f"unknown transition stage {target_stage!r}; expected one of {sorted(state_map)}"
        )

    send = transport or _default_transport
    if kind == "linear":
        token = (
            os.environ.get("STEAD_LINEAR_API_KEY")
            or os.environ.get("LINEAR_API_KEY")
            or ""
        ).strip()
        if not token:
            raise TrackerError("Linear transition requires STEAD_LINEAR_API_KEY or LINEAR_API_KEY")
        url = validate_tracker_url(str(rmeta.get("tracker_url") or LINEAR_DEFAULT_URL))
        payload = {
            "query": (
                "mutation($id: String!, $stateId: String!) { "
                "issueUpdate(id: $id, input: { stateId: $stateId }) { "
                "success issue { id identifier state { id name } } } }"
            ),
            "variables": {"id": key, "stateId": target_state},
        }
        resp = send(
            "POST",
            url,
            {"Authorization": token, "Content-Type": "application/json", "Accept": "application/json"},
            json.dumps(payload).encode("utf-8"),
        )
        if resp.get("errors"):
            raise TrackerError(f"Linear transition failed: {resp['errors']}")
        updated = (resp.get("data") or {}).get("issueUpdate") or {}
        if not updated.get("success"):
            raise TrackerError("Linear issueUpdate returned success=false")
        issue_res = updated.get("issue") if isinstance(updated.get("issue"), dict) else {}
        state_res = issue_res.get("state") if isinstance(issue_res.get("state"), dict) else {}
        return {
            "ok": True,
            "tracker": "linear",
            "repo": repo_id,
            "contribution": contrib_id,
            "issue_key": key,
            "stage": stage,
            "target_state": target_state,
            "remote_state": str(state_res.get("name") or target_state),
        }

    # Jira REST v3 transition
    token = (
        os.environ.get("STEAD_JIRA_TOKEN")
        or os.environ.get("JIRA_API_TOKEN")
        or ""
    ).strip()
    if not token:
        raise TrackerError("Jira transition requires STEAD_JIRA_TOKEN or JIRA_API_TOKEN")
    base = validate_tracker_url(str(rmeta.get("tracker_url") or ""))
    email = (
        os.environ.get("STEAD_JIRA_EMAIL")
        or os.environ.get("JIRA_EMAIL")
        or ""
    ).strip()
    if email:
        auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
    else:
        auth = f"Bearer {token}"
    url = f"{base}/rest/api/3/issue/{key}/transitions"
    transition_obj = {"id": target_state} if target_state.isdigit() else {"name": target_state}
    send(
        "POST",
        url,
        {"Authorization": auth, "Content-Type": "application/json", "Accept": "application/json"},
        json.dumps({"transition": transition_obj}).encode("utf-8"),
    )
    return {
        "ok": True,
        "tracker": "jira",
        "repo": repo_id,
        "contribution": contrib_id,
        "issue_key": key,
        "stage": stage,
        "target_state": target_state,
        "remote_state": target_state,
    }
