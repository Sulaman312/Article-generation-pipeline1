"""Playbook / search-intent unit tests (no network)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import artifacts, auth_store, config, editorial_input, lead_gen_check, playbooks, prompt_cache
from backend.app import create_app


class PlaybookLoadingTests(unittest.TestCase):
    def test_all_intents_have_section_cta_and_checks(self):
        for intent in playbooks.VALID_INTENTS:
            pb = playbooks.get_playbook(intent)
            self.assertEqual(pb.intent, intent)
            self.assertGreaterEqual(len(pb.section_plan), 3)
            self.assertTrue(pb.cta_plan.soft_offer)
            self.assertTrue(pb.cta_plan.direct_offer)
            self.assertTrue(pb.tone)
            self.assertTrue(pb.checks.rules)

    def test_commercial_includes_comparison_and_criteria(self):
        pb = playbooks.get_playbook("commercial")
        names = [s.name.lower() for s in pb.section_plan]
        self.assertTrue(any("comparison" in n for n in names))
        self.assertTrue(any("selection" in n for n in names))
        self.assertIn("comparison", pb.cta_plan.soft_offer.lower())
        self.assertIn("demo", pb.cta_plan.direct_offer.lower())

    def test_normalize_and_default_legacy(self):
        self.assertEqual(playbooks.normalize_intent("Commercial"), "commercial")
        self.assertEqual(playbooks.normalize_intent("solution-page"), "solution_page")
        self.assertIsNone(playbooks.normalize_intent("not-a-real-intent"))
        self.assertEqual(playbooks.intent_from_manual(None), "informational")
        self.assertEqual(playbooks.intent_from_manual({}), "informational")
        self.assertEqual(
            playbooks.intent_from_manual({"Search Intent": "consideration"}),
            "commercial",
        )

    def test_format_playbook_block_contains_header(self):
        for intent in playbooks.VALID_INTENTS:
            block = playbooks.format_playbook_block(intent=intent)
            self.assertIn(f"=== PLAYBOOK (intent={intent}) ===", block)
            self.assertIn("SECTION PLAN", block)
            self.assertIn("CTA PLAN", block)
            self.assertIn("exactly 2 CTA", block)


class PlaybookPromptInjectionTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.client_id = "pb_client"
        self.run_id = "2026-10-18_12-00-00"
        ctx = self.root / self.client_id / "context"
        ctx.mkdir(parents=True)
        (ctx / "context.md").write_text("Company Name: PbCo\n", encoding="utf-8")
        (ctx / "personas.md").write_text("## Persona\n", encoding="utf-8")
        run_dir = self.root / self.client_id / "runs" / self.run_id
        run_dir.mkdir(parents=True)
        self._clients_dir = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root
        self._pb_flag = getattr(config, "PLAYBOOKS_ENABLED", True)
        config.PLAYBOOKS_ENABLED = True

    def tearDown(self):
        config.CLIENTS_DIR = self._clients_dir
        config.PLAYBOOKS_ENABLED = self._pb_flag
        self._tmpdir.cleanup()

    def test_shared_docs_include_playbook_for_each_intent(self):
        for intent in playbooks.VALID_INTENTS:
            artifacts.save_run_manifest(
                self.client_id,
                self.run_id,
                "Topic",
                {"topic_card": "pending"},
                manual_inputs={"Intent": intent, "Topic": "Topic"},
            )
            for step in ("topic_card", "research", "assignment_brief", "outline", "draft"):
                block = prompt_cache.build_shared_documents_block(
                    self.client_id, self.run_id, step
                )
                self.assertIn(
                    f"=== PLAYBOOK (intent={intent}) ===",
                    block,
                    msg=f"missing playbook in {step} for {intent}",
                )

    def test_legacy_run_defaults_to_informational_playbook(self):
        artifacts.save_run_manifest(
            self.client_id,
            self.run_id,
            "Legacy topic",
            {"topic_card": "pending"},
            manual_inputs={"Topic": "Legacy topic"},
        )
        block = prompt_cache.build_shared_documents_block(
            self.client_id, self.run_id, "assignment_brief"
        )
        self.assertIn("=== PLAYBOOK (intent=informational) ===", block)


class LeadGenCheckIntentTests(unittest.TestCase):
    def test_informational_flags_missing_definition(self):
        findings = lead_gen_check.check_article(
            "# Title\n\nSome prose that never explains what the topic is.\n",
            intent="informational",
        )
        rules = {f.rule for f in findings}
        self.assertIn("definition_block", rules)

    def test_commercial_flags_missing_table_and_criteria(self):
        findings = lead_gen_check.check_article(
            "# Title\n\nNo table here.\n",
            intent="commercial",
        )
        rules = {f.rule for f in findings}
        self.assertIn("comparison_table", rules)
        self.assertIn("selection_criteria", rules)

    def test_solution_page_flags_pricing_and_form_cta(self):
        findings = lead_gen_check.check_article(
            "# Title\n\nWe help teams ship faster.\n",
            intent="solution_page",
        )
        rules = {f.rule for f in findings}
        self.assertIn("pricing_or_timeline", rules)
        self.assertIn("form_or_landing_cta", rules)

    def test_commercial_passes_with_table_and_criteria(self):
        body = (
            "# Compare tools\n\n"
            "## Selection criteria\n"
            "Use these decision criteria.\n\n"
            "| Option | Feature |\n"
            "| --- | --- |\n"
            "| A | Fast |\n"
            "| B | Cheap |\n\n"
            "**Try the comparison sheet**\n"
            "Download the sheet.\n"
            "[Get sheet](/sheet)\n\n"
            "**Book a demo**\n"
            "See it live.\n"
            "[Request a demo](/demo)\n"
        )
        findings = lead_gen_check.check_article(body, intent="commercial")
        rules = {f.rule for f in findings}
        self.assertNotIn("comparison_table", rules)
        self.assertNotIn("selection_criteria", rules)


class IntentApiTests(unittest.TestCase):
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
        self.client_id = "intent-client"
        (config.CLIENTS_DIR / self.client_id / "context").mkdir(parents=True)
        (config.CLIENTS_DIR / self.client_id / "runs").mkdir(parents=True)

    def tearDown(self):
        config.CLIENTS_DIR = self.original_dir
        config.MONGODB_URI = self.original_mongo_uri
        auth_store.reset_memory_store_for_tests()
        self.temp.cleanup()

    def test_rejects_invalid_intent(self):
        response = self.app.test_client().post(
            f"/clients/{self.client_id}/runs",
            headers=self.headers,
            json={
                "manual_inputs": {
                    "topic": "Test article",
                    "intent": "not-a-valid-intent",
                }
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Invalid intent", response.get_json()["detail"])

    def test_defaults_intent_to_informational(self):
        response = self.app.test_client().post(
            f"/clients/{self.client_id}/runs",
            headers=self.headers,
            json={"manual_inputs": {"topic": "Default intent article"}},
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.get_json()["run_id"]
        manifest = artifacts.read_run_manifest(self.client_id, run_id)
        self.assertEqual(manifest["manual_inputs"].get("Intent"), "informational")

    def test_persists_commercial_intent(self):
        response = self.app.test_client().post(
            f"/clients/{self.client_id}/runs",
            headers=self.headers,
            json={
                "manual_inputs": {
                    "topic": "Compare CRM tools",
                    "intent": "commercial",
                }
            },
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.get_json()["run_id"]
        manifest = artifacts.read_run_manifest(self.client_id, run_id)
        self.assertEqual(manifest["manual_inputs"].get("Intent"), "commercial")
        pb = playbooks.get_playbook(playbooks.intent_from_manifest(manifest))
        names = " ".join(s.name.lower() for s in pb.section_plan)
        self.assertIn("comparison", names)
        self.assertIn("selection", names)


class EditorialIntentSanitizeTests(unittest.TestCase):
    def test_sanitize_normalizes_intent(self):
        out = editorial_input.sanitize_manual_inputs(
            {"topic": "X", "intent": "Commercial"}
        )
        self.assertEqual(out.get("Intent"), "commercial")

    def test_invalid_intent_helper(self):
        self.assertEqual(
            editorial_input.invalid_intent_from_manual({"intent": "nope"}),
            "nope",
        )
        self.assertIsNone(
            editorial_input.invalid_intent_from_manual({"intent": "informational"})
        )
        self.assertIsNone(editorial_input.invalid_intent_from_manual({"topic": "X"}))


if __name__ == "__main__":
    unittest.main()
