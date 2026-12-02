"""INTERNAL: Supporting marker resolution, stripping, publish gate, brief links."""

from __future__ import annotations

import unittest
from unittest import mock

from backend import content_to_cms
from backend import internal_markers


SAMPLE = (
    "# Main\n\n"
    "## Key takeaways\n\n"
    "- One takeaway about chatbot QA.\n"
    "- Two takeaway about audit evidence packs.\n"
    "- Three takeaway about regression coverage.\n\n"
    "![Hero](IMAGE: hero)\n\n"
    "## Body\n\n"
    "Teams improve [chatbot regression testing]"
    "(INTERNAL: Supporting: Chatbot Regression Testing and Audit Evidence) "
    "before release. Also see [our playbook](/blog/qa-playbook) and "
    "[hiring guide](https://example.com/hiring).\n"
)


class ResolveMarkerTests(unittest.TestCase):
    def test_resolved_marker_becomes_real_url(self):
        title_map = {
            internal_markers._norm_key(
                "Chatbot Regression Testing and Audit Evidence"
            ): "/blog/chatbot-regression-testing",
        }
        out, report = internal_markers.resolve_internal_markers(
            SAMPLE,
            strip_unresolved=True,
            title_map=title_map,
            form_links=[],
        )
        self.assertIn(
            "](/blog/chatbot-regression-testing)",
            out,
        )
        self.assertNotIn("INTERNAL: Supporting:", out)
        self.assertTrue(any("Chatbot Regression" in r for r in report.resolved))

    def test_unresolved_marker_reported_and_removed(self):
        out, report = internal_markers.resolve_internal_markers(
            SAMPLE,
            strip_unresolved=True,
            title_map={},
            form_links=[],
        )
        self.assertNotIn("INTERNAL:", out)
        self.assertIn("chatbot regression testing", out)
        self.assertTrue(
            any(
                n.startswith("planned, not linked:")
                and "Chatbot Regression Testing" in n
                for n in report.notes()
            )
        )

    def test_unresolved_kept_when_strip_disabled(self):
        out, report = internal_markers.resolve_internal_markers(
            SAMPLE,
            strip_unresolved=False,
            title_map={},
            form_links=[],
        )
        self.assertIn("INTERNAL: Supporting:", out)
        self.assertTrue(report.unresolved)


class PublishGateTests(unittest.TestCase):
    def test_publish_gate_blocks_remaining_markers(self):
        leftovers = internal_markers.ensure_no_internal_markers(SAMPLE, allow=False)
        self.assertTrue(leftovers)
        with self.assertRaises(internal_markers.InternalMarkerPublishError) as ctx:
            raise internal_markers.InternalMarkerPublishError(leftovers)
        self.assertIn("INTERNAL: Supporting:", str(ctx.exception))

    def test_publish_gate_override_allows(self):
        self.assertEqual(
            internal_markers.ensure_no_internal_markers(SAMPLE, allow=True),
            [],
        )

    def test_run_content_to_cms_blocks_before_send(self):
        final = (
            "---FINAL OUTPUT START---\n"
            + SAMPLE
            + "\n---FINAL OUTPUT END---\n"
        )
        with mock.patch.object(
            content_to_cms.artifacts,
            "load_artifact",
            return_value=final,
        ), mock.patch.object(
            content_to_cms,
            "_recommended_meta",
            return_value=("", ""),
        ), mock.patch.object(
            content_to_cms.config,
            "CMS_ALLOW_INTERNAL_MARKERS",
            False,
        ):
            with self.assertRaises(internal_markers.InternalMarkerPublishError) as ctx:
                content_to_cms.run_content_to_cms("client-x", "run-x")
            self.assertIn("Chatbot Regression", str(ctx.exception))


class MissingBriefLinkTests(unittest.TestCase):
    def test_missing_brief_links_reported(self):
        form_links = [
            {"title": "QA playbook", "href": "/blog/qa-playbook", "kind": "path"},
            {"title": "Hiring guide", "href": "https://example.com/hiring", "kind": "url"},
            {"title": "Onboarding", "href": "/blog/onboarding", "kind": "path"},
            {"title": "Pricing", "href": "/pricing", "kind": "path"},
            {"title": "Case studies", "href": "/case-studies", "kind": "path"},
        ]
        # SAMPLE already contains qa-playbook + hiring; three should be missing.
        _out, report = internal_markers.resolve_internal_markers(
            SAMPLE,
            strip_unresolved=True,
            title_map={},
            form_links=form_links,
        )
        missing = report.missing_brief_links
        self.assertEqual(len(missing), 3)
        self.assertTrue(any("Onboarding" in m for m in missing))
        self.assertTrue(any("Pricing" in m for m in missing))
        self.assertTrue(any("Case studies" in m for m in missing))
        self.assertFalse(any("QA playbook" in m for m in missing))
        self.assertFalse(any("Hiring guide" in m for m in missing))

    def test_five_targets_two_missing_like_sample_brief(self):
        article = (
            "# T\n\n## Body\n\n"
            "See [playbook](/blog/qa-playbook) and [hiring](https://example.com/hiring) "
            "plus [onboarding](/blog/onboarding).\n"
        )
        form_links = [
            {"title": "QA playbook", "href": "/blog/qa-playbook", "kind": "path"},
            {"title": "Hiring guide", "href": "https://example.com/hiring", "kind": "url"},
            {"title": "Onboarding", "href": "/blog/onboarding", "kind": "path"},
            {"title": "Pricing", "href": "/pricing", "kind": "path"},
            {"title": "Case studies", "href": "/case-studies", "kind": "path"},
        ]
        _out, report = internal_markers.resolve_internal_markers(
            article,
            strip_unresolved=True,
            title_map={},
            form_links=form_links,
        )
        self.assertEqual(len(report.missing_brief_links), 2)
        joined = " | ".join(report.missing_brief_links)
        self.assertIn("Pricing", joined)
        self.assertIn("Case studies", joined)


class CleanMarkdownResolveTests(unittest.TestCase):
    def test_clean_markdown_resolves_when_client_provided(self):
        md = (
            "See [chatbot regression testing]"
            "(INTERNAL: Supporting: Chatbot Regression Testing and Audit Evidence)."
        )
        with mock.patch.object(
            internal_markers,
            "build_title_url_map",
            return_value={
                internal_markers._norm_key(
                    "Chatbot Regression Testing and Audit Evidence"
                ): "https://example.com/blog/chatbot-regression",
            },
        ):
            cleaned = content_to_cms._clean_markdown(
                md, client_id="c1", run_id="r1"
            )
        self.assertIn(
            "](https://example.com/blog/chatbot-regression)",
            cleaned,
        )
        self.assertNotIn("INTERNAL:", cleaned)


if __name__ == "__main__":
    unittest.main()
