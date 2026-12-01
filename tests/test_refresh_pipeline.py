"""Refresh pipeline unit tests — mock all external API calls."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import artifacts, config, prompts, refresh_edits, refresh_input, structured_data, top_queries
from backend.app import create_app
from backend.pipelines import get_pipeline, resolve_pipeline_id
from backend.pipeline_steps import REFRESH_STEP_ORDER


class TopQueriesParseTests(unittest.TestCase):
    def test_messy_csv_header_any_order(self):
        raw = "Impressions,Query,Position,Clicks\n120,how to fix x,8.2,3\nbadrow\n,,,\n55,best y,4,10\n"
        rows = top_queries.parse_top_queries(raw)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].query, "how to fix x")
        self.assertEqual(rows[0].impressions, 120.0)
        self.assertEqual(rows[0].position, 8.2)
        self.assertEqual(rows[0].clicks, 3.0)

    def test_tab_separated(self):
        raw = "query\tclicks\timpressions\tposition\nalpha\t1\t100\t2.5\n"
        rows = top_queries.parse_top_queries(raw)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].query, "alpha")
        self.assertEqual(rows[0].clicks, 1.0)

    def test_empty_continues(self):
        self.assertEqual(top_queries.parse_top_queries(""), [])
        self.assertEqual(top_queries.parse_top_queries(None), [])
        self.assertEqual(top_queries.parse_top_queries("   \n  "), [])
        _rows, block = top_queries.parse_and_format("")
        self.assertEqual(block, "")


class RefreshEditApplyTests(unittest.TestCase):
    def test_found_replace(self):
        article = "# Title\n\nHello world.\n\nKeep me.\n"
        edits = [
            refresh_edits.EditSpec(
                section="intro",
                action="replace_paragraph",
                target_text="Hello world.",
                replacement="Hello refreshed world.",
                why="clarity",
            )
        ]
        result = refresh_edits.apply_edits(article, edits)
        self.assertTrue(result.changed)
        self.assertIn("Hello refreshed world.", result.article)
        self.assertIn("Keep me.", result.article)
        self.assertEqual(result.applied[0].status, "applied")
        # Unrelated bytes stay identical
        self.assertTrue(result.article.endswith("Keep me.\n"))

    def test_not_found_rejected(self):
        article = "Only this text.\n"
        edits = [
            refresh_edits.EditSpec(
                section="x",
                action="update_fact",
                target_text="missing phrase",
                replacement="new",
                why="stale",
            )
        ]
        result = refresh_edits.apply_edits(article, edits)
        self.assertFalse(result.changed)
        self.assertEqual(result.article, article)
        self.assertEqual(result.applied[0].status, "rejected")
        self.assertIn("not found", result.applied[0].detail)

    def test_ambiguous_target_rejected(self):
        article = "same same same\n"
        edits = [
            refresh_edits.EditSpec(
                section="x",
                action="replace_paragraph",
                target_text="same",
                replacement="other",
                why="test",
            )
        ]
        result = refresh_edits.apply_edits(article, edits)
        self.assertFalse(result.changed)
        self.assertEqual(result.article, article)
        self.assertEqual(result.applied[0].status, "rejected")
        self.assertIn("ambiguous", result.applied[0].detail)

    def test_no_modification_unchanged(self):
        article = "# H1\n\nBody stays.\n"
        result = refresh_edits.apply_edits(article, [], no_modification=True)
        self.assertTrue(result.no_modification)
        self.assertFalse(result.changed)
        self.assertEqual(result.article, article)
        self.assertIn("No modification", result.change_log_md)


class RefreshBriefNoRewriteTests(unittest.TestCase):
    def test_stubbed_brief_rejects_full_rewrite_heuristic(self):
        """Stubbed oversized non-JSON response must not become a rewrite."""
        from backend import refresh_steps

        article = "# Short\n\nTiny body.\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client_id = "rfx"
            run_id = "2026-03-01_10-00-00"
            config_dir = config.CLIENTS_DIR
            config.CLIENTS_DIR = root
            try:
                (root / client_id / "context").mkdir(parents=True)
                (root / client_id / "runs" / run_id).mkdir(parents=True)
                manual = {
                    "Existing Article": article,
                    "Primary Keyword": "test keyword",
                    "Intent": "informational",
                    "Topic": "Refresh: test keyword",
                }
                artifacts.save_run_manifest(
                    client_id,
                    run_id,
                    "Refresh: test keyword",
                    {n: "pending" for n in REFRESH_STEP_ORDER},
                    pipeline_id="refresh",
                    manual_inputs=manual,
                )
                artifacts.save_artifact(client_id, run_id, "research_delta", "delta")

                huge = "# Completely new article\n\n" + ("rewrite paragraph. " * 800)
                with patch.object(refresh_steps, "_chat", return_value=huge):
                    out = refresh_steps.run_refresh_brief(client_id, run_id, "")
                self.assertIn("No modification", out)
                data = json.loads(
                    (artifacts.get_run_dir(client_id, run_id) / "refresh_edits.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertTrue(data.get("no_modification"))
                self.assertEqual(data.get("edits"), [])
            finally:
                config.CLIENTS_DIR = config_dir


class RefreshUnchangedDateTests(unittest.TestCase):
    def test_unchanged_article_no_date_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client_id = "rfx2"
            run_id = "2026-03-01_11-00-00"
            prev = config.CLIENTS_DIR
            config.CLIENTS_DIR = root
            try:
                (root / client_id / "runs" / run_id).mkdir(parents=True)
                article = "# Title\n\nStable content here.\n"
                digest = structured_data.content_hash(article)
                structured_data.save_trust_meta(
                    client_id,
                    run_id,
                    {
                        "content_hash": digest,
                        "date_published": "2025-01-01T00:00:00+00:00",
                        "date_modified": "2025-01-01T00:00:00+00:00",
                        "updated_at": "2025-01-01T00:00:00+00:00",
                    },
                )
                meta = structured_data.resolve_dates(
                    client_id,
                    run_id,
                    article,
                    now="2026-03-01T12:00:00+00:00",
                )
                self.assertEqual(meta["date_modified"], "2025-01-01T00:00:00+00:00")
                self.assertEqual(meta["content_hash"], digest)
            finally:
                config.CLIENTS_DIR = prev


class RefreshChangeLogTests(unittest.TestCase):
    def test_change_log_written_on_apply(self):
        from backend import refresh_steps

        article = "# Title\n\nOld fact 2020.\n\n## Keep\nStay.\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client_id = "rfx3"
            run_id = "2026-03-01_12-00-00"
            prev = config.CLIENTS_DIR
            config.CLIENTS_DIR = root
            try:
                (root / client_id / "runs" / run_id).mkdir(parents=True)
                manual = {
                    "Existing Article": article,
                    "Primary Keyword": "kw",
                    "Intent": "informational",
                }
                artifacts.save_run_manifest(
                    client_id,
                    run_id,
                    "Refresh: kw",
                    {n: "pending" for n in REFRESH_STEP_ORDER},
                    pipeline_id="refresh",
                    manual_inputs=manual,
                )
                artifacts._write_json_atomic(
                    artifacts.get_run_dir(client_id, run_id) / "refresh_edits.json",
                    {
                        "no_modification": False,
                        "edits": [
                            {
                                "section": "intro",
                                "action": "update_fact",
                                "target_text": "Old fact 2020.",
                                "replacement": "Updated fact 2026.",
                                "why": "outdated year",
                            }
                        ],
                    },
                )
                out = refresh_steps.run_refresh_apply(client_id, run_id, "")
                self.assertIn("Updated fact 2026.", out)
                run_dir = artifacts.get_run_dir(client_id, run_id)
                self.assertTrue((run_dir / "refresh_change_log.md").is_file())
                log = (run_dir / "refresh_change_log.md").read_text(encoding="utf-8")
                self.assertIn("outdated year", log)
                self.assertTrue((run_dir / "refresh_diff.patch").is_file())
                diff = (run_dir / "refresh_diff.patch").read_text(encoding="utf-8")
                self.assertIn("Updated fact 2026.", diff)
                # Unrelated section stays in the clean article artifact
                clean = artifacts.load_artifact(client_id, run_id, "refresh_article")
                self.assertIn("## Keep\nStay.", clean)
                self.assertIn("Updated fact 2026.", clean)
            finally:
                config.CLIENTS_DIR = prev


class RefreshPipelineRegistryTests(unittest.TestCase):
    def test_refresh_step_order_and_resolve(self):
        pipe = get_pipeline("refresh")
        self.assertEqual(pipe.pipeline_id, "refresh")
        self.assertEqual(pipe.step_order, REFRESH_STEP_ORDER)
        self.assertIn("layout_research", pipe.step_runners)
        self.assertIn("refresh_apply", pipe.step_runners)
        self.assertEqual(resolve_pipeline_id({"pipeline_id": "refresh"}), "refresh")
        self.assertEqual(resolve_pipeline_id({}), "article")

    def test_french_prompt_variants_exist(self):
        fr_dir = Path(prompts.__file__).resolve().parent / "fr"
        self.assertTrue((fr_dir / "research_delta.md").is_file())
        self.assertTrue((fr_dir / "refresh_brief.md").is_file())
        self.assertTrue(prompts.RESEARCH_DELTA_PROMPT.strip())
        self.assertTrue(prompts.REFRESH_BRIEF_PROMPT.strip())
        # french_template maps EN file content → FR
        fr = prompts.french_template(prompts.RESEARCH_DELTA_PROMPT)
        self.assertIsNotNone(fr)
        self.assertIn("delta de refresh", fr.lower())


class RefreshApiCreateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.original_dir = config.CLIENTS_DIR
        self.original_mongo_uri = config.MONGODB_URI
        config.MONGODB_URI = None
        config.CLIENTS_DIR = Path(self.temp.name) / "clients"
        config.CLIENTS_DIR.mkdir(parents=True, exist_ok=True)
        from backend import auth_store

        auth_store.reset_memory_store_for_tests()
        with patch("backend.mongo_storage.initialize_runtime_cache", return_value=0):
            self.app = create_app()
        login = self.app.test_client().post(
            "/auth/login",
            json={"username": "admin", "password": "admin123"},
        )
        self.token = login.get_json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.client_id = "acme"
        (config.CLIENTS_DIR / self.client_id / "context").mkdir(parents=True)
        (config.CLIENTS_DIR / self.client_id / "runs").mkdir(parents=True)

    def tearDown(self):
        from backend import auth_store

        config.CLIENTS_DIR = self.original_dir
        config.MONGODB_URI = self.original_mongo_uri
        auth_store.reset_memory_store_for_tests()
        self.temp.cleanup()

    def test_create_refresh_run_requires_article(self):
        res = self.app.test_client().post(
            f"/clients/{self.client_id}/runs",
            headers=self.headers,
            json={
                "pipeline_id": "refresh",
                "manual_inputs": {"primary_keyword": "x", "intent": "informational"},
            },
        )
        self.assertEqual(res.status_code, 400)

    def test_create_refresh_run_ok_without_queries(self):
        res = self.app.test_client().post(
            f"/clients/{self.client_id}/runs",
            headers=self.headers,
            json={
                "pipeline_id": "refresh",
                "manual_inputs": {
                    "existing_article": "# Hello\n\nBody.\n",
                    "primary_keyword": "hello world",
                    "intent": "commercial",
                },
            },
        )
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        data = res.get_json()
        self.assertEqual(data["pipeline_id"], "refresh")
        run_id = data["run_id"]
        manifest = artifacts.read_run_manifest(self.client_id, run_id)
        self.assertEqual(manifest.get("pipeline_id"), "refresh")
        self.assertIn("layout_research", manifest.get("statuses") or {})
        tc = artifacts.load_artifact(self.client_id, run_id, "topic_card")
        self.assertIn("hello world", tc)
        meta = structured_data.load_trust_meta(self.client_id, run_id)
        self.assertTrue(meta.get("content_hash"))

    def test_pipeline_steps_endpoint_refresh(self):
        res = self.app.test_client().get(
            "/pipeline/steps?pipeline_id=refresh",
            headers=self.headers,
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["pipeline_id"], "refresh")
        keys = [s["key"] for s in data["steps"]]
        self.assertEqual(keys, REFRESH_STEP_ORDER)


class RefreshInputValidationTests(unittest.TestCase):
    def test_validate_and_merge(self):
        err = refresh_input.validate_refresh_manual(None)
        self.assertIsNotNone(err)
        raw = {
            "existing_article": "# A\n",
            "primary_keyword": "kw",
            "intent": "informational",
            "top_queries": "query,clicks\nfoo,1\n",
        }
        self.assertIsNone(refresh_input.validate_refresh_manual(raw))
        merged = refresh_input.merge_refresh_into_manual(raw)
        self.assertIn("Existing Article", merged)
        self.assertIn("Primary Keyword", merged)
        self.assertTrue(refresh_input.build_seed_topic_card(merged))


class LayoutResearchSafetyTests(unittest.TestCase):
    def test_blocks_private_and_localhost(self):
        from backend import layout_research

        ok, _ = layout_research.is_safe_public_url("http://127.0.0.1/")
        self.assertFalse(ok)
        ok, _ = layout_research.is_safe_public_url("http://localhost/x")
        self.assertFalse(ok)
        ok, _ = layout_research.is_safe_public_url("ftp://example.com/")
        self.assertFalse(ok)
        ok, _ = layout_research.is_safe_public_url("http://169.254.169.254/latest")
        self.assertFalse(ok)
        report = layout_research.run_layout_research_for_url("")
        self.assertIn("No reference URL", report)
        report = layout_research.run_layout_research_for_url("http://127.0.0.1/secret")
        self.assertIn("non-fatal", report.lower())

    def test_redirect_handler_blocks_private_hop(self):
        from urllib.error import URLError
        from urllib.request import Request

        from backend import layout_research

        handler = layout_research._SafeRedirectHandler()
        req = Request("https://example.com/start")
        with self.assertRaises(URLError) as ctx:
            handler.redirect_request(
                req,
                fp=None,
                code=302,
                msg="Found",
                headers={},
                newurl="http://127.0.0.1/admin",
            )
        self.assertIn("redirect blocked", str(ctx.exception).lower())


class RefreshTrustSeedTests(unittest.TestCase):
    def test_seed_does_not_invent_publish_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prev = config.CLIENTS_DIR
            config.CLIENTS_DIR = root
            try:
                client_id = "trust"
                run_id = "2026-03-01_13-00-00"
                (root / client_id / "runs" / run_id).mkdir(parents=True)
                article = (
                    "# Title\n\n"
                    "<!-- TRUST BYLINES -->\n\n"
                    "**Published:** 2024-06-01\n"
                    "**Last updated:** 2025-01-15\n\n"
                    "<!-- /TRUST BYLINES -->\n\n"
                    "Body.\n"
                )
                meta = structured_data.seed_refresh_trust_meta(client_id, run_id, article)
                self.assertTrue(meta["content_hash"])
                self.assertEqual(meta["date_published"], "2024-06-01")
                self.assertEqual(meta["date_modified"], "2025-01-15")

                bare = "# Title\n\nNo dates.\n"
                run_id2 = "2026-03-01_13-01-00"
                (root / client_id / "runs" / run_id2).mkdir(parents=True)
                meta2 = structured_data.seed_refresh_trust_meta(client_id, run_id2, bare)
                self.assertTrue(meta2["content_hash"])
                self.assertEqual(meta2["date_published"], "")
                self.assertEqual(meta2["date_modified"], "")
            finally:
                config.CLIENTS_DIR = prev


if __name__ == "__main__":
    unittest.main()
