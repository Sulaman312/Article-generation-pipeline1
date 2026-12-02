"""CTA copy, href variants, generic WARN, UTM, link-check, lead_gen fallback."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import cta_html, cta_link, cta_policy, final_output_enforce as fo

HREF = "https://methodeapna.fr/contact"

ARTICLE = """# Batch cooking meal plans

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
    def test_model_written_cta_with_href_variants_is_detected(self):
        preferred = "https://example.com/contact"
        art = ARTICLE.replace(
            "## Questions fréquentes",
            _cta(
                "Get the free meal-plan checklist",
                "A short checklist your team can apply this week for batch cooking.",
                "Get the checklist",
                "/contact/",
            )
            + "\n## Questions fréquentes",
        )
        found = cta_html.find_markdown_ctas(art, cta_href=preferred)
        self.assertEqual(len(found), 1, msg=found)
        out, n = fo.ensure_min_ctas(art, cta_href=preferred)
        self.assertEqual(n, 0)
        self.assertEqual(len(cta_html.find_markdown_ctas(out, cta_href=preferred)), 1)
        self.assertIn("Get the free meal-plan checklist", out)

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
        with mock.patch("backend.config.CTA_COUNT", 2), mock.patch(
            "backend.cta_policy.configured_cta_count", return_value=2
        ):
            out, n = fo.ensure_min_ctas(
                ARTICLE,
                cta_href=HREF,
                lang="en",
                fill_plan=plan,
                min_ctas=2,
                max_ctas=2,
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

    def test_french_hardcoded_single_cta(self):
        out, n = fo.ensure_min_ctas(ARTICLE, cta_href=HREF, lang="fr")
        self.assertEqual(n, 1)
        found = cta_html.find_markdown_ctas(out, cta_href=HREF)
        self.assertEqual(len(found), 1)
        self.assertLess(found[0].start, out.index("## Questions fréquentes"))


class IdenticalAndGenericCtaTests(unittest.TestCase):
    def test_identical_cta_detection_when_count_two(self):
        block = _cta(
            "Want help putting this into practice?",
            "Talk with our team about your situation.",
            "Talk to our team",
            HREF,
        )
        art = ARTICLE.replace(
            "## Third section", block + "\n## Third section"
        ).replace("## Fourth section", block + "\n## Fourth section")
        with mock.patch("backend.cta_policy.configured_cta_count", return_value=2):
            findings = cta_policy.check_cta_quality(art, cta_href=HREF, strict=False)
        codes = {f["code"] for f in findings}
        self.assertIn("cta_identical", codes)
        self.assertFalse(
            next(f for f in findings if f["code"] == "cta_identical")["blocking"]
        )

    def test_identical_can_block_when_strict(self):
        block = _cta("Same", "Same body text that is long enough here.", "Contact us", HREF)
        art = ARTICLE.replace(
            "## Third section", block + "\n## Third section"
        ).replace("## Fourth section", block + "\n## Fourth section")
        with mock.patch("backend.cta_policy.configured_cta_count", return_value=2):
            findings = cta_policy.check_cta_quality(art, cta_href=HREF, strict=True)
        identical = [f for f in findings if f["code"] == "cta_identical"]
        self.assertTrue(identical)
        self.assertTrue(identical[0]["blocking"])

    def test_generic_button_warns(self):
        art = ARTICLE.replace(
            "## Questions fréquentes",
            _cta("Help", "Short.", "Learn more", HREF) + "\n## Questions fréquentes",
        )
        findings = cta_policy.check_cta_quality(art, cta_href=HREF, strict=False)
        codes = {f["code"] for f in findings}
        self.assertIn("cta_generic_button", codes)

    def test_generic_allowed_when_workspace_requires_and_copy_specific(self):
        art = ARTICLE.replace(
            "## Questions fréquentes",
            _cta(
                "A detailed walkthrough for your onboarding stack",
                "We will map your current flow and leave you with a concrete next step for the team.",
                "Contact us",
                HREF,
            )
            + "\n## Questions fréquentes",
        )
        findings = cta_policy.check_cta_quality(
            art,
            cta_href=HREF,
            required_button="Contact us",
            strict=False,
        )
        codes = {f["code"] for f in findings}
        self.assertNotIn("cta_generic_button", codes)


class CtaLinkAndUtmTests(unittest.TestCase):
    def test_utm_added_on_insert(self):
        out, _ = fo.ensure_min_ctas(ARTICLE, cta_href=HREF, lang="en")
        found = cta_html.find_markdown_ctas(out, cta_href=HREF)
        self.assertEqual(len(found), 1)
        self.assertIn("utm_source=blog", found[0].href)
        self.assertIn("utm_medium=cta", found[0].href)
        self.assertIn("utm_campaign=", found[0].href)

    def test_utm_can_be_disabled(self):
        with mock.patch("backend.config.CTA_UTM_ENABLED", False):
            tagged = cta_link.with_utm_params(HREF, campaign="batch-cooking", enabled=False)
        self.assertEqual(tagged, HREF)

    def test_empty_or_placeholder_href_fails(self):
        for bad in ("", "#", "https://example.com", "{{href}}", "todo"):
            ok, reason = cta_link.validate_cta_href(bad)
            self.assertFalse(ok, msg=bad)
            self.assertTrue(reason)

    def test_valid_relative_and_absolute_href(self):
        self.assertTrue(cta_link.validate_cta_href("/contact")[0])
        self.assertTrue(cta_link.validate_cta_href("https://methodeapna.fr/contact")[0])

    def test_link_check_network_error_is_warn_shape(self):
        status = cta_link.CtaHrefStatus(
            href=HREF, ok=False, reason="network timeout", network_error=True
        )
        self.assertTrue(status.network_error)
        self.assertFalse(status.ok)

    def test_broken_href_error_message(self):
        status = cta_link.CtaHrefStatus(
            href=HREF, ok=False, reason="404", http_fail=True
        )
        err = cta_link.BrokenCtaHrefError(status)
        self.assertIn("Publication blocked", str(err))
        self.assertIn(HREF, str(err))

    def test_check_cta_quality_blocks_invalid_href(self):
        art = ARTICLE.replace(
            "## Questions fréquentes",
            _cta(
                "Want a practical checklist for batch cooking?",
                "Download a short checklist your team can apply this week.",
                "Get the checklist",
                HREF,
            )
            + "\n## Questions fréquentes",
        )
        findings = cta_policy.check_cta_quality(
            art, cta_href="", strict=True
        )
        codes = {f["code"] for f in findings}
        self.assertIn("cta_href_invalid", codes)
        self.assertTrue(
            next(f for f in findings if f["code"] == "cta_href_invalid")["blocking"]
        )

    def test_single_cta_count_finding_when_zero(self):
        findings = cta_policy.check_cta_quality(ARTICLE, cta_href=HREF, strict=True)
        codes = {f["code"] for f in findings}
        self.assertIn("cta_count", codes)


class CmsCtaLinkGateTests(unittest.TestCase):
    def test_http_fail_blocks_cms_unless_overridden(self):
        from backend import content_to_cms

        body = ARTICLE.replace(
            "## Questions fréquentes",
            _cta(
                "Want a practical checklist for batch cooking?",
                "Download a short checklist your team can apply this week.",
                "Get the checklist",
                HREF,
            )
            + "\n## Questions fréquentes",
        )
        status = cta_link.CtaHrefStatus(
            href=HREF, ok=False, reason="404", http_fail=True
        )
        with mock.patch.object(
            content_to_cms.artifacts, "load_artifact", return_value=body
        ), mock.patch(
            "backend.context_extractor.resolve_cta_href", return_value=HREF
        ), mock.patch(
            "backend.cta_link.check_cta_href_reachable", return_value=status
        ), mock.patch.object(content_to_cms.config, "CTA_LINK_CHECK_ENABLED", True), mock.patch.object(
            content_to_cms.config, "CMS_ALLOW_BROKEN_CTA_HREF", False
        ):
            with self.assertRaises(cta_link.BrokenCtaHrefError):
                content_to_cms.run_content_to_cms("c", "r")

    def test_network_error_does_not_block_cms(self):
        from backend import content_to_cms

        body = ARTICLE.replace(
            "## Questions fréquentes",
            _cta(
                "Want a practical checklist for batch cooking?",
                "Download a short checklist your team can apply this week.",
                "Get the checklist",
                HREF,
            )
            + "\n## Questions fréquentes",
        )
        status = cta_link.CtaHrefStatus(
            href=HREF, ok=False, reason="network timeout", network_error=True
        )
        with mock.patch.object(
            content_to_cms.artifacts, "load_artifact", return_value=body
        ), mock.patch(
            "backend.context_extractor.resolve_cta_href", return_value=HREF
        ), mock.patch(
            "backend.cta_link.check_cta_href_reachable", return_value=status
        ), mock.patch.object(
            content_to_cms, "publish_check"
        ) as pub, mock.patch.object(
            content_to_cms, "resolve_cms_config", return_value={"provider": "none"}
        ), mock.patch.object(content_to_cms.config, "CTA_LINK_CHECK_ENABLED", True), mock.patch.object(
            content_to_cms.config, "CMS_ALLOW_BROKEN_CTA_HREF", False
        ), mock.patch(
            "backend.internal_markers.resolve_internal_markers",
            return_value=(body, mock.Mock(notes=lambda: [])),
        ), mock.patch(
            "backend.internal_markers.remaining_internal_markers",
            return_value=[],
        ):
            pub.ensure_publishable = mock.Mock()
            with self.assertRaises(RuntimeError) as ctx:
                content_to_cms.run_content_to_cms("c", "r")
            # Provider none is reached only if CTA gate did not block.
            self.assertIn("CMS is disabled", str(ctx.exception))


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
