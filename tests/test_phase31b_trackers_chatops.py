"""Phases 31B & 32A tests: tracker webhooks/pagination/transitions, HTTPS-only ChatOps,
VTT/SRT transcript import + extraction, and Raycast/bookmarklet/WorkspaceWatcher."""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

from ctx import (
    autonomy,
    chatops,
    cli,
    db,
    frontmatter,
    inbox_import,
    integrations,
    objects,
    safety,
    spec,
    steer,
    tracker,
)
from tests.test_ctx import make_root

_VALID_SPEC_BODY = (
    "# Implement offline sync cache\n\n"
    "Add a deterministic local cache layer for tracker metadata so the Cockpit renders "
    "recent issues immediately without blocking on external network latency or rate limits "
    "during developer workflows.\n\n"
    "## Acceptance criteria\n\n"
    "- [ ] Cache stores tracker issue metadata atomically in `context/contributions/`\n"
    "- [ ] Existing approved spec bodies remain untouched on re-sync\n\n"
    "## Plan\n\n"
    "1. Edit `ctx/tracker.py` function `sync_tracker` to preserve approved specs.\n"
    "2. Do not touch `ctx/safety.py`.\n"
)


class TrackerPaginationWebhookTransitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        cli.cmd_repo_add(self.root, "Core Service", kind="own", url="https://github.com/acme/core")
        autonomy.set_repo(
            self.root,
            "repo-acme-core",
            extra={
                "tracker": "linear",
                "tracker_project": "ENG",
            },
        )

    def test_jira_410_auto_fallback_to_search_jql_and_pagination(self) -> None:
        seen_urls: list[str] = []

        def fake_jira(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            seen_urls.append(url)
            if "/rest/api/3/search?" in url:
                raise tracker.TrackerError("tracker HTTP 410: Gone", status_code=410)
            if "nextPageToken=tok-2" in url:
                return {
                    "issues": [
                        {
                            "key": "ENG-2",
                            "fields": {
                                "summary": "Second page issue",
                                "description": "Page 2 body",
                                "status": {"name": "Open", "statusCategory": {"key": "new"}},
                            },
                        }
                    ],
                    "isLast": True,
                }
            return {
                "issues": [
                    {
                        "key": "ENG-1",
                        "fields": {
                            "summary": "First page issue",
                            "description": "Page 1 body",
                            "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
                        },
                    }
                ],
                "nextPageToken": "tok-2",
            }

        with unittest.mock.patch.dict(os.environ, {"STEAD_JIRA_TOKEN": "jtok"}, clear=False):
            issues = tracker.JiraTrackerAdapter().fetch_issues(
                project="ENG",
                url="https://acme.atlassian.net",
                limit=10,
                transport=fake_jira,
            )

        self.assertEqual([i["external_key"] for i in issues], ["ENG-1", "ENG-2"])
        self.assertIn("/rest/api/3/search?", seen_urls[0])
        self.assertIn("/rest/api/3/search/jql?", seen_urls[1])
        self.assertIn("/rest/api/3/search/jql?", seen_urls[2])
        self.assertIn("nextPageToken=tok-2", seen_urls[2])

    def test_linear_cursor_pagination_follows_page_info(self) -> None:
        seen_vars: list[dict] = []

        def fake_linear(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            payload = json.loads((body or b"{}").decode("utf-8"))
            seen_vars.append(payload["variables"])
            after = payload["variables"].get("after")
            if not after:
                return {
                    "data": {
                        "issues": {
                            "nodes": [
                                {
                                    "identifier": "ENG-10",
                                    "number": 10,
                                    "title": "First Linear issue",
                                    "state": {"name": "Todo", "type": "unstarted"},
                                }
                            ],
                            "pageInfo": {"hasNextPage": True, "endCursor": "cur-page-2"},
                        }
                    }
                }
            return {
                "data": {
                    "issues": {
                        "nodes": [
                            {
                                "identifier": "ENG-11",
                                "number": 11,
                                "title": "Second Linear issue",
                                "state": {"name": "In Progress", "type": "started"},
                            }
                        ],
                        "pageInfo": {"hasNextPage": False, "endCursor": ""},
                    }
                }
            }

        with unittest.mock.patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "lin_tok"}, clear=False):
            issues = tracker.LinearTrackerAdapter().fetch_issues(
                project="ENG", limit=10, transport=fake_linear,
            )

        self.assertEqual([i["external_key"] for i in issues], ["ENG-10", "ENG-11"])
        self.assertEqual(len(seen_vars), 2)
        self.assertNotIn("after", seen_vars[0])
        self.assertEqual(seen_vars[1]["after"], "cur-page-2")

    def test_verify_linear_signature_and_webhook_upsert_preserves_spec_sha(self) -> None:
        raw_body = json.dumps({
            "action": "create",
            "type": "Issue",
            "data": {
                "identifier": "ENG-77",
                "number": 77,
                "title": "Realtime Linear sync",
                "description": "Initial description from webhook.",
                "url": "https://linear.app/acme/issue/ENG-77",
                "team": {"key": "ENG"},
                "state": {"name": "Todo", "type": "unstarted"},
            },
        }).encode("utf-8")
        secret = "lin_whsec_super_secret_1234"
        good_sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

        self.assertTrue(tracker.verify_linear_signature(raw_body, good_sig, secret))
        self.assertTrue(tracker.verify_linear_signature(raw_body, f"sha256={good_sig}", secret))
        self.assertFalse(tracker.verify_linear_signature(raw_body, "0" * 64, secret))
        self.assertFalse(tracker.verify_linear_signature(raw_body + b" ", good_sig, secret))
        self.assertFalse(tracker.verify_linear_signature(raw_body, good_sig, ""))

        # Ingest initial create webhook
        res1 = tracker.ingest_tracker_webhook(self.root, "linear", json.loads(raw_body))
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["action"], "created")
        cid = res1["contribution"]
        cpath = self.root / "context" / "contributions" / f"{cid}.md"
        self.assertTrue(cpath.is_file())

        # Author + approve local spec with acceptance command
        meta, _body = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        sha = spec.body_hash(_VALID_SPEC_BODY, "pytest -q")
        meta.update({
            "acceptance": "pytest -q",
            "spec_sha": sha,
            "spec_approved": "2026-12-01",
            "role": "assignee",
            "method": "builtin",
        })
        objects.write_object(self.root, "contribution", cpath, meta, _VALID_SPEC_BODY)

        # Ingest live update webhook -> title updates, local spec_sha/acceptance/body preserved!
        update_payload = {
            "action": "update",
            "type": "Issue",
            "data": {
                "identifier": "ENG-77",
                "number": 77,
                "title": "Realtime Linear sync (renamed)",
                "description": "Remote edit must NOT overwrite approved local spec.",
                "team": {"key": "ENG"},
                "state": {"name": "In Progress", "type": "started"},
            },
        }
        res2 = tracker.ingest_tracker_webhook(self.root, "linear", update_payload)
        self.assertEqual(res2["action"], "updated")
        self.assertTrue(res2["spec_preserved"])

        meta2, body2 = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        self.assertEqual(meta2["title"], "Realtime Linear sync (renamed)")
        self.assertEqual(meta2["spec_sha"], sha)
        self.assertEqual(meta2["spec_approved"], "2026-12-01")
        self.assertEqual(meta2["acceptance"], "pytest -q")
        self.assertEqual(body2.strip(), _VALID_SPEC_BODY.strip())

        # Non-Issue event is safely ignored
        ignored = tracker.ingest_tracker_webhook(self.root, "linear", {"type": "Comment", "action": "create", "data": {}})
        self.assertTrue(ignored["ignored"])

    def test_jira_webhook_upsert_parses_adf(self) -> None:
        cli.cmd_repo_add(self.root, "Jira Repo", kind="own", url="https://github.com/acme/jira-repo")
        autonomy.set_repo(
            self.root,
            "repo-acme-jira-repo",
            extra={
                "tracker": "jira",
                "tracker_url": "https://acme.atlassian.net",
                "tracker_project": "OPS",
            },
        )
        payload = {
            "webhookEvent": "jira:issue_created",
            "issue": {
                "key": "OPS-9",
                "fields": {
                    "summary": "Rotate webhook keys",
                    "project": {"key": "OPS"},
                    "description": {
                        "type": "doc",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Rotate keys quarterly."}]}
                        ],
                    },
                    "status": {"name": "Open", "statusCategory": {"key": "new"}},
                },
            },
        }
        res = tracker.ingest_tracker_webhook(self.root, "jira", payload)
        self.assertTrue(res["ok"])
        self.assertEqual(res["external_key"], "OPS-9")
        cpath = self.root / "context" / "contributions" / f"{res['contribution']}.md"
        meta, body = frontmatter.parse(cpath.read_text(encoding="utf-8"))
        self.assertEqual(meta["url"], "https://acme.atlassian.net/browse/OPS-9")
        self.assertIn("Rotate keys quarterly.", body)

    def test_transition_issue_refuses_without_confirm_and_opt_in_then_executes(self) -> None:
        # Seed contribution via webhook
        res = tracker.ingest_tracker_webhook(
            self.root,
            "linear",
            {
                "action": "create",
                "type": "Issue",
                "data": {
                    "identifier": "ENG-55",
                    "number": 55,
                    "title": "Ship transitions",
                    "team": {"key": "ENG"},
                    "state": {"name": "Todo", "type": "unstarted"},
                },
            },
        )
        cid = res["contribution"]

        # 1. Refused without confirm=True
        with self.assertRaises(tracker.TrackerError):
            tracker.transition_issue(self.root, cid, "drafted", confirm=False)

        # 2. Refused even with confirm=True when allow_tracker_transition is not enabled
        with self.assertRaises(tracker.TrackerError):
            tracker.transition_issue(self.root, cid, "drafted", confirm=True)

        # 3. Enable allow_tracker_transition + custom tracker_state_map on Linear repo
        rpath, rmeta, rbody = objects.find(self.root, "repo", "repo-acme-core")
        rmeta["allow_tracker_transition"] = "true"
        rmeta["tracker_state_map"] = json.dumps({"published": "Ready for Review"})
        objects.write_object(self.root, "repo", rpath, rmeta, rbody)

        seen_linear: list[dict] = []

        def fake_linear(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            data = json.loads((body or b"{}").decode("utf-8"))
            seen_linear.append(data)
            return {
                "data": {
                    "issueUpdate": {
                        "success": True,
                        "issue": {"id": "id-55", "identifier": "ENG-55", "state": {"id": "s1", "name": "Ready for Review"}},
                    }
                }
            }

        with unittest.mock.patch.dict(os.environ, {"STEAD_LINEAR_API_KEY": "lin_tok"}, clear=False):
            out = tracker.transition_issue(
                self.root, cid, "published", confirm=True, transport=fake_linear,
            )
        self.assertTrue(out["ok"])
        self.assertEqual(out["target_state"], "Ready for Review")
        self.assertIn("issueUpdate", seen_linear[0]["query"])
        self.assertEqual(seen_linear[0]["variables"]["id"], "ENG-55")
        self.assertEqual(seen_linear[0]["variables"]["stateId"], "Ready for Review")

        # 4. Jira transition hits POST /rest/api/3/issue/{key}/transitions
        cli.cmd_repo_add(self.root, "Jira App", kind="own", url="https://github.com/acme/jira-app")
        jpath, jmeta, jbody = objects.find(self.root, "repo", "repo-acme-jira-app")
        jmeta.update({
            "tracker": "jira",
            "tracker_url": "https://acme.atlassian.net",
            "tracker_project": "APP",
            "allow_tracker_transition": "true",
        })
        objects.write_object(self.root, "repo", jpath, jmeta, jbody)
        jres = tracker.ingest_tracker_webhook(
            self.root,
            "jira",
            {
                "webhookEvent": "jira:issue_created",
                "issue": {
                    "key": "APP-8",
                    "fields": {"summary": "Jira task", "project": {"key": "APP"}},
                },
            },
        )
        seen_jira: list[tuple[str, str, dict]] = []

        def fake_jira(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
            seen_jira.append((method, url, json.loads((body or b"{}").decode("utf-8"))))
            return {}

        with unittest.mock.patch.dict(os.environ, {"STEAD_JIRA_TOKEN": "jtok"}, clear=False):
            jout = tracker.transition_issue(
                self.root, jres["contribution"], "merged", confirm=True, transport=fake_jira,
            )
        self.assertTrue(jout["ok"])
        self.assertEqual(jout["target_state"], "Done")
        self.assertEqual(seen_jira[0][0], "POST")
        self.assertEqual(seen_jira[0][1], "https://acme.atlassian.net/rest/api/3/issue/APP-8/transitions")
        self.assertEqual(seen_jira[0][2], {"transition": {"name": "Done"}})


class ChatOpsSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)
        chatops.clear_replay_cache()
        cli.cmd_repo_add(self.root, "Core", kind="own", url="https://github.com/acme/core")
        self.cpath = self.root / "context" / "contributions" / "contribution-acme-core-issue-1.md"
        objects.write_object(
            self.root,
            "contribution",
            self.cpath,
            {
                "id": "contribution-acme-core-issue-1",
                "type": "contribution",
                "title": "Implement offline sync cache",
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "repo": "repo-acme-core",
                "kind": "issue",
                "number": 1,
                "role": "author",
                "state": "open",
            },
            _VALID_SPEC_BODY,
        )

    def test_https_and_verified_invariants_unconditionally_enforced(self) -> None:
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.handle_chatops_action(
                self.root,
                provider="slack",
                action="status",
                target_id="",
                is_https=False,
                verified=True,
            )
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.handle_chatops_action(
                self.root,
                provider="slack",
                action="status",
                target_id="",
                is_https=True,
                verified=False,
            )
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.require_https_url("http://127.0.0.1:8765/chatops")
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.require_https_url("https://169.254.169.254/chatops")
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.handle_chatops_action(
                self.root,
                provider="slack",
                action="merge",
                target_id="contribution-acme-core-issue-1",
                is_https=True,
                verified=True,
            )

    def test_slack_hmac_replay_window_and_nonce_protection(self) -> None:
        secret = "slack_signing_secret_xyz"
        body = b'{"type":"block_actions","user":{"id":"U1"}}'
        now = 1_700_000_000.0
        ts = str(int(now - 10))
        sig = "v0=" + hmac.new(
            secret.encode("utf-8"),
            f"v0:{ts}:".encode() + body,
            hashlib.sha256,
        ).hexdigest()

        # First valid delivery passes
        self.assertTrue(chatops.verify_slack_request(body, ts, sig, secret, now=now))
        # Exact replay of same delivery MUST be rejected
        self.assertFalse(chatops.verify_slack_request(body, ts, sig, secret, now=now + 1))

        # Stale timestamp (>300s old) MUST be rejected
        stale_ts = str(int(now - 301))
        stale_sig = "v0=" + hmac.new(
            secret.encode("utf-8"),
            f"v0:{stale_ts}:".encode() + body,
            hashlib.sha256,
        ).hexdigest()
        self.assertFalse(chatops.verify_slack_request(body, stale_ts, stale_sig, secret, now=now))

        # Tampered body MUST be rejected
        fresh_ts = str(int(now - 2))
        fresh_sig = "v0=" + hmac.new(
            secret.encode("utf-8"),
            f"v0:{fresh_ts}:".encode() + body,
            hashlib.sha256,
        ).hexdigest()
        self.assertFalse(chatops.verify_slack_request(body + b"!", fresh_ts, fresh_sig, secret, now=now))

    def test_telegram_and_discord_verifiers(self) -> None:
        self.assertTrue(chatops.verify_telegram_request("a" * 20, "a" * 20, nonce="upd-1", now=1000.0))
        # Replayed nonce rejected
        self.assertFalse(chatops.verify_telegram_request("a" * 20, "a" * 20, nonce="upd-1", now=1001.0))
        # Too short (<16 chars) rejected
        self.assertFalse(chatops.verify_telegram_request("short-secret", "short-secret"))
        # Mismatch rejected
        self.assertFalse(chatops.verify_telegram_request("a" * 20, "b" * 20))

        # Discord missing cryptography raises clear ChatOpsSecurityError
        with unittest.mock.patch.dict(
            sys.modules,
            {
                "cryptography": None,
                "cryptography.exceptions": None,
                "cryptography.hazmat": None,
                "cryptography.hazmat.primitives": None,
                "cryptography.hazmat.primitives.asymmetric": None,
                "cryptography.hazmat.primitives.asymmetric.ed25519": None,
            },
        ):
            with self.assertRaises(chatops.ChatOpsSecurityError) as ctx:
                chatops.verify_discord_request(b"{}", "1700000000", "00" * 64, "11" * 32)
            self.assertIn("stead[security]", str(ctx.exception))

        # If cryptography happens to be installed, verify a real Ed25519 signature too
        if importlib.util.find_spec("cryptography") is not None:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

            priv = Ed25519PrivateKey.generate()
            pub_hex = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
            ts = "1700000000"
            body = b'{"type":1}'
            sig_hex = priv.sign(ts.encode("utf-8") + body).hex()
            self.assertTrue(chatops.verify_discord_request(body, ts, sig_hex, pub_hex, now=1700000005.0))
            self.assertFalse(chatops.verify_discord_request(body, ts, sig_hex, pub_hex, now=1700000006.0))

    def test_hash_pinned_approve_spec_steer_stop_and_status(self) -> None:
        cid = "contribution-acme-core-issue-1"
        expected_sha = spec.body_hash(_VALID_SPEC_BODY)

        # Missing expected_spec_sha rejected
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.handle_chatops_action(
                self.root,
                provider="slack",
                action="approve_spec",
                target_id=cid,
                expected_spec_sha="",
                is_https=True,
                verified=True,
            )

        # Mismatched expected_spec_sha (stale/tampered card) rejected
        with self.assertRaises(chatops.ChatOpsSecurityError):
            chatops.handle_chatops_action(
                self.root,
                provider="slack",
                action="approve_spec",
                target_id=cid,
                expected_spec_sha="deadbeef" * 8,
                is_https=True,
                verified=True,
            )

        # Matching expected_spec_sha succeeds
        approved = chatops.handle_chatops_action(
            self.root,
            provider="slack",
            action="approve_spec",
            target_id=cid,
            expected_spec_sha=expected_sha,
            is_https=True,
            verified=True,
        )
        self.assertTrue(approved["ok"])
        self.assertEqual(approved["sha"], expected_sha)

        # Steer queues note
        steered = chatops.handle_chatops_action(
            self.root,
            provider="telegram",
            action="steer",
            target_id=cid,
            note="Keep cache TTL under 60 seconds.",
            is_https=True,
            verified=True,
        )
        self.assertTrue(steered["ok"])
        self.assertEqual(len(steer.list_steers(self.root, cid, pending_only=True)), 1)

        # Stop factory creates stop file
        self.assertFalse(safety.stopped(self.root))
        stopped = chatops.handle_chatops_action(
            self.root,
            provider="discord",
            action="stop_factory",
            target_id="",
            is_https=True,
            verified=True,
        )
        self.assertTrue(stopped["stopped"])
        self.assertTrue(safety.stopped(self.root))

        # Status returns read-only summary
        st = chatops.handle_chatops_action(
            self.root,
            provider="slack",
            action="status",
            target_id=cid,
            is_https=True,
            verified=True,
        )
        self.assertTrue(st["ok"])
        self.assertTrue(st["factory_stopped"])
        self.assertEqual(st["target"]["id"], cid)
        self.assertTrue(st["target"]["spec_approved"])

    def test_wss_endpoint_validation_and_socket_mode_probe(self) -> None:
        self.assertIsInstance(chatops.socket_mode_available(), bool)
        self.assertEqual(
            chatops.validate_wss_endpoint("wss://wss-primary.slack.com/link/"),
            "wss://wss-primary.slack.com/link",
        )
        for bad in (
            "ws://wss-primary.slack.com/link",
            "http://wss-primary.slack.com/link",
            "https://wss-primary.slack.com/link",
            "wss://127.0.0.1:8765/ws",
            "wss://localhost/ws",
            "wss://169.254.169.254/latest",
            "",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(chatops.ChatOpsSecurityError):
                    chatops.validate_wss_endpoint(bad)


class TranscriptImportAndExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name))
        db.init_db(self.root)

    def test_vtt_import_strips_headers_and_raw_timestamps(self) -> None:
        vtt = (
            b"WEBVTT - Weekly Architecture Sync\n"
            b"Kind: captions\n"
            b"Language: en\n\n"
            b"NOTE internal comment that should be stripped\n\n"
            b"1\n"
            b"00:00:01.000 --> 00:00:04.500 align:start\n"
            b"<v Alice>TODO: update the Jira JQL endpoint docs.</v>\n\n"
            b"2\n"
            b"00:01:05.200 --> 00:01:09.000\n"
            b"<v Bob>Decision: require HTTPS for all ChatOps callbacks.</v>\n"
        )
        written = inbox_import.import_bytes(self.root, "arch-sync.vtt", vtt)
        self.assertEqual(len(written), 1)
        note_text = (self.root / "inbox" / written[0]["name"]).read_text(encoding="utf-8")
        self.assertIn("Weekly Architecture Sync", note_text)
        self.assertIn("[00:01] Alice: TODO: update the Jira JQL endpoint docs.", note_text)
        self.assertIn("[01:05] Bob: Decision: require HTTPS for all ChatOps callbacks.", note_text)
        self.assertNotIn("WEBVTT", note_text)
        self.assertNotIn("-->", note_text)
        self.assertNotIn("internal comment", note_text)

    def test_srt_import_and_extract_transcript_items(self) -> None:
        srt = (
            b"1\r\n"
            b"00:00:02,000 --> 00:00:05,500\r\n"
            b"<i>Alice:</i> Action: add webhook HMAC verification.\r\n\r\n"
            b"2\r\n"
            b"00:00:08,100 --> 00:00:12,000\r\n"
            b"Bob: @carol will benchmark workspace watcher polling.\r\n\r\n"
            b"3\r\n"
            b"01:02:03,400 --> 01:02:06,000\r\n"
            b"Carol: Agreed: keep zero mandatory runtime dependencies.\r\n"
        )
        written = inbox_import.import_bytes(self.root, "standup.srt", srt)
        self.assertEqual(len(written), 1)
        note_text = (self.root / "inbox" / written[0]["name"]).read_text(encoding="utf-8")
        self.assertIn("[00:02] Alice: Action: add webhook HMAC verification.", note_text)
        self.assertIn("[00:08] Bob: @carol will benchmark workspace watcher polling.", note_text)
        self.assertIn("[01:02:03] Carol: Agreed: keep zero mandatory runtime dependencies.", note_text)
        self.assertNotIn("-->", note_text)

        combined = note_text + "\n- [ ] Write release notes\nTODO: tag v0.2\n"
        extracted = inbox_import.extract_transcript_items(combined)
        self.assertIn("add webhook HMAC verification.", extracted["action_items"])
        self.assertIn("@carol will benchmark workspace watcher polling.", extracted["action_items"])
        self.assertIn("Write release notes", extracted["action_items"])
        self.assertIn("tag v0.2", extracted["action_items"])
        self.assertIn("keep zero mandatory runtime dependencies.", extracted["decisions"])
        self.assertEqual(extracted["speakers"], ["Alice", "Bob", "Carol"])


class IntegrationsAndWatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_root(Path(self._tmp.name) / "my stead root")

    def test_raycast_scripts_and_web_clipper_bookmarklet(self) -> None:
        cap = integrations.render_raycast_capture_script(self.root)
        self.assertIn("@raycast.schemaVersion 1", cap)
        self.assertIn('stead --root "$ROOT" capture', cap)
        self.assertIn("'"+str(self.root.resolve())+"'", cap)

        srch = integrations.render_raycast_search_script(self.root)
        self.assertIn("@raycast.schemaVersion 1", srch)
        self.assertIn('stead --root "$ROOT" context search "$1" --json', srch)

        bm = integrations.render_web_clipper_bookmarklet("http://127.0.0.1:8765/")
        self.assertTrue(bm.startswith("javascript:"))
        self.assertIn("document.title", bm)
        self.assertIn("location.href", bm)
        self.assertIn("getSelection", bm)
        self.assertIn("http://127.0.0.1:8765", bm)

        with self.assertRaises(ValueError):
            integrations.render_web_clipper_bookmarklet("javascript:alert(1)")

    def test_workspace_watcher_poll_once_and_stdlib_fallback(self) -> None:
        (self.root / "context" / "documents").mkdir(parents=True, exist_ok=True)
        (self.root / "inbox").mkdir(parents=True, exist_ok=True)
        watcher = integrations.WorkspaceWatcher(self.root)
        self.assertEqual(watcher.poll_once(), [])

        # Add a markdown file in context/ and a non-markdown/hidden file to ignore
        doc = self.root / "context" / "documents" / "notes.md"
        doc.write_text("# Notes\n\nInitial.\n", encoding="utf-8")
        (self.root / "inbox" / "ignore.tmp").write_text("x", encoding="utf-8")
        (self.root / "inbox" / ".hidden.md").write_text("x", encoding="utf-8")

        self.assertEqual(watcher.poll_once(), ["context/documents/notes.md"])
        self.assertEqual(watcher.poll_once(), [])

        # Modify file (size changes so diff is deterministic even within same mtime tick)
        doc.write_text("# Notes\n\nUpdated from Obsidian with extra text.\n", encoding="utf-8")
        self.assertEqual(watcher.poll_once(), ["context/documents/notes.md"])

        # Add inbox note and delete context doc
        note = self.root / "inbox" / "meeting.md"
        note.write_text("# Meeting\n", encoding="utf-8")
        doc.unlink()
        self.assertEqual(
            watcher.poll_once(),
            ["context/documents/notes.md", "inbox/meeting.md"],
        )

        # Test watch() stdlib polling fallback cleanly stops on stop_event
        stop = threading.Event()
        seen_batches: list[list[str]] = []

        def trigger_change() -> None:
            note.write_text("# Meeting\n\nEdited externally.\n", encoding="utf-8")

        timer = threading.Timer(0.08, trigger_change)
        timer.start()
        try:
            with unittest.mock.patch("ctx.integrations.watchfiles_available", return_value=False):
                for batch in watcher.watch(stop_event=stop, poll_interval=0.05):
                    seen_batches.append(batch)
                    stop.set()
        finally:
            timer.cancel()
        self.assertEqual(seen_batches, [["inbox/meeting.md"]])


if __name__ == "__main__":
    unittest.main()
