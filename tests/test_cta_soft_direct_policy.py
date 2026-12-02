"""CTA soft/direct copy, href detection variants, identical/generic WARN, lead_gen fallback."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import cta_html, cta_policy, final_output_enforce as fo

HREF = "https://methodeapna.fr/contact"

ARTICLE = """# Title

## Intro section

Paragraph one is long enough to count as body text for the article.

## Second section

Paragraph two is long enough to count as body text for the article.

## Third section

Paragraph three is long enough to count as body text for the article.

## Fourth section

Paragraph four is long enough to count as body text for the article.

## Questions fréquentes

### Q?

Answer.

## Conclusion

Done.
"""


def _cta(headline: str, body: str, button: str, href: str) -> str:
    return f"**{headline}**\n\n{body}\n\n[{button}]({href})\n"


class HrefDetectionVariantTests(unittest.TestCase):
    def test_model_written_pair_with_href_variants_is_detected(self):
        preferred = "https://example.com/contact"
        art = ARTICLE.replace(
            "## Third section",
            _cta(
                "Get the free checklist",
                "A short checklist your team can apply this week.",
                "Get the checklist",
                "/contact/",
            )
            + "\n## Third section",
        ).replace(
            "## Fourth section",
            _cta(
                "Book a product walkthrough",
                "Talk through your stack and leave with a clear next step.",
                "Book a walkthrough",
                "https://example.com/contact?utm_source=blog",
            )
            + "\n## Fourth section",
        )
        found = cta_html.find_markdown_ctas(art, cta_href=preferred)
        self.assertEqual(len(found), 2, msg=found)
        out, n = fo.ensure_min_ctas(art, cta_href=preferred)
        self.assertEqual(n, 0)
        self.assertEqual(out, art)
        self.assertIn("Get the free checklist", out)
        self.assertIn("Book a product walkthrough", out)

    def test_relative_absolute_trailing_slash_query_all_match(self):
        preferred = "https://example.com/contact"
        variants = [
            "/contact",
            "/contact/",
            "https://example.com/contact",
            "https://example.com/contact/",
            "https://example.com/contact?ref=article",
            "https://example.com/contact/?utm=1",
        ]
        for href in variants:
            with self.subTest(href=href):
                self.assertTrue(
                    cta_html.href_matches_preferred(href, preferred),
                    msg=href,
                )


class SoftDirectFillTests(unittest.TestCase):
    def test_slot_specific_copy_differs(self):
        plan = cta_policy.resolve_cta_fill_plan(
            lang="en",
            intent="informational",
            brief_text="",
            cta_guidelines_text="",
        )
        self.assertNotEqual(plan.soft.fingerprint(), plan.direct.fingerprint())
        out, n = fo.ensure_min_ctas(
            ARTICLE, cta_href=HREF, lang="en", fill_plan=plan
        )
        self.assertEqual(n, 2)
        self.assertIn(plan.soft.headline, out)
        self.assertIn(plan.direct.headline, out)
        self.assertNotEqual(plan.soft.button, plan.direct.button)

    def test_playbook_commercial_soft_vs_direct(self):
        plan = cta_policy.resolve_cta_fill_plan(lang="en", intent="commercial")
        self.assertIn("comparison", plan.soft.body.lower() + plan.soft.headline.lower())
        self.assertTrue(
            "demo" in plan.direct.body.lower()
            or "demo" in plan.direct.headline.lower()
            or "talk" in plan.direct.button.lower()
        )
        self.assertNotEqual(plan.soft.fingerprint(), plan.direct.fingerprint())

    def test_french_hardcoded_soft_direct_differ(self):
        out, n = fo.ensure_min_ctas(ARTICLE, cta_href=HREF, lang="fr")
        self.assertEqual(n, 2)
        self.assertIn("checklist", out.lower())
        # Two distinct button labels.
        self.assertEqual(out.count(f"]({HREF})"), 2)
        found = cta_html.find_markdown_ctas(out, cta_href=HREF)
        self.assertEqual(len(found), 2)
        self.assertNotEqual(found[0].button, found[1].button)
        self.assertNotEqual(found[0].headline, found[1].headline)


class IdenticalAndGenericCtaTests(unittest.TestCase):
    def test_identical_cta_detection(self):
        block = _cta(
            "Want help putting this into practice?",
            "Talk with our team about your situation.",
            "Talk to our team",
            HREF,
        )
        art = ARTICLE.replace(
            "## Third section", block + "\n## Third section"
        ).replace("## Fourth section", block + "\n## Fourth section")
        findings = cta_policy.check_cta_quality(art, cta_href=HREF, strict=False)
        codes = {f["code"] for f in findings}
        self.assertIn("cta_identical", codes)
        self.assertFalse(findings[0]["blocking"])

    def test_identical_can_block_when_strict(self):
        block = _cta("Same", "Same body text that is long enough here.", "Contact us", HREF)
        art = ARTICLE.replace(
            "## Third section", block + "\n## Third section"
        ).replace("## Fourth section", block + "\n## Fourth section")
        findings = cta_policy.check_cta_quality(art, cta_href=HREF, strict=True)
        identical = [f for f in findings if f["code"] == "cta_identical"]
        self.assertTrue(identical)
        self.assertTrue(identical[0]["blocking"])

    def test_generic_button_warns_unless_specific_copy(self):
        art = ARTICLE.replace(
            "## Third section",
            _cta("Help", "Short.", "Learn more", HREF) + "\n## Third section",
        ).replace(
            "## Fourth section",
            _cta(
                "A detailed walkthrough for your onboarding stack",
                "We will map your current flow and leave you with a concrete next step for the team.",
                "Contact us",
                HREF,
            )
            + "\n## Fourth section",
        )
        findings = cta_policy.check_cta_quality(
            art,
            cta_href=HREF,
            required_button="Contact us",
            strict=False,
        )
        codes = {f["code"] for f in findings}
        self.assertIn("cta_generic_button", codes)


class LeadGenFallbackReportingTests(unittest.TestCase):
    def test_empty_lead_gen_reports_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = "c1"
            ctx = root / client / "context"
            ctx.mkdir(parents=True)
            (ctx / "lead_gen.md").write_text(
                cta_policy.lead_gen_placeholder(), encoding="utf-8"
            )
            with mock.patch("backend.artifacts.config.CLIENTS_DIR", root):
                self.assertTrue(cta_policy.lead_gen_is_empty(client))
                note = cta_policy.lead_gen_fallback_note(client_id=client)
                self.assertEqual(note, cta_policy.LEAD_GEN_EMPTY_MSG)

    def test_filled_lead_gen_used_for_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = "c1"
            ctx = root / client / "context"
            ctx.mkdir(parents=True)
            (ctx / "lead_gen.md").write_text(
                "# Lead gen\n\n"
                "## Soft CTA\n\n"
                "**Soft headline from lead gen**\n\n"
                "Soft body explaining the checklist offer for readers.\n\n"
                "[Soft label](/contact)\n\n"
                "## Direct CTA\n\n"
                "**Direct headline from lead gen**\n\n"
                "Direct body inviting a demo conversation with the team.\n\n"
                "[Direct label](/contact)\n",
                encoding="utf-8",
            )
            with mock.patch("backend.artifacts.config.CLIENTS_DIR", root):
                plan = cta_policy.resolve_cta_fill_plan(client_id=client, lang="en")
            self.assertFalse(plan.lead_gen_empty)
            self.assertEqual(plan.soft.headline, "Soft headline from lead gen")
            self.assertEqual(plan.direct.headline, "Direct headline from lead gen")
            self.assertEqual(plan.sources.get("soft"), "lead_gen.md")


if __name__ == "__main__":
    unittest.main()
