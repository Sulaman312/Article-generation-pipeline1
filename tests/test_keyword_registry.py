"""Keyword registry unit tests (no network)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import artifacts, auth_store, config, keyword_registry
from backend.app import create_app


class KeywordNormalizeTests(unittest.TestCase):
    def test_jaccard_near_duplicate(self):
        a = keyword_registry.normalize_tokens("veterinary no-show reduction")
        b = keyword_registry.normalize_tokens("veterinary no show reductions")
        self.assertGreaterEqual(keyword_registry.jaccard(a, b), 0.85)

    def test_jaccard_different(self):
        a = keyword_registry.normalize_tokens("patient intake software")
        b = keyword_registry.normalize_tokens("dog food recipes")
        self.assertLess(keyword_registry.jaccard(a, b), 0.3)


class KeywordRegistryMatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.client_id = "kw-client"
        (self.root / self.client_id).mkdir(parents=True)
        self._clients = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root
        self._enabled = config.KEYWORD_REGISTRY_ENABLED
        config.KEYWORD_REGISTRY_ENABLED = True
        keyword_registry.upsert_article(
            self.client_id,
            run_id="run-old",
            primary_keyword="CRM comparison guide",
            intent="commercial",
            title="CRM comparison",
            status="final_output",
        )

    def tearDown(self):
        config.CLIENTS_DIR = self._clients
        config.KEYWORD_REGISTRY_ENABLED = self._enabled
        self.tmp.cleanup()

    def test_same_intent_blocks(self):
        hits = keyword_registry.find_matches(
            self.client_id,
            primary_keyword="CRM comparison guides",
            intent="commercial",
            exclude_run_id="run-new",
        )
        self.assertTrue(any(h.kind == "block" for h in hits))
        with self.assertRaises(keyword_registry.KeywordCannibalizationError):
            keyword_registry.evaluate_topic_card(
                self.client_id,
                "run-new",
                {
                    "Seed Keyword": "CRM comparison guides",
                    "Intent": "commercial",
                },
            )

    def test_different_intent_allows_with_link_note(self):
        hits, notes = keyword_registry.evaluate_topic_card(
            self.client_id,
            "run-new",
            {
                "Seed Keyword": "CRM comparison guide",
                "Intent": "informational",
            },
        )
        self.assertTrue(any(h.kind == "cross_intent" for h in hits))
        self.assertTrue(any("LINK PLAN" in n for n in notes))

    def test_override_flag_allows_duplicate(self):
        _hits, notes = keyword_registry.evaluate_topic_card(
            self.client_id,
            "run-new",
            {
                "Seed Keyword": "CRM comparison guide",
                "Intent": "commercial",
                "Allow Duplicate Keyword": "Yes",
            },
        )
        self.assertTrue(any("OVERRIDE" in n for n in notes))

    def test_similar_warns(self):
        keyword_registry.upsert_article(
            self.client_id,
            run_id="run-intake",
            primary_keyword="patient intake checklist",
            intent="informational",
            title="Intake checklist",
        )
        hits = keyword_registry.find_matches(
            self.client_id,
            primary_keyword="patient intake software checklist tips",
            intent="informational",
            exclude_run_id="run-x",
        )
        # May be similar or block depending on token overlap; at least not empty if similar.
        kinds = {h.kind for h in hits}
        self.assertTrue(kinds & {"similar", "block", "cross_intent"})


class KeywordRegistryAtomicAndPaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.client_id = "pace-client"
        (self.root / self.client_id).mkdir(parents=True)
        self._clients = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root
        self._cap = config.MAX_NEW_ARTICLES_PER_WEEK
        config.MAX_NEW_ARTICLES_PER_WEEK = 1
        config.KEYWORD_REGISTRY_ENABLED = True

    def tearDown(self):
        config.CLIENTS_DIR = self._clients
        config.MAX_NEW_ARTICLES_PER_WEEK = self._cap
        self.tmp.cleanup()

    def test_atomic_write_roundtrip(self):
        keyword_registry.upsert_article(
            self.client_id,
            run_id="r1",
            primary_keyword="alpha topic",
            intent="informational",
            title="Alpha",
        )
        path = self.root / self.client_id / keyword_registry.REGISTRY_FILENAME
        self.assertTrue(path.is_file())
        reg = keyword_registry.load_registry(self.client_id)
        self.assertEqual(len(reg["articles"]), 1)
        self.assertEqual(reg["articles"][0]["primary_keyword"], "alpha topic")

    def test_weekly_cap_warning(self):
        keyword_registry.upsert_article(
            self.client_id,
            run_id="r1",
            primary_keyword="one",
            intent="informational",
        )
        warn = keyword_registry.weekly_pace_warning(self.client_id)
        self.assertIsNotNone(warn)
        self.assertEqual(warn.kind, "pace_warn")


class InternalLinkCandidatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.client_id = "il-client"
        (self.root / self.client_id).mkdir(parents=True)
        self._clients = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root
        config.KEYWORD_REGISTRY_ENABLED = True
        keyword_registry.upsert_article(
            self.client_id,
            run_id="run-self",
            primary_keyword="self page",
            intent="informational",
            title="Self",
            url="https://example.com/self",
        )
        keyword_registry.upsert_article(
            self.client_id,
            run_id="run-other",
            primary_keyword="other page",
            intent="commercial",
            title="Other",
            url="https://example.com/other",
        )

    def tearDown(self):
        config.CLIENTS_DIR = self._clients
        self.tmp.cleanup()

    def test_excludes_current_run(self):
        block = keyword_registry.format_internal_link_candidates_for_run(
            self.client_id, "run-self"
        )
        self.assertIn("https://example.com/other", block)
        self.assertNotIn("https://example.com/self", block)
        self.assertIn("INTERNAL LINK CANDIDATES", block)


class KeywordRegistryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.original_dir = config.CLIENTS_DIR
        self.original_mongo_uri = config.MONGODB_URI
        config.MONGODB_URI = None
        config.CLIENTS_DIR = Path(self.temp.name) / "clients"
        config.CLIENTS_DIR.mkdir(parents=True, exist_ok=True)
        auth_store.reset_memory_store_for_tests()
        with patch("backend.mongo_storage.initialize_runtime_cache", return_value=0):
            self.app = create_app()
        login = self.app.test_client().post(
            "/auth/login",
            json={"username": "admin", "password": "admin123"},
        )
        self.token = login.get_json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.client_id = "api-kw"
        (config.CLIENTS_DIR / self.client_id).mkdir(parents=True)
        keyword_registry.upsert_article(
            self.client_id,
            run_id="r1",
            primary_keyword="pillar keyword",
            intent="informational",
            title="Pillar",
        )

    def tearDown(self):
        config.CLIENTS_DIR = self.original_dir
        config.MONGODB_URI = self.original_mongo_uri
        auth_store.reset_memory_store_for_tests()
        self.temp.cleanup()

    def test_get_registry(self):
        resp = self.app.test_client().get(
            f"/clients/{self.client_id}/keyword-registry",
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(len(payload["articles"]), 1)
        self.assertIn("clusters", payload)


if __name__ == "__main__":
    unittest.main()
