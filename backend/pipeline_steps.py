"""Canonical article pipeline step order (shared across backend modules)."""

ARTICLE_STEP_ORDER = [
    "topic_card",
    "serp_research",
    "layout_research",
    "research",
    "source_research",
    "assignment_brief",
    "outline",
    "draft",
    "fact_check",
    "meta_seo",
    "final_output",
    "content_to_cms",
]

# Refresh: re-measure SERP/layout, delta, minimal edits, fact-check, final gates.
REFRESH_STEP_ORDER = [
    "serp_research",
    "layout_research",
    "research_delta",
    "refresh_brief",
    "refresh_apply",
    "fact_check",
    "final_output",
    "content_to_cms",
]

# Steps that run only when a user runs them (never in the automatic full-pipeline loop).
MANUAL_ONLY_STEPS = frozenset({"content_to_cms"})

VALID_PIPELINE_IDS = frozenset({"article", "refresh"})
