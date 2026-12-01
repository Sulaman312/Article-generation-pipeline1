"""Original assets / proof library tests (no network)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import config, lead_gen_check, original_assets, prompts, steps
from backend.prompt_cache import CachedPrompt


class OriginalAssetsHelpersTests(unittest.TestCase):
    def test_extract_numbers_and_proper_nouns(self):
        text = (
            "Acme Robotics cut downtime 37% for Nordvik Hospital.\n"
            'SME quote: "We shipped in 14 days." — Priya Shah, CTO\n'
        )
        tokens = original_assets.extract_distinctive_tokens(text)
        joined = " ".join(tokens)
        self.assertIn("37%", joined)
        self.assertIn("14", joined)
        self.assertTrue(any("Acme" in t for t in tokens))
        self.assertTrue(any("Nordvik" in t for t in tokens))

    def test_assets_reflected_in_body(self):
        assets = "Nordvik Hospital reduced no-shows by 28% with Acme Intake."
        draft_hit = (
            "# Guide\n\nNordvik Hospital cut no-shows by 28% after adopting Acme Intake.\n"
        )
        draft_miss = "# Guide\n\nHospitals can reduce no-shows with better reminders.\n"
        self.assertTrue(original_assets.assets_reflected_in_body(assets, draft_hit))
        self.assertFalse(original_assets.assets_reflected_in_body(assets, draft_miss))

    def test_empty_assets_trigger_warn_finding(self):
        findings = lead_gen_check.check_article(
            "# Title\n\nDefinition: a process means that teams plan work.\n\n"
            "**Soft CTA**\nGet the checklist.\n[Download](/sheet)\n\n"
            "**Direct CTA**\nSee a demo.\n[Request a demo](/demo)\n",
            intent="informational",
            original_assets_text="",
        )
        hit = [f for f in findings if f.rule == "no_original_value"]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0].severity, "warn")

    def test_provided_assets_used_clears_finding(self):
        assets = "Brightlane Clinic cut intake time 42% with FormFlow."
        body = (
            "# Intake\n\n"
            "Definition: intake means that clinics collect patient data once.\n\n"
            "Brightlane Clinic cut intake time 42% with FormFlow.\n\n"
            "**Soft CTA**\nGet the checklist.\n[Download](/sheet)\n\n"
            "**Direct CTA**\nSee a demo.\n[Request a demo](/demo)\n"
        )
        findings = lead_gen_check.check_article(
            body, intent="informational", original_assets_text=assets
        )
        self.assertFalse(any(f.rule == "no_original_value" for f in findings))

    def test_format_block_none_and_provided(self):
        empty = original_assets.format_original_assets_block(manual={})
        self.assertIn("STATUS: NONE PROVIDED", empty)
        self.assertIn("ORIGINAL ASSETS", empty)
        provided = original_assets.format_original_assets_block(
            manual={"Original Assets": "ROI rose 19% at Helix Labs."}
        )
        self.assertIn("STATUS: PROVIDED", provided)
        self.assertIn("19%", provided)
        self.assertIn("Helix Labs", provided)


class OriginalAssetsPromptInjectionTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.client_id = "oa_client"
        self.run_id = "2026-11-01_10-00-00"
        ctx = self.root / self.client_id / "context"
        ctx.mkdir(parents=True)
        (ctx / "context.md").write_text("Company Name: OA Co\n", encoding="utf-8")
        (ctx / "personas.md").write_text("## Persona\n", encoding="utf-8")
        run_dir = self.root / self.client_id / "runs" / self.run_id
        run_dir.mkdir(parents=True)
        self._clients = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root

    def tearDown(self):
        config.CLIENTS_DIR = self._clients
        self._tmpdir.cleanup()

    def test_draft_unique_suffix_includes_asset_block(self):
        from backend import artifacts

        assets = "Helix Labs cut onboarding from 21 days to 9 days."
        artifacts.save_run_manifest(
            self.client_id,
            self.run_id,
            "Onboarding",
            {"draft": "pending", "outline": "done"},
            manual_inputs={
                "Topic": "Onboarding",
                "Original Assets": assets,
                "Intent": "informational",
            },
        )
        (self.root / self.client_id / "runs" / self.run_id / "outline.md").write_text(
            "---OUTLINE---\nH1: Test\n", encoding="utf-8"
        )

        captured: dict[str, str] = {}

        def fake_cached_prompt(*_a, **kwargs):
            captured["unique_suffix"] = kwargs.get("unique_suffix") or ""
            return CachedPrompt(
                system_text="sys",
                shared_docs_text="",
                unique_text=captured["unique_suffix"],
                session_id="s",
                step_label="draft",
            )

        def fake_chat(prompt, **_kwargs):
            # Stubbed model response: uses assets, invents nothing extra.
            return (
                "---DRAFT START---\n"
                "# Onboarding\n\n"
                "Helix Labs cut onboarding from 21 days to 9 days.\n"
                "---DRAFT END---\n"
            )

        with patch.object(steps, "_cached_prompt", side_effect=fake_cached_prompt), patch.object(
            steps, "_chat_complete", side_effect=fake_chat
        ), patch.object(
            steps, "_enforce_french", side_effect=lambda text, **k: text
        ), patch.object(
            steps, "_ensure_draft_word_count", side_effect=lambda text, *a, **k: text
        ), patch(
            "backend.writing_format_enforce.enforce_article",
            side_effect=lambda t, **k: t,
        ), patch(
            "backend.faq_schema.enforce_faq_answer_length", side_effect=lambda t: t
        ), patch(
            "backend.draft_preflight.check_draft", return_value=[]
        ), patch.object(
            steps, "run_supporting_posts", return_value=""
        ):
            out = steps.run_step_5(self.client_id, self.run_id, "")

        self.assertIn("=== ORIGINAL ASSETS", captured.get("unique_suffix", ""))
        self.assertIn("21", captured.get("unique_suffix", ""))
        self.assertIn("Helix Labs", captured.get("unique_suffix", ""))
        self.assertIn("never invent", captured.get("unique_suffix", "").lower())
        self.assertIn("Helix Labs", out)
        self.assertIn("21", out)
        self.assertIn("9 days", out)
        self.assertNotIn("MegaCorp", out)

    def test_proof_library_registered_in_catalog(self):
        from backend import artifacts

        names = {s["filename"] for s in artifacts.workspace_artifact_specs(self.client_id)}
        self.assertIn("proof_library.md", names)
        self.assertIn("proof_library.md", config.CONTEXT_FILE_LABELS)
        self.assertIn(
            "ORIGINAL VALUE",
            prompts.ASSIGNMENT_BRIEF_PROMPT,
        )


if __name__ == "__main__":
    unittest.main()
