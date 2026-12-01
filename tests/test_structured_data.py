"""Trust signals / JSON-LD unit tests (no network)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend import artifacts, config, structured_data


ARTICLE_WITH_FAQ = """# How intake works

Intro paragraph.

## Frequently Asked Questions

### What is intake?

Intake is the first step clinics use to collect patient data safely.

### Why does intake matter?

It reduces duplicate forms and keeps records consistent across visits.
"""

ARTICLE_NO_FAQ = """# How intake works

Intro paragraph only. No FAQ section here.
"""


class StructuredDataJsonLdTests(unittest.TestCase):
    def test_with_and_without_faq(self):
        with_faq = structured_data.build_article_jsonld(
            headline="How intake works",
            description="A guide",
            date_published="2026-01-01T00:00:00Z",
            date_modified="2026-01-02T00:00:00Z",
            author_name="Ada Author",
            organisation_name="ClinicCo",
            faq_pairs=[
                ("What is intake?", "Intake is the first step."),
                ("Why does intake matter?", "It reduces duplicate forms."),
            ],
        )
        types = {n.get("@type") for n in with_faq["@graph"]}
        self.assertIn("BlogPosting", types)
        self.assertIn("FAQPage", types)
        self.assertIn("Person", types)
        self.assertIn("Organization", types)

        without = structured_data.build_article_jsonld(
            headline="How intake works",
            description="A guide",
            date_published="2026-01-01T00:00:00Z",
            date_modified="2026-01-01T00:00:00Z",
            author_name="Ada Author",
            faq_pairs=None,
        )
        types2 = {n.get("@type") for n in without["@graph"]}
        self.assertIn("BlogPosting", types2)
        self.assertNotIn("FAQPage", types2)

    def test_faq_answers_match_visible_text(self):
        from backend import faq_schema

        pairs = faq_schema.extract_faq_pairs(ARTICLE_WITH_FAQ)
        payload = structured_data.build_article_jsonld(
            headline="How intake works",
            description="",
            date_published="2026-01-01T00:00:00Z",
            date_modified="2026-01-01T00:00:00Z",
            faq_pairs=pairs,
        )
        errors = structured_data.validate_structured_data(
            payload, visible_faq_pairs=pairs
        )
        self.assertEqual(errors, [])

        # Tamper: should fail mismatch protection.
        faq_node = next(n for n in payload["@graph"] if n.get("@type") == "FAQPage")
        faq_node["mainEntity"][0]["acceptedAnswer"]["text"] = "Invented answer."
        errors2 = structured_data.validate_structured_data(
            payload, visible_faq_pairs=pairs
        )
        self.assertTrue(any("mismatch" in e for e in errors2))

    def test_escaping_quotes_and_script(self):
        payload = structured_data.build_article_jsonld(
            headline='He said "hello" & welcome',
            description="A </script> attempt",
            date_published="2026-01-01T00:00:00Z",
            date_modified="2026-01-01T00:00:00Z",
            author_name="O'Brien",
        )
        script = structured_data.render_jsonld_script(payload)
        self.assertIn("<script type=\"application/ld+json\">", script)
        self.assertIn("<\\/", script)  # escaped closing sequence
        # Round-trip the JSON body
        body = script.split(">", 1)[1].rsplit("</script>", 1)[0].strip()
        body = body.replace("<\\/", "</")
        data = json.loads(body)
        self.assertEqual(data["@graph"][0]["headline"], 'He said "hello" & welcome')


class DateModifiedHashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.client_id = "trust-client"
        self.run_id = "2026-01-01_12-00-00"
        (self.root / self.client_id / "runs" / self.run_id).mkdir(parents=True)
        self._clients = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root
        artifacts.write_workspace_meta(
            self.client_id,
            {
                "display_name": "Trust Client",
                "trust": {
                    "enabled": True,
                    "author_name": "Ada",
                    "organisation_name": "Org",
                },
            },
        )

    def tearDown(self):
        config.CLIENTS_DIR = self._clients
        self.tmp.cleanup()

    def test_date_modified_only_changes_when_hash_changes(self):
        d1 = structured_data.resolve_dates(
            self.client_id,
            self.run_id,
            ARTICLE_NO_FAQ,
            now="2026-01-01T10:00:00Z",
        )
        d2 = structured_data.resolve_dates(
            self.client_id,
            self.run_id,
            ARTICLE_NO_FAQ,
            now="2026-01-02T10:00:00Z",
        )
        self.assertEqual(d1["content_hash"], d2["content_hash"])
        self.assertEqual(d1["date_modified"], d2["date_modified"])
        self.assertEqual(d1["date_published"], d2["date_published"])

        changed = ARTICLE_NO_FAQ + "\n\nExtra paragraph.\n"
        d3 = structured_data.resolve_dates(
            self.client_id,
            self.run_id,
            changed,
            now="2026-01-03T10:00:00Z",
        )
        self.assertNotEqual(d1["content_hash"], d3["content_hash"])
        self.assertEqual(d3["date_published"], d1["date_published"])
        self.assertEqual(d3["date_modified"], "2026-01-03T10:00:00Z")

    def test_prepare_publish_opt_in_and_bylines(self):
        off = structured_data.prepare_publish_payload(
            client_id=self.client_id,
            run_id=self.run_id,
            article_md=ARTICLE_WITH_FAQ,
            title="How intake works",
            trust={"enabled": False},
        )
        self.assertFalse(off["enabled"])
        self.assertNotIn("Published:", off["markdown"])

        on = structured_data.prepare_publish_payload(
            client_id=self.client_id,
            run_id=self.run_id,
            article_md=ARTICLE_WITH_FAQ,
            title="How intake works",
            description="Meta desc",
            trust={
                "enabled": True,
                "author_name": "Ada Author",
                "author_credentials": "RN",
                "reviewer_name": "Dr Review",
                "organisation_name": "ClinicCo",
                "field_author": "authour",
                "inject_visible_bylines": True,
                "inject_json_ld_in_body": True,
            },
        )
        self.assertTrue(on["enabled"])
        self.assertIn("**Published:**", on["markdown"])
        self.assertIn("**Last updated:**", on["markdown"])
        self.assertIn("**Reviewed by:** Dr Review", on["markdown"])
        self.assertIn("application/ld+json", on["jsonld_script"])
        self.assertEqual(on["cms_fields"].get("authour"), "Ada Author")
        types = {n.get("@type") for n in on["jsonld"]["@graph"]}
        self.assertIn("FAQPage", types)


if __name__ == "__main__":
    unittest.main()
