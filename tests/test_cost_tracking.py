"""Cost aggregation, budgets, research cache, step-hash skip, dry-run estimate."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import config, cost_tracking, research_cache


class PricingAndEstimateTests(unittest.TestCase):
    def test_prices_come_from_config_table_only(self):
        row = cost_tracking.price_row_for_model("anthropic/claude-sonnet-4.6")
        self.assertIn("input", row)
        self.assertEqual(
            row["input"],
            config.MODEL_PRICES_USD_PER_MTOK["claude-sonnet-4-6"]["input"],
        )

    def test_estimate_usd_uses_cached_rate(self):
        usd = cost_tracking.estimate_usd(
            model="claude-sonnet-4-6",
            input_tokens=1_000_000,
            output_tokens=0,
            cached_input_tokens=500_000,
        )
        row = config.MODEL_PRICES_USD_PER_MTOK["claude-sonnet-4-6"]
        expected = 0.5 * row["input"] + 0.5 * row["cached_input"]
        self.assertAlmostEqual(usd, expected, places=5)

    def test_dry_run_estimate_has_one_line(self):
        est = cost_tracking.estimate_run_cost(word_count=1900)
        self.assertGreater(est["estimated_usd"], 0)
        self.assertIn("Estimated cost", est["one_line"])
        self.assertTrue(any(s["step"] == "draft" for s in est["steps"]))


class CostAggregationTests(unittest.TestCase):
    def test_record_call_aggregates_per_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(config, "CLIENTS_DIR", root):
                client, run = "c1", "r1"
                (root / client / "runs" / run).mkdir(parents=True)
                cost_tracking.record_call(
                    client_id=client,
                    run_id=run,
                    step="draft",
                    provider="claude",
                    model="claude-sonnet-4-6",
                    kind="step",
                    input_tokens=1000,
                    output_tokens=500,
                    cached_input_tokens=200,
                )
                cost_tracking.record_call(
                    client_id=client,
                    run_id=run,
                    step="draft",
                    provider="claude",
                    model="claude-sonnet-4-6",
                    kind="repair",
                    input_tokens=200,
                    output_tokens=100,
                )
                cost_tracking.record_call(
                    client_id=client,
                    run_id=run,
                    step="serp_research",
                    provider="perplexity",
                    model="sonar",
                    kind="step",
                    input_tokens=800,
                    output_tokens=600,
                )
                doc = cost_tracking.load_cost(client, run)
                self.assertEqual(doc["steps"]["draft"]["calls"], 2)
                self.assertEqual(doc["steps"]["draft"]["repairs"], 1)
                self.assertEqual(doc["steps"]["serp_research"]["perplexity_calls"], 1)
                self.assertGreater(doc["totals"]["estimated_usd"], 0)
                self.assertIn("Cost:", cost_tracking.one_line_total(doc))
                path = cost_tracking.cost_path(client, run)
                self.assertTrue(path.is_file())
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertIn("cache_hit_rate_pct", raw["totals"])


class BudgetCapTests(unittest.TestCase):
    def test_repair_cap_raises_and_records_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(config, "CLIENTS_DIR", root), mock.patch.object(
                config, "MAX_REPAIR_CALLS_PER_RUN", 1
            ), mock.patch.object(config, "MAX_COST_PER_ARTICLE", 0):
                client, run = "c1", "r1"
                (root / client / "runs" / run).mkdir(parents=True)
                tokens = cost_tracking.bind_run(client, run, "final_output")
                try:
                    cost_tracking.record_call(
                        client_id=client,
                        run_id=run,
                        step="final_output",
                        provider="claude",
                        model="claude-sonnet-4-6",
                        kind="repair",
                        input_tokens=10,
                        output_tokens=10,
                    )
                    with self.assertRaises(cost_tracking.BudgetReachedError) as ctx:
                        cost_tracking.assert_can_call(kind="repair", label="section trim")
                    self.assertTrue(ctx.exception.skipped)
                    doc = cost_tracking.load_cost(client, run)
                    self.assertTrue(doc["budget"]["budget_reached"])
                    self.assertTrue(doc["budget"]["skipped"])
                finally:
                    cost_tracking.reset_bind(tokens)

    def test_usd_cap_blocks_further_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(config, "CLIENTS_DIR", root), mock.patch.object(
                config, "MAX_COST_PER_ARTICLE", 0.00001
            ):
                client, run = "c1", "r1"
                (root / client / "runs" / run).mkdir(parents=True)
                tokens = cost_tracking.bind_run(client, run, "draft")
                try:
                    cost_tracking.record_call(
                        client_id=client,
                        run_id=run,
                        step="draft",
                        provider="claude",
                        model="claude-sonnet-4-6",
                        kind="step",
                        input_tokens=100_000,
                        output_tokens=50_000,
                    )
                    with self.assertRaises(cost_tracking.BudgetReachedError):
                        cost_tracking.assert_can_call(kind="step", label="draft")
                finally:
                    cost_tracking.reset_bind(tokens)


class ResearchCacheTests(unittest.TestCase):
    def test_cache_reuse_by_key_and_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(config, "CLIENTS_DIR", root), mock.patch.object(
                config, "REUSE_RESEARCH_DAYS", 7
            ):
                research_cache.store_cached(
                    "batch cooking",
                    country="FR",
                    language="fr",
                    artifacts_map={"serp_research": "## SERP\n\nCached body.\n"},
                )
                hit = research_cache.get_cached(
                    "batch cooking", country="FR", language="fr"
                )
                self.assertIsNotNone(hit)
                self.assertIn("Cached body", hit["serp_research"])
                miss = research_cache.get_cached(
                    "batch cooking", country="US", language="fr"
                )
                self.assertIsNone(miss)
                # Expire via TTL=0 disable after store with days=0
                with mock.patch.object(config, "REUSE_RESEARCH_DAYS", 0):
                    self.assertIsNone(
                        research_cache.get_cached(
                            "batch cooking", country="FR", language="fr"
                        )
                    )

    def test_manual_invalidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(config, "CLIENTS_DIR", root), mock.patch.object(
                config, "REUSE_RESEARCH_DAYS", 7
            ):
                key = research_cache.store_cached(
                    "kw",
                    language="en",
                    artifacts_map={"serp_research": "x"},
                )
                self.assertEqual(research_cache.invalidate_research_cache(key=key), 1)
                self.assertIsNone(research_cache.get_cached("kw", language="en"))


class StepHashSkipTests(unittest.TestCase):
    def test_rerun_skips_unchanged_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client, run = "c1", "r1"
            run_dir = root / client / "runs" / run
            run_dir.mkdir(parents=True)
            (run_dir / "outline.md").write_text("# Outline\n", encoding="utf-8")
            (run_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "topic": "t",
                        "manual_inputs": {"Topic": "t", "Word Count": 1900},
                        "statuses": {"outline": "done"},
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(config, "CLIENTS_DIR", root), mock.patch.object(
                config, "SKIP_UNCHANGED_STEPS", True
            ):
                digest = cost_tracking.compute_step_input_hash(client, run, "outline")
                cost_tracking.save_step_hash(client, run, "outline", digest)
                skip, reason = cost_tracking.should_skip_unchanged_step(
                    client, run, "outline"
                )
                self.assertTrue(skip)
                self.assertIn("unchanged", reason)
                # Changing an upstream artifact forces recompute.
                (run_dir / "assignment_brief.md").write_text(
                    "brief changed\n", encoding="utf-8"
                )
                skip2, _ = cost_tracking.should_skip_unchanged_step(
                    client, run, "outline"
                )
                self.assertFalse(skip2)


class CacheHitAccountingTests(unittest.TestCase):
    def test_cache_hit_rate_in_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(config, "CLIENTS_DIR", root):
                client, run = "c1", "r1"
                (root / client / "runs" / run).mkdir(parents=True)
                cost_tracking.record_call(
                    client_id=client,
                    run_id=run,
                    step="meta_seo",
                    provider="claude",
                    model="claude-sonnet-4-6",
                    input_tokens=1000,
                    cached_input_tokens=400,
                    output_tokens=100,
                )
                doc = cost_tracking.load_cost(client, run)
                self.assertEqual(doc["totals"]["cache_hit_rate_pct"], 40.0)


if __name__ == "__main__":
    unittest.main()
