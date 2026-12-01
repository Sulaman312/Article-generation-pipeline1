"""UI metadata for article pipeline steps (order from ``pipeline_steps``)."""

from __future__ import annotations

from backend.pipeline_steps import ARTICLE_STEP_ORDER, REFRESH_STEP_ORDER, VALID_PIPELINE_IDS

_STEP_UI: dict[str, dict[str, str]] = {
    "topic_card": {
        "label": "Topic Card",
        "matrixLabel": "Plan & topic",
        "matrixCol": "TC",
    },
    "serp_research": {
        "label": "SERP Research",
        "matrixLabel": "Search landscape",
        "matrixCol": "SR",
    },
    "research": {
        "label": "SERP Analysis & Gaps",
        "matrixLabel": "Gap analysis",
        "matrixCol": "SA",
    },
    "source_research": {
        "label": "Source Research",
        "matrixLabel": "ATP · FAQ · cases · audit",
        "matrixCol": "SRC",
    },
    "assignment_brief": {
        "label": "Assignment Brief",
        "matrixLabel": "Editorial brief",
        "matrixCol": "BR",
    },
    "outline": {
        "label": "Outline",
        "matrixLabel": "Article outline",
        "matrixCol": "OL",
    },
    "draft": {
        "label": "Draft",
        "matrixLabel": "First draft + cluster",
        "matrixCol": "DR",
    },
    "layout_research": {
        "label": "Layout Research",
        "matrixLabel": "Page structure",
        "matrixCol": "LY",
    },
    "research_delta": {
        "label": "Research Delta",
        "matrixLabel": "Refresh gaps",
        "matrixCol": "RD",
    },
    "refresh_brief": {
        "label": "Refresh Brief",
        "matrixLabel": "Minimal edits",
        "matrixCol": "RB",
    },
    "refresh_apply": {
        "label": "Apply Edits",
        "matrixLabel": "Patch article",
        "matrixCol": "RA",
    },
    "fact_check": {
        "label": "Fact Check (web + editor)",
        "matrixLabel": "Review & accuracy",
        "matrixCol": "FC",
    },
    "meta_seo": {
        "label": "Meta Title & Description",
        "matrixLabel": "SEO meta tags",
        "matrixCol": "MS",
    },
    "final_output": {
        "label": "Final Output",
        "matrixLabel": "Ready to publish",
        "matrixCol": "FO",
    },
    "content_to_cms": {
        "label": "Content to CMS",
        "matrixLabel": "Send draft to CMS",
        "matrixCol": "CMS",
    },
}


def _steps_for_order(order: list[str]) -> list[dict[str, str | int]]:
    rows: list[dict[str, str | int]] = []
    for index, key in enumerate(order, start=1):
        ui = _STEP_UI.get(key)
        if not ui:
            raise KeyError(f"Missing UI metadata for pipeline step {key!r}")
        rows.append({"key": key, "index": index, **ui})
    return rows


def article_pipeline_steps() -> list[dict[str, str | int]]:
    """Return ordered step metadata for the article pipeline API + UI."""
    return _steps_for_order(ARTICLE_STEP_ORDER)


def refresh_pipeline_steps() -> list[dict[str, str | int]]:
    return _steps_for_order(REFRESH_STEP_ORDER)


def pipeline_steps_for(pipeline_id: str) -> list[dict[str, str | int]]:
    pid = (pipeline_id or "article").strip().lower()
    if pid == "refresh":
        return refresh_pipeline_steps()
    return article_pipeline_steps()


def known_pipeline_ids() -> list[str]:
    return sorted(VALID_PIPELINE_IDS)
