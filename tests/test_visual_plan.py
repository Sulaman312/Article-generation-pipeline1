"""Visual plan: outline VISUAL lines, placeholders, alt / benchmark advisory."""

from __future__ import annotations

import unittest

from backend import lead_gen_check, visual_plan


SAMPLE_OUTLINE = """
---OUTLINE START---
H1: Compare CRM tools for mid market teams

LEDE NOTE / KEY TAKEAWAYS NOTE: Plan takeaways then hero image.

H2: What a CRM comparison must cover
  PURPOSE: Frame the decision
  KEY POINTS:
    - Scope
    - Must-haves
  VISUAL: type=none; brief=Prose only; alt=none
  FORMAT: paragraph
  WORD COUNT: 180-220

H2: Feature comparison
  PURPOSE: Side-by-side capabilities
  VISUAL: type=table; brief=Three-column comparison of CRM plans; alt=none
  FORMAT: table
  WORD COUNT: 220-260

H2: Implementation timeline
  PURPOSE: Show realistic rollout phases
  VISUAL: type=diagram; brief=Three-phase rollout flowchart; alt=Flowchart of CRM rollout phases for mid market teams; slug=crm-rollout-flow
  FORMAT: paragraph
  WORD COUNT: 200-240

H2: Admin screenshot walkthrough
  PURPOSE: Orient readers in the UI
  VISUAL: type=screenshot; brief=Settings screen with SSO toggle highlighted; alt=CRM settings screen showing SSO toggle for admins; slug=crm-sso-settings
  FORMAT: short paragraphs with subheads
  WORD COUNT: 180-200

IMAGE PLAN: Hero after takeaways; plus diagram and screenshot mid-body.
TOTAL ESTIMATED WORD COUNT: 1500
---OUTLINE END---
"""


class OutlineVisualParseTests(unittest.TestCase):
    def test_parses_visual_lines_per_h2(self):
        specs = visual_plan.parse_outline_visuals(SAMPLE_OUTLINE)
        self.assertEqual(len(specs), 4)
        by_section = {s.section: s for s in specs}
        self.assertEqual(by_section["What a CRM comparison must cover"].type, "none")
        self.assertEqual(by_section["Feature comparison"].type, "table")
        self.assertEqual(by_section["Feature comparison"].brief, "Three-column comparison of CRM plans")
        diagram = by_section["Implementation timeline"]
        self.assertEqual(diagram.type, "diagram")
        self.assertIn("Flowchart", diagram.alt)
        self.assertEqual(diagram.slug, "crm-rollout-flow")
        shot = by_section["Admin screenshot walkthrough"]
        self.assertEqual(shot.type, "screenshot")
        self.assertTrue(shot.needs_image_placeholder)

    def test_placeholder_format(self):
        specs = visual_plan.parse_outline_visuals(SAMPLE_OUTLINE)
        diagram = next(s for s in specs if s.type == "diagram")
        md = diagram.placeholder_markdown()
        self.assertTrue(md.startswith("!["))
        self.assertIn("](IMAGE: crm-rollout-flow)", md)
        self.assertNotIn("-", md[2 : md.index("]")])  # alt has no hyphen
        table = next(s for s in specs if s.type == "table")
        self.assertEqual(table.placeholder_markdown(), "")

    def test_dash_brief_form(self):
        raw = "H2: Pricing\n  VISUAL: chart — Monthly cost bands by seat count — alt: Bar chart of CRM seat pricing bands\n"
        specs = visual_plan.parse_outline_visuals(raw)
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0].type, "chart")
        self.assertIn("Monthly cost", specs[0].brief)
        self.assertIn("Bar chart", specs[0].alt)


class VisualBenchmarkTests(unittest.TestCase):
    def test_target_from_median_line(self):
        lo, hi = visual_plan.target_image_count(
            "Competitor benchmarks\n- Images per page median: 3-4\n"
        )
        self.assertEqual((lo, hi), (3, 4))

    def test_default_when_missing(self):
        self.assertEqual(visual_plan.target_image_count(""), (2, 3))


class AltAndLeadGenVisualTests(unittest.TestCase):
    def test_alt_check_flags_empty_and_poor(self):
        md = (
            "# Title\n\n"
            "![](IMAGE: hero)\n\n"
            "![ok descriptive scene of a dashboard](IMAGE: dash)\n\n"
            "![x](IMAGE: tiny)\n"
        )
        findings = visual_plan.check_visuals(md, layout_benchmark="Images per page median: 2-3")
        rules = {f.rule for f in findings}
        self.assertIn("image_alt_missing", rules)
        self.assertIn("image_alt_poor", rules)

    def test_images_below_benchmark(self):
        md = "# Title\n\nOnly prose, no visuals.\n"
        findings = visual_plan.check_visuals(
            md, layout_benchmark="Images per page median: 3-4"
        )
        self.assertTrue(any(f.rule == "images_below_benchmark" for f in findings))

    def test_lead_gen_includes_visual_findings(self):
        md = "# Title\n\n![a-b](IMAGE: bad)\n"
        findings = lead_gen_check.check_article(
            md,
            intent="informational",
            original_assets_text="Client Acme saw 12% lift in demo bookings.",
            layout_benchmark="Images per page median: 3-4",
            outline_text=SAMPLE_OUTLINE,
        )
        rules = {f.rule for f in findings}
        self.assertTrue(
            rules & {"image_alt_poor", "images_below_benchmark", "image_alt_missing"},
            msg=rules,
        )

    def test_enough_good_placeholders_pass_count_gate(self):
        md = (
            "# Title\n\n"
            "![Recruiter reviewing ranked candidates on a laptop](IMAGE: hero)\n\n"
            "## Mid\n\n"
            "![Flowchart of CRM rollout phases for mid market teams](IMAGE: crm-rollout-flow)\n\n"
            "## More\n\n"
            "![CRM settings screen showing SSO toggle for admins](IMAGE: crm-sso-settings)\n"
        )
        findings = visual_plan.check_visuals(
            md,
            layout_benchmark="Images per page median: 2-3",
            outline_text=SAMPLE_OUTLINE,
        )
        self.assertFalse(
            any(f.rule == "images_below_benchmark" for f in findings),
            msg=findings,
        )
        self.assertEqual(visual_plan.count_image_placeholders(md), 3)


if __name__ == "__main__":
    unittest.main()
