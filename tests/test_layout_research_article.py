"""Article-flow layout research (no network)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import artifacts, config, layout_research, prompt_cache, steps
from backend.pipeline import STEP_ORDER, STEP_RUNNERS
from backend.pipeline_steps import ARTICLE_STEP_ORDER


SAMPLE_HTML = """
<html><body>
<h1>Guide to widgets</h1>
<p>""" + ("Word " * 120) + """</p>
<h2>What are widgets</h2>
<p>""" + ("More " * 80) + """</p>
<table><tr><td>a</td><td>b</td></tr></table>
<img src="/a.png" alt="a"/><img src="/b.png" alt="b"/>
<h2>Frequently Asked Questions</h2>
<p>FAQ body here.</p>
<a class="cta-button" href="/contact">Contact us</a>
<a href="/demo">Book a demo</a>
</body></html>
"""


class AnalyzeHtmlTests(unittest.TestCase):
    def test_analyze_html_counts(self):
        m = layout_research.analyze_html(SAMPLE_HTML, url="https://example.com/a")
        self.assertTrue(m.ok)
        self.assertGreater(m.words, 100)
        self.assertEqual(m.h2_count, 2)
        self.assertTrue(m.has_table)
        self.assertTrue(m.has_faq)
        self.assertEqual(m.images, 2)
        self.assertGreaterEqual(m.ctas, 1)

    def test_aggregate_benchmark_fields(self):
        pages = [
            layout_research.analyze_html(SAMPLE_HTML, url="https://example.com/a"),
            layout_research.analyze_html(SAMPLE_HTML, url="https://example.com/b"),
        ]
        bench = layout_research.aggregate_benchmarks(pages)
        self.assertEqual(bench["pages_measured"], 2)
        self.assertIsInstance(bench["median_words"], int)
        self.assertIsNotNone(bench["min_words"])
        self.assertIsNotNone(bench["max_words"])
        self.assertEqual(bench["median_h2"], 2)
        self.assertGreaterEqual(bench["share_tables"], 0.9)
        self.assertGreaterEqual(bench["share_faq"], 0.9)
        self.assertEqual(bench["median_images"], 2)
        self.assertIsInstance(bench["median_ctas"], int)


class ArticleLayoutStepTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.prev = config.CLIENTS_DIR
        config.CLIENTS_DIR = self.root
        self.client_id = "c1"
        self.run_id = "2026-03-02_10-00-00"
        (self.root / self.client_id / "runs" / self.run_id).mkdir(parents=True)
        artifacts.save_artifact(
            self.client_id,
            self.run_id,
            "serp_research",
            "---SERP RESEARCH START---\n"
            "Top results: https://example.com/one and https://example.com/two\n"
            "---SERP RESEARCH END---\n",
        )

    def tearDown(self):
        config.CLIENTS_DIR = self.prev
        self._tmp.cleanup()

    def test_step_in_article_order(self):
        self.assertIn("layout_research", ARTICLE_STEP_ORDER)
        self.assertEqual(
            ARTICLE_STEP_ORDER.index("layout_research"),
            ARTICLE_STEP_ORDER.index("serp_research") + 1,
        )
        self.assertEqual(
            ARTICLE_STEP_ORDER.index("research"),
            ARTICLE_STEP_ORDER.index("layout_research") + 1,
        )
        self.assertIn("layout_research", STEP_RUNNERS)
        self.assertEqual(STEP_ORDER, ARTICLE_STEP_ORDER)

    def test_writes_artifacts_with_mocked_fetch(self):
        fake = layout_research.FetchResult(
            url="https://example.com/one",
            ok=True,
            status=200,
            detail="ok",
            body=SAMPLE_HTML,
        )
        with mock.patch.object(layout_research, "fetch_url_safe", return_value=fake):
            out = steps.run_layout_research(self.client_id, self.run_id, "")
        self.assertIn("LAYOUT RESEARCH", out)
        run_dir = artifacts.get_run_dir(self.client_id, self.run_id)
        self.assertTrue((run_dir / "layout_research.md").is_file())
        bench_path = run_dir / "layout_benchmark.json"
        self.assertTrue(bench_path.is_file())
        data = json.loads(bench_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(data["pages_measured"], 1)
        self.assertIn("median_words", data)
        self.assertIn("median_h2", data)
        self.assertIn("share_tables", data)
        self.assertIn("share_faq", data)
        self.assertIn("median_images", data)
        self.assertIn("median_ctas", data)

    def test_failure_does_not_break_run(self):
        with mock.patch.object(
            layout_research, "run_layout_research_from_serp", side_effect=RuntimeError("boom")
        ):
            out = steps.run_layout_research(self.client_id, self.run_id, "")
        self.assertIn("non-fatal", out.lower())
        run_dir = artifacts.get_run_dir(self.client_id, self.run_id)
        self.assertTrue((run_dir / "layout_research.md").is_file())
        self.assertTrue((run_dir / "layout_benchmark.json").is_file())

    def test_disabled_writes_skip_note(self):
        prev = getattr(config, "LAYOUT_RESEARCH_ENABLED", True)
        config.LAYOUT_RESEARCH_ENABLED = False
        try:
            out = steps.run_layout_research(self.client_id, self.run_id, "")
        finally:
            config.LAYOUT_RESEARCH_ENABLED = prev
        self.assertIn("disabled", out.lower())
        data = json.loads(
            (artifacts.get_run_dir(self.client_id, self.run_id) / "layout_benchmark.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(data.get("pages_measured"), 0)

    def test_research_receives_measured_block(self):
        run_dir = artifacts.get_run_dir(self.client_id, self.run_id)
        layout_research.write_layout_benchmark(
            run_dir,
            {
                "pages_measured": 2,
                "median_words": 1500,
                "min_words": 1200,
                "max_words": 1800,
                "median_h2": 5,
                "share_tables": 0.5,
                "share_faq": 0.75,
                "median_images": 3,
                "median_ctas": 2,
                "common_h2_order": ["What are widgets", "Frequently Asked Questions"],
                "pages": [],
            },
        )
        artifacts.save_artifact(
            self.client_id,
            self.run_id,
            "layout_research",
            "---LAYOUT RESEARCH START---\n## Aggregate benchmarks\n- median_words: 1500\n"
            "---LAYOUT RESEARCH END---\n",
        )
        artifacts.save_artifact(
            self.client_id,
            self.run_id,
            "topic_card",
            "---TOPIC CARD START---\nPRIMARY KEYWORD: widgets\n---TOPIC CARD END---\n",
        )
        captured: dict = {}

        def fake_chat(cached, **kwargs):
            captured["unique"] = cached.unique_text
            captured["shared"] = cached.shared_docs_text
            return "---SERP ANALYSIS START---\n## Snapshot\nok\n---SERP ANALYSIS END---\n"

        with mock.patch.object(steps, "_chat_complete", side_effect=fake_chat):
            with mock.patch.object(steps, "_enforce_french", side_effect=lambda t, **k: t):
                steps.run_step_3(self.client_id, self.run_id, "")
        self.assertIn("MEASURED COMPETITOR LAYOUT", captured.get("unique", ""))

    def test_brief_and_outline_get_layout_benchmarks_shared_doc(self):
        run_dir = artifacts.get_run_dir(self.client_id, self.run_id)
        layout_research.write_layout_benchmark(
            run_dir,
            {
                "pages_measured": 1,
                "median_words": 1400,
                "min_words": 1400,
                "max_words": 1400,
                "median_h2": 4,
                "share_tables": 1.0,
                "share_faq": 1.0,
                "median_images": 2,
                "median_ctas": 2,
                "common_h2_order": ["Definition", "FAQ"],
                "pages": [],
            },
        )
        for step in ("assignment_brief", "outline"):
            block = prompt_cache.build_shared_documents_block(
                self.client_id, self.run_id, step
            )
            self.assertIn("LAYOUT BENCHMARKS", block, msg=step)
            self.assertIn("median_words: 1400", block, msg=step)

    def test_lead_gen_reads_benchmark_json(self):
        from backend import lead_gen_check

        run_dir = artifacts.get_run_dir(self.client_id, self.run_id)
        layout_research.write_layout_benchmark(
            run_dir,
            {
                "pages_measured": 2,
                "median_words": 1000,
                "min_words": 900,
                "max_words": 1100,
                "median_h2": 4,
                "share_tables": 0.0,
                "share_faq": 0.8,
                "median_images": 4,
                "median_ctas": 2,
                "common_h2_order": [],
                "pages": [],
            },
        )
        article = "# Title\n\n## Key takeaways\n- One\n\nShort body only.\n"
        findings = lead_gen_check.check_article(
            article,
            intent="informational",
            client_id=self.client_id,
            run_id=self.run_id,
        )
        rules = {f.rule for f in findings}
        self.assertTrue(
            {"images_below_benchmark", "layout_word_count", "layout_faq_expected"} & rules,
            msg=findings,
        )


if __name__ == "__main__":
    unittest.main()
