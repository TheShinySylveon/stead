"""Phase 28C tests: section-chunked float32 Hybrid GraphRAG, 1-hop bundle boosting, and optional extras."""

from __future__ import annotations

import json
import math
import sys
import tempfile
import tomllib
import types
import unittest
import unittest.mock
from pathlib import Path

from ctx import (
    agent_tools,
    bundle,
    commands,
    db,
    doctor,
    graph,
    mcp_server,
    objects,
    semantic,
)


def _setup_workspace(root: Path) -> None:
    for folder in ("projects", "tasks", "documents", "meetings", "repos", "contributions", "actors"):
        (root / "context" / folder).mkdir(parents=True, exist_ok=True)
    db.init_db(root)


class PackagingAndDoctorCapabilitiesTests(unittest.TestCase):
    def test_pyproject_keeps_zero_base_dependencies_and_declares_optional_extras(self) -> None:
        pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["dependencies"], [])
        extras = data["project"]["optional-dependencies"]
        self.assertEqual(extras["rag"], ["sqlite-vec>=0.1.6", "fastembed>=0.5"])
        self.assertEqual(extras["code"], ["tree-sitter>=0.23", "tree-sitter-language-pack>=0.6"])
        self.assertEqual(extras["security"], ["cryptography>=44"])
        self.assertEqual(extras["live"], ["websockets>=14", "watchfiles>=1.0"])
        self.assertEqual(extras["all"], ["stead[rag,code,security,live]"])

    def test_doctor_reports_optional_capabilities_without_adding_warnings_or_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _setup_workspace(root)
            objects.write_object(
                root,
                "project",
                root / "context/projects/demo.md",
                {
                    "id": "project-demo",
                    "type": "project",
                    "title": "Demo",
                    "status": "active",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "# Demo\n\nClean project.\n",
            )
            with unittest.mock.patch("ctx.doctor.importlib.util.find_spec", return_value=None):
                caps = doctor.optional_capabilities()
                self.assertEqual(set(caps.keys()), {"rag", "code", "security", "live"})
                self.assertFalse(caps["rag"]["available"])
                self.assertEqual(caps["rag"]["packages"], {"sqlite_vec": False, "fastembed": False})
                self.assertEqual(caps["code"]["packages"], {"tree_sitter": False, "tree_sitter_language_pack": False})
                self.assertEqual(caps["security"]["packages"], {"cryptography": False})
                self.assertEqual(caps["live"]["packages"], {"websockets": False, "watchfiles": False})

                report = doctor.run(root)
                self.assertEqual(report["errors"], [])
                self.assertEqual(report["warnings"], [])
                self.assertIn("optional_capabilities", report)
                self.assertFalse(report["optional_capabilities"]["rag"]["available"])
                self.assertIn("no problems found", doctor.render(report))

            def _fake_spec(name: str) -> object | None:
                return object() if name in ("sqlite_vec", "fastembed") else None

            with unittest.mock.patch("ctx.doctor.importlib.util.find_spec", side_effect=_fake_spec):
                caps_rag = doctor.optional_capabilities()
                self.assertTrue(caps_rag["rag"]["available"])
                self.assertFalse(caps_rag["code"]["available"])


class VectorPackingAndChunkingTests(unittest.TestCase):
    def test_pack_and_unpack_float32_and_legacy_json_compat(self) -> None:
        vec = [0.25, -1.5, 3.125, 0.0, 0.75]
        packed = semantic.pack_vector(vec)
        self.assertIsInstance(packed, bytes)
        self.assertEqual(len(packed), len(vec) * 4)
        unpacked = semantic.unpack_vector(packed)
        self.assertEqual(len(unpacked), len(vec))
        for got, exp in zip(unpacked, vec, strict=True):
            self.assertTrue(math.isclose(got, exp, rel_tol=1e-6, abs_tol=1e-6))

        # Legacy JSON string and bytes payloads unpack transparently
        legacy_str = json.dumps(vec)
        self.assertEqual(semantic.unpack_vector(legacy_str), vec)
        self.assertEqual(semantic.unpack_vector(legacy_str.encode("utf-8")), vec)
        self.assertEqual(semantic.unpack_vector(memoryview(packed)), unpacked)
        self.assertEqual(semantic.pack_vector([]), b"")
        self.assertEqual(semantic.unpack_vector(b""), [])

    def test_chunk_markdown_splits_large_doc_and_retrieves_content_past_10k_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _setup_workspace(root)
            filler_a = ("Alpha deployment boilerplate paragraph with standard metrics.\n\n" * 70)
            filler_b = ("Beta observability narrative covering dashboards and logs.\n\n" * 70)
            filler_c = ("Gamma storage notes describing retention and snapshots.\n\n" * 70)
            deep_section = (
                "## Circuit Breaker Half-Open Probes\n\n"
                "Use deterministic quorum-jittered exponential backoff when transitioning "
                "from open to half-open circuit breaker state.\n"
            )
            body = (
                "Introductory architecture guide.\n\n"
                "## Section Alpha\n\n" + filler_a +
                "## Section Beta\n\n" + filler_b +
                "## Section Gamma\n\n" + filler_c +
                deep_section
            )
            self.assertGreater(len(body), 12000)
            deep_offset = body.index("quorum-jittered")
            self.assertGreater(deep_offset, 10000)

            chunks = semantic.chunk_markdown("Deep Architecture Manual", body, max_chars=2400)
            self.assertGreaterEqual(len(chunks), 6)
            for idx, ch in enumerate(chunks):
                self.assertEqual(ch["chunk_index"], idx)
                self.assertGreaterEqual(ch["start_line"], 1)
                self.assertGreaterEqual(ch["end_line"], ch["start_line"])
                self.assertLessEqual(len(ch["text"]), 2400)
            deep_chunks = [c for c in chunks if "quorum-jittered" in c["text"]]
            self.assertEqual(len(deep_chunks), 1)
            self.assertEqual(deep_chunks[0]["section"], "Circuit Breaker Half-Open Probes")

            doc_path = root / "context/documents/deep-manual.md"
            objects.write_object(
                root,
                "document",
                doc_path,
                {
                    "id": "document-deep-manual",
                    "type": "document",
                    "title": "Deep Architecture Manual",
                    "visibility": "public",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                body,
            )
            objects.write_object(
                root,
                "document",
                root / "context/documents/other-doc.md",
                {
                    "id": "document-other",
                    "type": "document",
                    "title": "Unrelated Notes",
                    "visibility": "public",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "General meeting notes about quarterly hiring.\n",
            )

            def fake_embed(text: str) -> list[float]:
                t = text.lower()
                return [
                    1.0 if ("quorum-jittered" in t or "resilience" in t) else 0.0,
                    1.0 if ("hiring" in t) else 0.0,
                    0.05,
                ]

            semantic.save_embeddings_config(root, enabled=True, provider="ollama", model="chunk-test")
            res = semantic.index_embeddings(root, embed_fn=fake_embed)
            self.assertTrue(res["ok"])
            self.assertEqual(res["indexed"], 2)
            self.assertGreaterEqual(res["chunks"], 7)
            self.assertEqual(semantic.public_embeddings_config(root)["indexed_count"], 2)

            # Verify stored vectors are float32 BLOBs
            conn = db.connect(root)
            try:
                rows = conn.execute(
                    "SELECT typeof(vector), length(vector) FROM object_embedding_chunks WHERE rel_path = ?",
                    ("context/documents/deep-manual.md",),
                ).fetchall()
                self.assertGreaterEqual(len(rows), 6)
                for r in rows:
                    self.assertEqual(r[0], "blob")
                    self.assertEqual(r[1], 12)  # 3 floats * 4 bytes
            finally:
                conn.close()

            # Query "resilience" has zero lexical overlap, matches ONLY the chunk past char 10,000!
            hits = semantic.hybrid_search(root, "resilience", embed_fn=fake_embed)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["id"], "document-deep-manual")
            self.assertEqual(hits[0]["matched_section"], "Circuit Breaker Half-Open Probes")
            self.assertGreater(hits[0]["semantic_score"], 0.9)

    def test_legacy_json_object_embeddings_still_searchable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _setup_workspace(root)
            doc_path = root / "context/documents/legacy.md"
            objects.write_object(
                root,
                "document",
                doc_path,
                {
                    "id": "document-legacy",
                    "type": "document",
                    "title": "Legacy Vector Doc",
                    "visibility": "public",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "Old style storage description.\n",
            )
            semantic.save_embeddings_config(root, enabled=True, provider="ollama", model="legacy-m")
            conn = db.connect(root)
            try:
                semantic._ensure_table(conn)
                conn.execute(
                    "INSERT INTO object_embeddings (rel_path, model, updated, vector) VALUES (?, ?, ?, ?)",
                    ("context/documents/legacy.md", "legacy-m", "2026-12-01", json.dumps([1.0, 0.0])),
                )
                conn.commit()
            finally:
                conn.close()

            self.assertEqual(semantic._indexed_count(root, "legacy-m"), 1)
            hits = semantic.hybrid_search(root, "phantom-query", embed_fn=lambda _t: [1.0, 0.0])
            self.assertTrue(hits)
            self.assertEqual(hits[0]["id"], "document-legacy")
            self.assertGreater(hits[0]["semantic_score"], 0.99)


class FastEmbedAndCleanupTests(unittest.TestCase):
    def test_fastembed_missing_dep_error_and_mock_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _setup_workspace(root)
            cfg = semantic.save_embeddings_config(root, enabled=True, provider="fastembed")
            self.assertEqual(cfg["provider"], "fastembed")
            self.assertEqual(cfg["model"], "BAAI/bge-small-en-v1.5")
            self.assertTrue(cfg["key_set"])
            self.assertIn("fastembed", cfg["providers"])

            with unittest.mock.patch.dict(sys.modules, {"fastembed": None}):
                with self.assertRaises(semantic.SemanticError) as ctx_err:
                    semantic.embed_text(root, "hello world")
                self.assertIn("stead[rag]", str(ctx_err.exception))

            created_models: list[str] = []

            class _FakeTextEmbedding:
                def __init__(self, model_name: str) -> None:
                    created_models.append(model_name)

                def embed(self, texts: list[str]):
                    for t in texts:
                        yield [float(len(t)), 1.0, 0.5]

            fake_mod = types.SimpleNamespace(TextEmbedding=_FakeTextEmbedding)
            semantic._FASTEMBED_CACHE.clear()
            try:
                with unittest.mock.patch.dict(sys.modules, {"fastembed": fake_mod}):
                    v1 = semantic.embed_text(root, "abc")
                    v2 = semantic.embed_text(root, "abcdef")
                self.assertEqual(v1, [3.0, 1.0, 0.5])
                self.assertEqual(v2, [6.0, 1.0, 0.5])
                # Cached per model name (only constructed once)
                self.assertEqual(created_models, ["BAAI/bge-small-en-v1.5"])
            finally:
                semantic._FASTEMBED_CACHE.clear()

    def test_remove_object_cleans_up_embedding_chunks_and_legacy_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _setup_workspace(root)
            doc_path = root / "context/documents/ephemeral.md"
            objects.write_object(
                root,
                "document",
                doc_path,
                {
                    "id": "document-ephemeral",
                    "type": "document",
                    "title": "Ephemeral Doc",
                    "visibility": "public",
                    "created": "2026-12-01",
                    "updated": "2026-12-01",
                },
                "## Part 1\nBody one.\n\n## Part 2\nBody two.\n",
            )
            semantic.save_embeddings_config(root, enabled=True, provider="ollama", model="m1")
            semantic.index_embeddings(root, embed_fn=lambda _t: [0.5, 0.5])
            self.assertEqual(semantic._indexed_count(root, "m1"), 1)

            objects.remove_object(root, doc_path)
            self.assertEqual(semantic._indexed_count(root, "m1"), 0)

            conn = db.connect(root)
            try:
                c1 = conn.execute(
                    "SELECT COUNT(*) FROM object_embedding_chunks WHERE rel_path = ?",
                    ("context/documents/ephemeral.md",),
                ).fetchone()[0]
                c2 = conn.execute(
                    "SELECT COUNT(*) FROM object_embeddings WHERE rel_path = ?",
                    ("context/documents/ephemeral.md",),
                ).fetchone()[0]
                self.assertEqual(c1, 0)
                self.assertEqual(c2, 0)
            finally:
                conn.close()


class GraphRagBundleAndWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        _setup_workspace(self.root)
        commands.cmd_repo_add(
            self.root, "core", kind="oss", url="https://github.com/acme/core", notes="Keep stdlib.",
        )
        commands.cmd_contribution_add(
            self.root,
            "Implement connection pool",
            "repo-acme-core",
            kind="issue",
            number=19,
            role="author",
            state="open",
        )
        self.cid = "contribution-acme-core-issue-19"

        # Public ADR linked via frontmatter `related:` (zero lexical overlap with "connection pool")
        objects.write_object(
            self.root,
            "document",
            self.root / "context/documents/adr-010-sockets.md",
            {
                "id": "document-adr-010-sockets",
                "type": "document",
                "title": "ADR-010 Keepalive Policy",
                "repo": "repo-acme-core",
                "visibility": "public",
                "created": "2026-12-01",
                "updated": "2026-12-01",
            },
            "Always set TCP_NODELAY and 30s idle timeouts.\n",
        )
        # Public ADR linked ONLY via [[wikilink]] in the contribution body (zero lexical overlap)
        objects.write_object(
            self.root,
            "document",
            self.root / "context/documents/adr-011-tls.md",
            {
                "id": "document-adr-011-tls",
                "type": "document",
                "title": "ADR-011 Mutual TLS Handshake",
                "repo": "repo-acme-core",
                "visibility": "public",
                "created": "2026-12-01",
                "updated": "2026-12-01",
            },
            "Enforce TLS 1.3 cipher suites with pinned root CA.\n",
        )
        # Private ADR linked via `related:` must NEVER leak into OSS bundle unless include_private=True
        objects.write_object(
            self.root,
            "document",
            self.root / "context/documents/private-vendor-adr.md",
            {
                "id": "document-private-vendor-adr",
                "type": "document",
                "title": "Confidential Vendor Pricing",
                "repo": "repo-acme-core",
                "visibility": "private",
                "created": "2026-12-01",
                "updated": "2026-12-01",
            },
            "SECRET_INTERNAL_PRICING_TIER.\n",
        )

        # Update the contribution with `related:` + `[[wikilink]]`
        found = objects.find(self.root, "contribution", self.cid)
        assert found is not None
        cpath, cmeta, _cbody = found
        cmeta["related"] = ["document-adr-010-sockets", "document-private-vendor-adr"]
        objects.write_object(
            self.root,
            "contribution",
            cpath,
            cmeta,
            "Build a bounded connection pool.\n\nMust obey [[ADR-011 Mutual TLS Handshake]].\n",
        )

    def test_bundle_boosts_one_hop_related_and_wikilink_adrs_and_enforces_visibility(self) -> None:
        # Even with embeddings disabled, both visible 1-hop ADRs are surfaced as high-priority Tier 2!
        bun = bundle.assemble_bundle(self.root, self.cid, budget=12000, include_private=False)
        by_id = {item["id"]: item for item in bun["items"]}
        self.assertIn("document-adr-010-sockets", by_id)
        self.assertIn("document-adr-011-tls", by_id)
        self.assertEqual(by_id["document-adr-010-sockets"]["why"], "1-hop relation graph link")
        self.assertEqual(by_id["document-adr-011-tls"]["why"], "1-hop relation graph link")
        self.assertNotIn("document-private-vendor-adr", by_id)
        self.assertNotIn("SECRET_INTERNAL_PRICING_TIER", bun["markdown"])

        # With include_private=True, the private 1-hop doc IS included
        bun_priv = bundle.assemble_bundle(self.root, self.cid, budget=12000, include_private=True)
        self.assertIn("document-private-vendor-adr", {item["id"] for item in bun_priv["items"]})

        # hybrid_search directly boosts visible boost_ids even when embeddings are disabled
        boosted = semantic.hybrid_search(
            self.root,
            "connection pool",
            repo="repo-acme-core",
            include_private=False,
            boost_ids={"document-adr-010-sockets", "document-private-vendor-adr"},
        )
        boosted_ids = [h["id"] for h in boosted]
        self.assertIn("document-adr-010-sockets", boosted_ids)
        self.assertNotIn("document-private-vendor-adr", boosted_ids)
        self.assertEqual(boosted[0]["id"], "document-adr-010-sockets")

    def test_federated_mcp_and_agent_tools_use_hybrid_search_and_enforce_public_only(self) -> None:
        def fake_embed(text: str) -> list[float]:
            t = text.lower()
            return [
                1.0 if ("cipher" in t or "tls" in t or "zero-trust" in t) else 0.0,
                1.0 if ("pricing" in t or "zero-trust" in t) else 0.0,
                0.05,
            ]

        semantic.save_embeddings_config(self.root, enabled=True, provider="ollama", model="wire-test")
        semantic.index_embeddings(self.root, embed_fn=fake_embed)

        with unittest.mock.patch("ctx.semantic.embed_text", side_effect=lambda _r, txt, **_kw: fake_embed(txt)):
            # 1. federated_search / MCP context_search with public_only=True
            pub_hits = graph.federated_search(self.root, "zero-trust", public_only=True)
            pub_ids = [h["id"] for h in pub_hits]
            self.assertIn("document-adr-011-tls", pub_ids)
            self.assertNotIn("document-private-vendor-adr", pub_ids)

            # 2. MCP context_search tool call respects public_only=True and returns semantic hit
            mcp_pub = mcp_server.call_tool(
                self.root,
                "context_search",
                {"query": "zero-trust", "repo": "repo-acme-core"},
                public_only=True,
            )
            mcp_pub_ids = [h["id"] for h in mcp_pub["results"]]
            self.assertIn("document-adr-011-tls", mcp_pub_ids)
            self.assertNotIn("document-private-vendor-adr", mcp_pub_ids)

            # 3. MCP context_search without public_only includes private semantic hit
            mcp_all = mcp_server.call_tool(
                self.root,
                "context_search",
                {"query": "zero-trust", "repo": "repo-acme-core"},
                public_only=False,
            )
            self.assertIn("document-private-vendor-adr", [h["id"] for h in mcp_all["results"]])

            # 4. agent_tools.tool_context_search uses hybrid_search when embeddings enabled
            out_oss, rec_oss = agent_tools.tool_context_search(
                self.root,
                {"query": "zero-trust"},
                {"id": "repo-acme-core", "kind": "oss"},
                {"repo": "repo-acme-core"},
            )
            assert rec_oss is not None
            self.assertIn("document-adr-011-tls", rec_oss["ids"])
            self.assertNotIn("document-private-vendor-adr", rec_oss["ids"])
            self.assertIn("ADR-011 Mutual TLS Handshake", out_oss)

            _out_own, rec_own = agent_tools.tool_context_search(
                self.root,
                {"query": "zero-trust"},
                {"id": "repo-acme-core", "kind": "own"},
                {"repo": "repo-acme-core"},
            )
            assert rec_own is not None
            self.assertIn("document-private-vendor-adr", rec_own["ids"])

            # 5. bundle.assemble_bundle with embeddings enabled uses hybrid_search
            bun_hybrid = bundle.assemble_bundle(self.root, self.cid, budget=12000, include_private=False)
            self.assertIn("document-adr-010-sockets", {i["id"] for i in bun_hybrid["items"]})
            self.assertIn("document-adr-011-tls", {i["id"] for i in bun_hybrid["items"]})
            self.assertNotIn("document-private-vendor-adr", {i["id"] for i in bun_hybrid["items"]})


if __name__ == "__main__":
    unittest.main()
