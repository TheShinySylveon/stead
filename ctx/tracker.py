"""Read-only external issue tracker adapters (Linear GraphQL & Jira REST).

Design rules:
- READ-ONLY: only GraphQL ``query`` (Linear) and ``GET /rest/api/3/search`` (Jira).
  Never creates, updates, comments on, or transitions upstream issues.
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

from ctx import db, frontmatter, models, objects

TRACKER_KINDS = ("", "none", "linear", "jira")
LINEAR_DEFAULT_URL = "https://api.linear.app/graphql"
TRACKER_TIMEOUT = 30
_PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

TransportFn = Callable[[str, str, dict[str, str], bytes | None], dict]


class TrackerError(Exception):
    pass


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
        raise TrackerError(f"tracker HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TrackerError(f"tracker request failed: {exc}") from exc
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise TrackerError("tracker returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise TrackerError("tracker returned non-object JSON payload")
    return data


def _extract_number(key: str, raw_num=None) -> int:
    if raw_num is not None:
        try:
            val = int(raw_num)
            if val >= 0:
                return val
        except (TypeError, ValueError):
            pass  # non-numeric raw_num falls back to trailing digits in key
    match = re.search(r"(\d+)$", str(key or "").strip())
    return int(match.group(1)) if match else 0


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


class TrackerAdapter(Protocol):
    kind: str

    def fetch_issues(
        self,
        *,
        project: str,
        url: str = "",
        limit: int = 50,
        transport: TransportFn | None = None,
    ) -> list[dict]:
        """Fetch open issues read-only and return normalized issue dicts."""


class LinearTrackerAdapter:
    """Read-only adapter for Linear GraphQL API."""

    kind = "linear"

    _QUERY = (
        "query($teamKey: String!, $first: Int!) {"
        " issues(filter: {"
        " team: { key: { eq: $teamKey } },"
        " state: { type: { nin: [\"completed\", \"canceled\"] } }"
        " }, first: $first) {"
        " nodes { identifier number title description url state { name type } updatedAt }"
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
        payload = json.dumps({
            "query": self._QUERY,
            "variables": {
                "teamKey": team_key,
                "first": max(1, min(int(limit or 50), 250)),
            },
        }).encode("utf-8")
        headers = {
            "Authorization": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        resp = sender("POST", endpoint, headers, payload)
        if resp.get("errors"):
            first_err = resp["errors"][0] if isinstance(resp["errors"], list) else resp["errors"]
            msg = first_err.get("message") if isinstance(first_err, dict) else str(first_err)
            raise TrackerError(f"Linear GraphQL error: {msg}")
        nodes = ((resp.get("data") or {}).get("issues") or {}).get("nodes") or []
        if not isinstance(nodes, list):
            raise TrackerError("unexpected Linear response shape")
        out: list[dict] = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            ext_key = str(node.get("identifier") or "").strip()
            if not ext_key:
                continue
            state_obj = node.get("state") if isinstance(node.get("state"), dict) else {}
            state_type = str(state_obj.get("type") or "").strip().lower()
            state_name = str(state_obj.get("name") or "").strip().lower()
            norm_state = (
                "closed"
                if state_type in ("completed", "canceled")
                or state_name in ("done", "closed", "canceled", "cancelled")
                else "open"
            )
            num = _extract_number(ext_key, node.get("number"))
            out.append({
                "external_key": ext_key,
                "number": num,
                "title": str(node.get("title") or ext_key).strip(),
                "description": str(node.get("description") or "").strip(),
                "url": str(node.get("url") or "").strip(),
                "state": norm_state,
                "tracker_state": str(state_obj.get("name") or "").strip(),
            })
        return out


class JiraTrackerAdapter:
    """Read-only adapter for Jira Cloud/Server REST v3 search API."""

    kind = "jira"

    def fetch_issues(
        self,
        *,
        project: str,
        url: str = "",
        limit: int = 50,
        transport: TransportFn | None = None,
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

        qs = urlencode({
            "jql": f'project = "{proj_key}" AND statusCategory != Done ORDER BY updated DESC',
            "maxResults": str(max(1, min(int(limit or 50), 100))),
            "fields": "summary,description,status,updated",
        })
        endpoint = f"{base_url}/rest/api/3/search?{qs}"
        headers = {
            "Authorization": auth_header,
            "Accept": "application/json",
        }
        sender = transport or _default_transport
        resp = sender("GET", endpoint, headers, None)
        issues = resp.get("issues") or []
        if not isinstance(issues, list):
            raise TrackerError("unexpected Jira response shape")
        out: list[dict] = []
        for item in issues:
            if not isinstance(item, dict):
                continue
            ext_key = str(item.get("key") or "").strip()
            if not ext_key:
                continue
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
                if cat_key == "done" or status_name in ("done", "closed", "resolved")
                else "open"
            )
            desc = _adf_to_text(fields.get("description")).strip()
            browse_url = str(
                fields.get("url")
                or f"{base_url}/browse/{ext_key}"
                or item.get("self")
                or ""
            ).strip()
            out.append({
                "external_key": ext_key,
                "number": _extract_number(ext_key),
                "title": str(fields.get("summary") or ext_key).strip(),
                "description": desc,
                "url": browse_url,
                "state": norm_state,
                "tracker_state": str(status_obj.get("name") or "").strip(),
            })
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


def _key_slug(key: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", str(key or "").lower()).strip("-") or "issue"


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
        repo_slug = rid.removeprefix("repo-")
        repo_kind = str(rmeta.get("kind") or "oss").strip().lower()
        vis = "private" if repo_kind == "own" else "public"

        for issue in issues:
            fetched += 1
            ext_key = str(issue["external_key"])
            stem = f"contribution-{repo_slug}-{tracker_kind}-{_key_slug(ext_key)}"
            cpath = root / "context" / "contributions" / f"{stem}.md"
            existed = cpath.is_file()
            if existed:
                old_meta, old_body = frontmatter.parse(cpath.read_text(encoding="utf-8"))
            else:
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

            objects.atomic_write_text(cpath, frontmatter.dumps(meta, body))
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
