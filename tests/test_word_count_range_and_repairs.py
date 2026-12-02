"""Word-count range parsing, lede repair, multipass trim, and gate reporting."""

from __future__ import annotations

import unittest
from unittest import mock

from backend import config
from backend import editorial_input
from backend import hard_gates
from backend import word_count_enforce


HERO = "![Alt text for hero](IMAGE: hero-slug)"


def _opening(lede: str) -> str:
    return f"# Title\n\n## Key takeaways\n\n{lede}\n\n{HERO}\n"


GOOD_LEDE = (
    "- Online vet visits let pet owners get clinical advice without a long clinic wait.\n"
    "- This guide explains who telehealth works for and what to prepare beforehand.\n"
    "- Know when you still need an in-person exam so you can book the right option with confidence."
)


def _words(n: int, seed: str = "word") -> str:
    return " ".join(f"{seed}{i}" for i in range(n))


class WordCountRangeParseTests(unittest.TestCase):
    def test_single_number_keeps_tolerance(self):
        spec = editorial_input.parse_word_count_spec("2000")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.target, 2000)
        self.assertEqual(spec.low, 1900)
        self.assertEqual(spec.high, 2100)
        self.assertFalse(spec.is_range)

    def test_hyphen_range(self):
        spec = editorial_input.parse_word_count_spec("1800-2200")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.low, 1800)
        self.assertEqual(spec.high, 2200)
        self.assertEqual(spec.target, 2000)
        self.assertTrue(spec.is_range)

    def test_en_dash_and_commas(self):
        spec = editorial_input.parse_word_count_spec("1,800 – 2,200")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.low, 1800)
        self.assertEqual(spec.high, 2200)
        self.assertEqual(spec.target, 2000)

    def test_em_dash_range(self):
        spec = editorial_input.parse_word_count_spec("1800—2200")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual((spec.low, spec.high), (1800, 2200))

    def test_to_range_with_spaces(self):
        spec = editorial_input.parse_word_count_spec("1800 to 2200")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual((spec.low, spec.high), (1800, 2200))

    def test_manual_and_manifest(self):
        manual = {"Word Count": "1,800-2,200"}
        spec = editorial_input.word_count_spec_from_manual(manual)
        self.assertEqual(spec and spec.high, 2200)
        manifest = {"manual_inputs": manual, "target_word_count": 1800}
        resolved = editorial_input.word_count_spec_from_manifest(manifest)
        self.assertEqual(resolved and resolved.low, 1800)
        self.assertEqual(resolved and resolved.high, 2200)

    def test_gate_message_includes_form_source(self):
        spec = editorial_input.parse_word_count_spec("1800-2200")
        assert spec is not None
        msg = spec.gate_message(2221)
        self.assertIn("2,221", msg)
        self.assertIn("1,800-2,200", msg)
        self.assertIn("from the form", msg)


class WordCountGateRangeTests(unittest.TestCase):
    def _article_with_body_words(self, n: int) -> str:
        base = _opening(GOOD_LEDE) + "\n## Section\n\n"
        base_words = editorial_input.count_article_words(base + "x")
        need = n - (base_words - 1)
        return base + _words(max(1, need), "pad") + "\n"

    def test_article_within_range_passes_1800_2200(self):
        """~2.1k words fails old first-number±100 (1700–1900) but passes form range."""
        spec = editorial_input.parse_word_count_spec("1800-2200")
        assert spec is not None
        art = self._article_with_body_words(2100)
        words = editorial_input.count_article_words(art)
        self.assertEqual(words, 2100)

        issue, counted = hard_gates.check_word_count(art, spec.target, spec=spec)
        self.assertEqual(counted, 2100)
        self.assertIsNone(issue)

        # Old ±100 around first number (1800 → 1700–1900) would have failed.
        old_issue, _ = hard_gates.check_word_count(art, 1800)
        self.assertIsNotNone(old_issue)

    def test_2221_article_can_pass_1800_2200_after_trim(self):
        """A 2,221-word draft is over range, but multipass trim can bring it into 1800–2200."""
        spec = editorial_input.parse_word_count_spec("1800-2200")
        assert spec is not None
        art = self._article_with_body_words(2221)
        issue, counted = hard_gates.check_word_count(art, spec.target, spec=spec)
        self.assertEqual(counted, 2221)
        self.assertIsNotNone(issue)
        self.assertIn("from the form", issue.message)

        log: list[str] = []

        def fake_trim_section_body(**kwargs):
            body = kwargs["body"]
            cap = int(kwargs["cap_words"])
            tokens = body.split()
            return " ".join(tokens[: max(50, min(len(tokens), cap))])

        with mock.patch.object(
            word_count_enforce, "trim_section_body", side_effect=fake_trim_section_body
        ):
            trimmed = word_count_enforce.trim_article_by_sections(
                art,
                spec.target,
                max_passes=3,
                low=spec.low,
                high=spec.high,
                spec=spec,
                repair_log=log,
            )
        after = editorial_input.count_article_words(trimmed)
        self.assertLessEqual(after, spec.high)
        self.assertGreaterEqual(after, spec.low)
        issue_after, _ = hard_gates.check_word_count(trimmed, spec.target, spec=spec)
        self.assertIsNone(issue_after)
        self.assertTrue(any("trim pass" in n for n in log))


class LedeRepairTests(unittest.TestCase):
    def test_lede_repair_touches_only_lede(self):
        long_lede = (
            "- First takeaway covers a long clinical telehealth visit path with many filler words "
            "that stretch far beyond the limit while keeping the number 42 intact for verification "
            "and adding still more explanatory padding about scheduling logistics for busy owners.\n"
            "- Second takeaway repeats similar advice about preparing pets beforehand with more "
            "padding phrases that add length without changing the core claim about readiness "
            "including checklists photos videos and medication histories before the call starts.\n"
            "- Third takeaway explains when an in-person exam is still required so owners book "
            "correctly and includes even more redundant phrasing to force an overshoot past eighty "
            "words while preserving every original claim for the repair check."
        )
        body = (
            "## Next section\n\n"
            "Unique body sentence about scheduling that must remain unchanged after repair.\n"
        )
        art = _opening(long_lede) + "\n" + body
        before_lede = hard_gates.extract_lede_text(art)
        self.assertGreater(len(hard_gates._word_tokens(before_lede)), hard_gates.LEDE_MAX_WORDS)

        fixed, note = hard_gates.repair_lede_takeaways(art, allow_llm=False)
        self.assertIsNotNone(note)
        after_lede = hard_gates.extract_lede_text(fixed)
        self.assertLessEqual(len(hard_gates._word_tokens(after_lede)), hard_gates.LEDE_MAX_WORDS)
        self.assertIn("42", after_lede)
        self.assertIn("Unique body sentence about scheduling", fixed)
        # Body after takeaways/image unchanged aside from lede zone
        self.assertIn("## Next section", fixed)
        self.assertEqual(
            fixed.split("## Next section", 1)[1].strip(),
            art.split("## Next section", 1)[1].strip(),
        )


class MultipassTrimTests(unittest.TestCase):
    def test_drop_redundant_then_multipass_trim_logs(self):
        takeaways = GOOD_LEDE
        # Section that heavily overlaps takeaways
        overlap = (
            "## Opening points restated\n\n"
            "Online vet visits let pet owners get clinical advice without a long clinic wait. "
            "This guide explains who telehealth works for and what to prepare beforehand. "
            "Know when you still need an in-person exam so you can book the right option with confidence.\n"
        )
        fat = _words(500, "fat")
        art = (
            _opening(takeaways)
            + "\n"
            + overlap
            + f"\n## Deep dive\n\n{fat}\n"
        )
        before = editorial_input.count_article_words(art)
        dropped_text, dropped = word_count_enforce.drop_redundant_overlapping_sections(art)
        self.assertTrue(dropped)
        self.assertNotIn("## Opening points restated", dropped_text)
        after_drop = editorial_input.count_article_words(dropped_text)
        self.assertLess(after_drop, before)

        log: list[str] = []
        calls = {"n": 0}

        def fake_trim_section_body(**kwargs):
            calls["n"] += 1
            body = kwargs["body"]
            # Cut roughly in half each call
            tokens = body.split()
            return " ".join(tokens[: max(40, len(tokens) // 2)])

        with mock.patch.object(
            word_count_enforce, "trim_section_body", side_effect=fake_trim_section_body
        ):
            # Target low enough that trim must run after drop
            out = word_count_enforce.trim_article_by_sections(
                art,
                200,
                max_passes=3,
                low=100,
                high=250,
                repair_log=log,
            )
        self.assertTrue(any("drop redundant" in n or "trim pass" in n for n in log))
        self.assertLessEqual(editorial_input.count_article_words(out), 250)
        self.assertGreaterEqual(calls["n"], 1)

    def test_short_draft_names_thin_outline_sections(self):
        outline = (
            "---OUTLINE START---\n"
            "H2: Setup\n"
            "  WORD COUNT: 400–450 words\n"
            "H2: Steps\n"
            "  WORD COUNT: 500–550 words\n"
            "---OUTLINE END---\n"
        )
        art = (
            _opening(GOOD_LEDE)
            + "\n## Setup\n\n"
            + _words(20, "setup")
            + "\n\n## Steps\n\n"
            + _words(30, "step")
            + "\n"
        )
        thin = word_count_enforce.outline_thin_sections(art, outline)
        self.assertTrue(any("Setup" in t for t in thin))
        self.assertTrue(any("Steps" in t for t in thin))


class FailureReportingTests(unittest.TestCase):
    def test_failure_message_includes_attempts_and_remaining(self):
        report = hard_gates.GateReport(
            issues=[
                hard_gates.GateIssue(
                    "word_count",
                    "Body word count is 2,500; required 1,800-2,200 from the form (1800-2200).",
                ),
                hard_gates.GateIssue(
                    "lede_length",
                    "Key takeaways is 92 words; required 40-80.",
                ),
            ],
            body_words=2500,
            lede_words=92,
            word_count_low=1800,
            word_count_high=2200,
            repair_attempts=[
                "lede_length repair (deterministic): 92 → 88 words",
                "word_count trim pass 1: 2,600 → 2,500 (target 2,000, bounds 1,800-2,200)",
            ],
        )
        msg = report.failure_message()
        self.assertIn("Repairs attempted:", msg)
        self.assertIn("lede_length repair", msg)
        self.assertIn("Remaining after repairs:", msg)
        self.assertIn("2,500", msg)
        self.assertIn("1,800-2,200", msg)
        self.assertIn("lede words=92", msg)

    def test_block_codes_default_only_when_strict(self):
        with mock.patch.object(config, "HARD_GATES_STRICT", False):
            with mock.patch.dict("os.environ", {}, clear=False):
                # Ensure unset
                import os

                os.environ.pop("HARD_GATES_BLOCK_CODES", None)
                self.assertEqual(config.hard_gates_block_codes(), set())
        with mock.patch.object(config, "HARD_GATES_STRICT", True):
            import os

            os.environ.pop("HARD_GATES_BLOCK_CODES", None)
            self.assertEqual(
                config.hard_gates_block_codes(),
                {"lede_length", "word_count"},
            )

    def test_block_codes_env_override(self):
        import os

        with mock.patch.dict(os.environ, {"HARD_GATES_BLOCK_CODES": "lede_length"}):
            self.assertEqual(config.hard_gates_block_codes(), {"lede_length"})


if __name__ == "__main__":
    unittest.main()
