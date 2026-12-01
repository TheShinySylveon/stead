"""Phase 14B tests: context_read JIT tool, timeline visibility, bundle stop-words/recency,
.stead/ complete export + offline hydration, model-drafted compaction, Anthropic system caching & 429 retry."""

from __future__ import annotations

import email.message
import io
import json
import subprocess
import tempfile
import unittest
import unittest.mock as mock
import urllib.error
from datetime import date, timedelta
from pathlib import Path

from ctx import agent, bundle, db, events, factory, frontmatter, models, objects, spec, spend, stead_publish


def _init_git_repo(repo: Path, files: dict[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@stead.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Stead Test"], cwd=repo, check=True, capture_output=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


class ContextReadAndTimelineTests(unittest.TestCase):
    def test_context_read_returns_body_and_enforces_oss_privacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "stead"
            repo = base / "repo"
            for folder in ("projects", "tasks", "documents", "meetings",
                           "repos", "contributions", "actors"):
                (root / "context" / folder).mkdir(parents=True)
            (root / "inbox").mkdir()
            _init_git_repo(repo, {"app.py": "x = 1\n"})

            # OSS repo so private documents must be blocked by context_read!
            (root / "context" / "repos" / "oss.md").write_text(
                frontmatter.dumps({
                    "id": "repo-oss", "type": "repo", "title": "OSS Repo", "kind": "oss",
                    "status": "active", "reach": "observe", "trust_checks": "host",
                    "require_tests": "false", "code_path": repo.as_posix(),
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, ""),
                encoding="utf-8",
            )
            (root / "context" / "documents" / "pub-guide.md").write_text(
                frontmatter.dumps({
                    "id": "doc-pub-guide", "type": "document", "title": "Public Guide",
                    "repo": "repo-oss", "visibility": "public",
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, "PUBLIC_GUIDE_CONTENT: use camelCase.\n"),
                encoding="utf-8",
            )
            (root / "context" / "documents" / "secret-notes.md").write_text(
                frontmatter.dumps({
                    "id": "doc-secret-notes", "type": "document", "title": "Private Strategy",
                    "repo": "repo-oss", "visibility": "private",
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, "TOP_SECRET_STRATEGY\n"),
                encoding="utf-8",
            )
            (root / "context" / "contributions" / "c1.md").write_text(
                frontmatter.dumps({
                    "id": "c1", "type": "contribution", "title": "Update constant",
                    "repo": "repo-oss", "kind": "issue", "number": 1, "state": "open",
                    "visibility": "public", "tags": ["feature-spec"],
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, (
                    "Update `app.py` constant `x` from 1 to 2 following the public repository guide "
                    "without touching any unrelated files, leaking private context, or breaking any "
                    "existing repository conventions during the build.\n\n"
                    "## Acceptance criteria\n- [ ] `app.py` sets `x = 2`\n\n"
                    "## Plan\n- Edit `app.py` to change `x = 1` to `x = 2`.\n"
                )),
                encoding="utf-8",
            )
            db.init_db(root)
            spec.approve(root, "c1")

            seen_prompts: list[str] = []
            replies = [
                json.dumps({"action": "plan", "summary": "Read public guide and update app.py"}),
                json.dumps({"action": "context_read", "id": "doc-pub-guide"}),
                json.dumps({"action": "context_read", "id": "doc-secret-notes"}),
                json.dumps({"action": "edit", "path": "app.py", "old": "x = 1", "new": "x = 2"}),
                json.dumps({"action": "finish", "summary": "Updated x to 2"}),
            ]

            def fake_responder(p: str) -> str:
                seen_prompts.append(p)
                return replies.pop(0)

            res = agent.build(root, "c1", responder=fake_responder, max_steps=10)
            self.assertTrue(res["ok"])
            self.assertTrue(any("PUBLIC_GUIDE_CONTENT" in p for p in seen_prompts))
            self.assertFalse(any("TOP_SECRET_STRATEGY" in p for p in seen_prompts))
            self.assertTrue(any("object is private" in p for p in seen_prompts))

    def test_timeline_filters_visibility_before_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "context" / "documents").mkdir(parents=True)
            # 12 newer private docs + 2 older public docs.
            # With limit=5 and include_private=False, the 2 public docs MUST appear!
            for i in range(12):
                (root / "context" / "documents" / f"priv-{i:02d}.md").write_text(
                    frontmatter.dumps({
                        "id": f"doc-priv-{i:02d}", "type": "document", "title": f"Priv {i}",
                        "visibility": "private", "created": "2026-11-20", "updated": f"2026-11-{10 + i:02d}",
                    }, "private\n"),
                    encoding="utf-8",
                )
            for i in range(2):
                (root / "context" / "documents" / f"pub-{i}.md").write_text(
                    frontmatter.dumps({
                        "id": f"doc-pub-{i}", "type": "document", "title": f"Pub {i}",
                        "visibility": "public", "created": "2026-01-01", "updated": f"2026-01-0{i + 1}",
                    }, "public\n"),
                    encoding="utf-8",
                )
            rows = stead_publish.timeline(root, limit=5, include_private=False)
            ids = [r["id"] for r in rows]
            self.assertIn("doc-pub-0", ids)
            self.assertIn("doc-pub-1", ids)
            self.assertFalse(any(i.startswith("doc-priv-") for i in ids))


class BundleRankingAndSteadRoundTripTests(unittest.TestCase):
    def test_stop_words_unified_stale_days_and_recency_weighting(self) -> None:
        self.assertEqual(bundle.STALE_DAYS, factory.STALE_DAYS)
        terms = bundle._extract_query_terms("The spec should update the redis cache eviction policy!")
        self.assertNotIn("the", terms.split())
        self.assertNotIn("should", terms.split())
        self.assertIn("redis", terms.split())
        self.assertIn("eviction", terms.split())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for folder in ("repos", "contributions", "documents"):
                (root / "context" / folder).mkdir(parents=True)
            (root / "context" / "repos" / "demo.md").write_text(
                frontmatter.dumps({
                    "id": "repo-demo", "type": "repo", "title": "Demo", "kind": "own",
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, ""),
                encoding="utf-8",
            )
            today = date.today()
            fresh_date = (today - timedelta(days=2)).isoformat()
            stale_date = (today - timedelta(days=200)).isoformat()
            (root / "context" / "documents" / "old.md").write_text(
                frontmatter.dumps({
                    "id": "doc-old-cache", "type": "document", "title": "Cache architecture",
                    "repo": "repo-demo", "visibility": "public",
                    "created": stale_date, "updated": stale_date,
                }, "Redis cache eviction architecture notes.\n"),
                encoding="utf-8",
            )
            (root / "context" / "documents" / "fresh.md").write_text(
                frontmatter.dumps({
                    "id": "doc-fresh-cache", "type": "document", "title": "Cache architecture",
                    "repo": "repo-demo", "visibility": "public",
                    "created": fresh_date, "updated": fresh_date,
                }, "Redis cache eviction architecture notes.\n"),
                encoding="utf-8",
            )
            (root / "context" / "contributions" / "c1.md").write_text(
                frontmatter.dumps({
                    "id": "c1", "type": "contribution", "title": "Redis cache eviction",
                    "repo": "repo-demo", "kind": "issue", "number": 1, "state": "open",
                    "created": fresh_date, "updated": fresh_date,
                }, "Improve redis cache eviction behavior.\n"),
                encoding="utf-8",
            )
            db.init_db(root)
            res = bundle.assemble_bundle(root, "c1", budget=12000)
            rel_ids = [it["id"] for it in res["items"] if it["tier"] == "relevant"]
            self.assertEqual(rel_ids[:2], ["doc-fresh-cache", "doc-old-cache"])

    def test_stead_export_complete_and_offline_hydration_on_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            src_root = base / "src-stead"
            dst_root = base / "dst-stead"
            code = base / "code"
            code.mkdir()
            for folder in ("repos", "contributions", "documents"):
                (src_root / "context" / folder).mkdir(parents=True)
                (dst_root / "context" / folder).mkdir(parents=True)
            repo_meta = {
                "id": "repo-demo", "type": "repo", "title": "Demo", "kind": "own",
                "trigger": "watch", "reach": "build", "forge": "github",
                "code_path": code.as_posix(),
                "created": "2026-01-01", "updated": "2026-01-01",
            }
            (src_root / "context" / "repos" / "demo.md").write_text(frontmatter.dumps(repo_meta, ""), encoding="utf-8")
            (dst_root / "context" / "repos" / "demo.md").write_text(frontmatter.dumps(repo_meta, ""), encoding="utf-8")
            (src_root / "context" / "contributions" / "c1.md").write_text(
                frontmatter.dumps({
                    "id": "c1", "type": "contribution", "title": "Spec One", "repo": "repo-demo",
                    "kind": "issue", "number": 1, "state": "open", "visibility": "public",
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, "Spec body.\n"),
                encoding="utf-8",
            )
            (src_root / "context" / "documents" / "adr-1.md").write_text(
                frontmatter.dumps({
                    "id": "doc-adr-1", "type": "document", "title": "ADR 1: Stdlib only",
                    "repo": "repo-demo", "visibility": "public", "tags": ["decision"],
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, "Use Python stdlib only.\n"),
                encoding="utf-8",
            )
            (src_root / "context" / "documents" / "roadmap.md").write_text(
                frontmatter.dumps({
                    "id": "doc-roadmap", "type": "document", "title": "Product Roadmap",
                    "repo": "repo-demo", "visibility": "public", "tags": ["roadmap"],
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, "# Roadmap\n- Ship v0.2\n"),
                encoding="utf-8",
            )

            pub = stead_publish.publish_stead_dir(src_root, "repo-demo")
            self.assertTrue((code / ".stead" / "autonomy.toml").is_file())
            self.assertIn('reach = "build"', (code / ".stead" / "autonomy.toml").read_text(encoding="utf-8"))
            self.assertTrue((code / ".stead" / "roadmap.md").is_file())
            self.assertEqual(pub["decisions"], 1)
            self.assertTrue((code / ".stead" / "decisions" / "doc-adr-1.md").is_file())

            # Running init_db on a fresh Stead workspace pointing at the same code checkout
            # hydrates specs and decisions offline into context/ and indexes them.
            db.init_db(dst_root)
            self.assertIsNotNone(objects.find(dst_root, "contribution", "c1"))
            self.assertIsNotNone(objects.find(dst_root, "document", "doc-adr-1"))


class ModelTransportAndCompactionTests(unittest.TestCase):
    def test_anthropic_system_prompt_caching_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            models.set_model(
                root, provider="anthropic", name="claude-sonnet-4-5",
                api_key="sk-ant-test-key", max_tokens=4096, prompt_caching=True,
            )
            # Re-saving without specifying max_tokens/prompt_caching must preserve them!
            pub = models.set_model(root, provider="anthropic", name="claude-sonnet-4-5")
            self.assertEqual(pub["max_tokens"], 4096)
            self.assertTrue(pub["prompt_caching"])

            settings = models.resolve(root, "build")
            url, headers, body = models._request(settings, "Turn 1 user prompt", 0.0, system="Stable system prompt")
            self.assertTrue(url.endswith("/messages"))
            self.assertEqual(headers.get("anthropic-beta"), "prompt-caching-2024-07-31")
            self.assertIsInstance(body["system"], list)
            self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(body["system"][0]["text"], "Stable system prompt")
            self.assertEqual(body["messages"], [{"role": "user", "content": "Turn 1 user prompt"}])
            self.assertEqual(body["max_tokens"], 4096)

    def test_transient_429_retries_before_raising_quota_error(self) -> None:
        hdrs = email.message.Message()
        hdrs["Retry-After"] = "0"
        err_429 = urllib.error.HTTPError(
            "https://api.example.com/v1/chat/completions", 429,
            "Too Many Requests", hdrs, io.BytesIO(b'{"error":"rate limit"}'),
        )
        ok_resp = mock.MagicMock()
        ok_resp.__enter__.return_value.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
        with mock.patch("ctx.models._OPENER.open", side_effect=[err_429, ok_resp]) as mock_open, \
                mock.patch("ctx.models._sleep") as mock_sleep:
            data = models._post("https://api.example.com/v1/chat/completions", {}, {}, "key", 30.0)
            self.assertEqual(data["choices"][0]["message"]["content"], "ok")
            self.assertEqual(mock_open.call_count, 2)
            mock_sleep.assert_called_once()

    def test_model_drafted_quarterly_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            models.set_model(root, provider="openai", name="gpt-4.1-mini", api_key="sk-test")
            events.record_event(
                root, "pr_merged", target="c1", repo="repo-demo",
                summary="Merged PR #1", timestamp="2026-10-15T12:00:00+00:00",
            )
            res = events.compact_quarter(
                root, "2026-Q4", dry_run=True, generate=True,
                transport=lambda _b, _s: {"choices": [{"message": {"content": "- Shipped PR #1 on repo-demo"}}]},
            )
            self.assertTrue(res["generated"])
            self.assertIn("## Executive summary", res["markdown"])
            self.assertIn("Shipped PR #1", res["markdown"])

    def test_cli_executor_records_estimated_spend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "stead"
            repo = base / "repo"
            for folder in ("repos", "contributions", "documents", "tasks", "projects", "meetings", "actors"):
                (root / "context" / folder).mkdir(parents=True)
            (root / "inbox").mkdir()
            _init_git_repo(repo, {"a.txt": "hello\n"})
            (root / "context" / "repos" / "demo.md").write_text(
                frontmatter.dumps({
                    "id": "repo-demo", "type": "repo", "title": "Demo", "kind": "own",
                    "status": "active", "reach": "observe", "trust_checks": "host",
                    "require_tests": "false", "executor": "cli",
                    "executor_command": 'python -c "open(\'a.txt\',\'w\').write(\'updated\\n\')"',
                    "code_path": repo.as_posix(),
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, ""),
                encoding="utf-8",
            )
            (root / "context" / "contributions" / "c1.md").write_text(
                frontmatter.dumps({
                    "id": "c1", "type": "contribution", "title": "Update a.txt",
                    "repo": "repo-demo", "kind": "issue", "number": 1, "state": "open",
                    "visibility": "public", "tags": ["feature-spec"],
                    "created": "2026-01-01", "updated": "2026-01-01",
                }, (
                    "Update `a.txt` to say `updated` using the pluggable CLI executor so we verify "
                    "containment, isolated branch commit tracking, and spend ledger accounting end "
                    "to end in this repository checkout.\n\n"
                    "## Acceptance criteria\n- [ ] `a.txt` contains `updated`\n\n"
                    "## Plan\n- Write `updated` to `a.txt`.\n"
                )),
                encoding="utf-8",
            )
            db.init_db(root)
            spec.approve(root, "c1")
            res = agent.build(root, "c1")
            self.assertTrue(res["ok"])
            summary = spend.summarize_spend(root)
            self.assertGreater(summary["day_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
