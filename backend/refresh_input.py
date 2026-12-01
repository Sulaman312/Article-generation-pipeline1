"""Refresh-run input sanitization and seed topic-card for SERP research."""

from __future__ import annotations

from typing import Any

from . import playbooks
from . import top_queries

# Label keys stored in manual_inputs (alongside article editorial labels).
REFRESH_LABELS = {
    "existing_article": "Existing Article",
    "existing_article_url": "Existing Article URL",
    "primary_keyword": "Primary Keyword",
    "top_queries": "Top Queries",
    "refresh_reason": "Refresh Reason",
    "seed_keyword": "Seed Keyword",  # alias accepted from form
}

_EXISTING_ARTICLE_MAX = 200_000
_TOP_QUERIES_MAX = 100_000
_DEFAULT_MAX = 4_000


def is_refresh_manual(manual: dict | None) -> bool:
    if not isinstance(manual, dict):
        return False
    if manual.get("Existing Article") or manual.get("existing_article"):
        return True
    return False


def existing_article_from_manual(manual: dict | None) -> str:
    if not isinstance(manual, dict):
        return ""
    return str(
        manual.get("Existing Article")
        or manual.get("existing_article")
        or ""
    ).strip()


def existing_url_from_manual(manual: dict | None) -> str:
    if not isinstance(manual, dict):
        return ""
    return str(
        manual.get("Existing Article URL")
        or manual.get("existing_article_url")
        or ""
    ).strip()


def primary_keyword_from_manual(manual: dict | None) -> str:
    if not isinstance(manual, dict):
        return ""
    return str(
        manual.get("Primary Keyword")
        or manual.get("primary_keyword")
        or manual.get("Seed Keyword")
        or manual.get("seed_keyword")
        or ""
    ).strip()


def refresh_reason_from_manual(manual: dict | None) -> str:
    if not isinstance(manual, dict):
        return ""
    return str(
        manual.get("Refresh Reason") or manual.get("refresh_reason") or ""
    ).strip()


def top_queries_raw_from_manual(manual: dict | None) -> str:
    if not isinstance(manual, dict):
        return ""
    return str(manual.get("Top Queries") or manual.get("top_queries") or "").strip()


def sanitize_refresh_fields(raw: dict | None) -> dict[str, str]:
    """Extract and clip refresh fields from a raw manual_inputs dict."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}

    def _get(*keys: str) -> str:
        for k in keys:
            if k in raw and raw[k] is not None:
                text = str(raw[k]).strip()
                if text:
                    return text
        return ""

    article = _get("existing_article", "Existing Article")
    if article:
        out["Existing Article"] = article[:_EXISTING_ARTICLE_MAX]

    url = _get("existing_article_url", "Existing Article URL")
    if url:
        # Reference only — never invent a fetch. Keep http(s); drop other schemes.
        clipped = url[:_DEFAULT_MAX]
        lower = clipped.lower()
        if lower.startswith(("http://", "https://")):
            out["Existing Article URL"] = clipped

    keyword = _get("primary_keyword", "Primary Keyword", "seed_keyword", "Seed Keyword")
    if keyword:
        out["Primary Keyword"] = keyword[:_DEFAULT_MAX]
        out["Seed Keyword"] = keyword[:_DEFAULT_MAX]

    queries = _get("top_queries", "Top Queries")
    if queries:
        out["Top Queries"] = queries[:_TOP_QUERIES_MAX]

    reason = _get("refresh_reason", "Refresh Reason")
    if reason:
        out["Refresh Reason"] = reason[:_DEFAULT_MAX]

    return out


def validate_refresh_manual(raw: dict | None) -> str | None:
    """Return an error detail string if refresh inputs are invalid, else None."""
    if not isinstance(raw, dict):
        return "Refresh runs require manual_inputs with existing_article"
    fields = sanitize_refresh_fields(raw)
    if not fields.get("Existing Article"):
        return "existing_article is required for refresh runs"
    keyword = fields.get("Primary Keyword") or fields.get("Seed Keyword")
    if not keyword:
        # Also accept topic / Topic as fallback title keyword
        topic = str(raw.get("topic") or raw.get("Topic") or "").strip()
        if not topic:
            return "primary_keyword (or seed_keyword / topic) is required for refresh runs"
    intent_raw = str(raw.get("intent") or raw.get("Intent") or "").strip()
    if intent_raw and playbooks.normalize_intent(intent_raw) is None:
        return (
            f"Invalid intent {intent_raw!r}. "
            f"Expected one of: {', '.join(playbooks.VALID_INTENTS)}"
        )
    return None


def merge_refresh_into_manual(raw: dict | None) -> dict[str, str] | None:
    """Sanitize article editorial fields + refresh fields into label-keyed manual_inputs."""
    from . import editorial_input

    base = editorial_input.sanitize_manual_inputs(raw) or {}
    refresh = sanitize_refresh_fields(raw)
    if not refresh and not base:
        return None
    merged = dict(base)
    merged.update(refresh)
    # Ensure seed keyword for playbook/registry helpers
    if "Primary Keyword" in merged and "Seed Keyword" not in merged:
        merged["Seed Keyword"] = merged["Primary Keyword"]
    if "Seed Keyword" in merged and "Primary Keyword" not in merged:
        merged["Primary Keyword"] = merged["Seed Keyword"]
    # Topic fallback for display
    if "Topic" not in merged:
        topic = ""
        if isinstance(raw, dict):
            topic = str(raw.get("topic") or "").strip()
        if not topic:
            topic = merged.get("Primary Keyword") or "Article refresh"
        merged["Topic"] = topic[:4000]
    return merged


def build_seed_topic_card(manual: dict | None) -> str:
    """Synthetic topic card so serp_research can run without a topic_card step."""
    keyword = primary_keyword_from_manual(manual) or "unknown keyword"
    intent = playbooks.intent_from_manual(manual)
    reason = refresh_reason_from_manual(manual)
    url = existing_url_from_manual(manual)
    article = existing_article_from_manual(manual)
    excerpt = article[:2500]
    if len(article) > 2500:
        excerpt = excerpt.rsplit("\n", 1)[0] + "\n[… excerpt truncated …]"

    lines = [
        "---TOPIC CARD START---",
        f"PRIMARY KEYWORD: {keyword}",
        f"INTENT: {intent}",
        "PIPELINE MODE: refresh (update existing published article — do not rewrite from scratch)",
    ]
    if reason:
        lines.append(f"REFRESH REASON: {reason}")
    if url:
        lines.append(f"EXISTING URL (reference only): {url}")
    lines.extend(
        [
            "NOTES: Re-measure the current SERP for this keyword. Focus on what top pages cover "
            "that an existing article may lack; do not invent rankings or traffic numbers.",
            "",
            "EXISTING ARTICLE EXCERPT:",
            excerpt,
            "---TOPIC CARD END---",
        ]
    )
    return "\n".join(lines) + "\n"


def top_queries_block_for_run(manual: dict | None) -> str:
    raw = top_queries_raw_from_manual(manual)
    _rows, block = top_queries.parse_and_format(raw)
    return block


def refresh_context_suffix(manual: dict | None) -> dict[str, Any]:
    """Structured refresh context for step unique suffixes / diagnostics."""
    rows = top_queries.parse_top_queries(top_queries_raw_from_manual(manual))
    return {
        "primary_keyword": primary_keyword_from_manual(manual),
        "refresh_reason": refresh_reason_from_manual(manual),
        "existing_article_url": existing_url_from_manual(manual),
        "top_queries_count": len(rows),
        "top_queries": [r.to_dict() for r in rows[:50]],
    }
