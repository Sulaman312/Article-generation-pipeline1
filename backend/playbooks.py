"""Search-intent playbooks for a single article pipeline.

One pipeline; three playbooks (informational / commercial / solution_page)
drive section plans, research questions, CTA offers and advisory checks.
Never invent facts — when proof is missing, say so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

VALID_INTENTS: tuple[str, ...] = (
    "informational",
    "commercial",
    "solution_page",
)
DEFAULT_INTENT = "informational"

# Free-text Search Intent fragments → playbook intent (legacy runs / paste).
_INTENT_ALIASES: dict[str, str] = {
    "informational": "informational",
    "information": "informational",
    "awareness": "informational",
    "how-to": "informational",
    "howto": "informational",
    "guide": "informational",
    "explainer": "informational",
    "commercial": "commercial",
    "consideration": "commercial",
    "comparison": "commercial",
    "investigat": "commercial",
    "solution_page": "solution_page",
    "solution-page": "solution_page",
    "solution page": "solution_page",
    "solution": "solution_page",
    "transactional": "solution_page",
    "decision": "solution_page",
    "landing": "solution_page",
}


@dataclass(frozen=True)
class SectionTemplate:
    name: str
    format: str  # prose | table | checklist | steps | faq
    purpose: str


@dataclass(frozen=True)
class CtaPlan:
    soft_offer: str  # CTA 1
    direct_offer: str  # CTA 2


@dataclass(frozen=True)
class PlaybookChecks:
    """Which advisory lead_gen_check rules apply for this intent."""

    rules: tuple[str, ...]
    thresholds: Mapping[str, Any]


@dataclass(frozen=True)
class Playbook:
    intent: str
    section_plan: tuple[SectionTemplate, ...]
    research_questions: tuple[str, ...]
    cta_plan: CtaPlan
    tone: str
    checks: PlaybookChecks


_PLAYBOOKS: dict[str, Playbook] = {
    "informational": Playbook(
        intent="informational",
        section_plan=(
            SectionTemplate(
                "Definition",
                "prose",
                "Define the topic in plain language without inventing jargon or stats.",
            ),
            SectionTemplate(
                "How it works",
                "steps",
                "Explain the mechanism or process using verified research only.",
            ),
            SectionTemplate(
                "Examples",
                "prose",
                "Concrete examples from approved research; label hypotheticals clearly.",
            ),
            SectionTemplate(
                "FAQ",
                "faq",
                "Answer approved PAA/FAQ bank questions; never invent a parallel set.",
            ),
        ),
        research_questions=(
            "What is the clearest accurate definition supported by sources?",
            "Which process or mechanism steps are verified (vs speculative)?",
            "Which real examples or case references are approved for use?",
            "Which reader questions appear in PAA/SERP and are approved in the audit?",
        ),
        cta_plan=CtaPlan(
            soft_offer="checklist or template download",
            direct_offer="newsletter signup or product demo",
        ),
        tone="Teach and stay neutral. Prefer clarity over persuasion.",
        checks=PlaybookChecks(
            rules=("definition_block", "soft_cta_offer", "direct_cta_offer"),
            thresholds={"min_definition_hits": 1},
        ),
    ),
    "commercial": Playbook(
        intent="commercial",
        section_plan=(
            SectionTemplate(
                "Comparison table",
                "table",
                "Side-by-side features / pricing models from verified sources only.",
            ),
            SectionTemplate(
                "Selection criteria",
                "checklist",
                "Decision criteria the reader should apply; no invented scores.",
            ),
            SectionTemplate(
                "Use cases",
                "prose",
                "When each option fits; flag unknown fit as needs human review.",
            ),
            SectionTemplate(
                "FAQ",
                "faq",
                "Objection and comparison FAQs from the approved bank.",
            ),
        ),
        research_questions=(
            "Which competitor or option features are documented with sources?",
            "What pricing models are publicly stated (and which are unknown)?",
            "What trade-offs do reliable sources actually mention?",
            "Which selection criteria can be justified without inventing rankings?",
        ),
        cta_plan=CtaPlan(
            soft_offer="comparison sheet or sample output",
            direct_offer="product demo",
        ),
        tone="Fair evaluation. Present trade-offs honestly; do not crown a winner without proof.",
        checks=PlaybookChecks(
            rules=(
                "comparison_table",
                "selection_criteria",
                "soft_cta_offer",
                "direct_cta_offer",
            ),
            thresholds={"min_table_rows": 2},
        ),
    ),
    "solution_page": Playbook(
        intent="solution_page",
        section_plan=(
            SectionTemplate(
                "Problem",
                "prose",
                "State the reader problem with evidence from research, not invented pain.",
            ),
            SectionTemplate(
                "Solution",
                "prose",
                "Describe the offered approach without unverified claims.",
            ),
            SectionTemplate(
                "How it works",
                "steps",
                "Outcome-led steps; mark unknown timeline or capacity as unknown.",
            ),
            SectionTemplate(
                "Proof",
                "prose",
                "Only audit-approved case study / cited proof; otherwise say proof is missing.",
            ),
            SectionTemplate(
                "Pricing or timeline",
                "prose",
                "State published pricing or delivery timeline; if unknown, say so explicitly.",
            ),
            SectionTemplate(
                "FAQ",
                "faq",
                "Objections, compliance, outcomes — from approved FAQ bank only.",
            ),
        ),
        research_questions=(
            "Which objections and compliance constraints appear in SERP/PAA with sources?",
            "What outcomes are documented (vs marketing claims without proof)?",
            "What timeline or pricing figures are publicly verifiable?",
            "Which proof points are APPROVED in the research audit?",
        ),
        cta_plan=CtaPlan(
            soft_offer="sample output or ROI estimate (only with cited inputs)",
            direct_offer="demo or quote request (single end-of-body CTA before FAQ; optional lead magnet)",
        ),
        tone="Direct and outcome-led. Lead with results the reader can verify.",
        checks=PlaybookChecks(
            rules=(
                "pricing_or_timeline",
                "form_or_landing_cta",
                "soft_cta_offer",
                "direct_cta_offer",
            ),
            thresholds={"require_pricing_or_timeline": True},
        ),
    ),
}


def normalize_intent(raw: str | None) -> str | None:
    """Return a valid intent string, or None if blank / unrecognized."""
    key = (raw or "").strip().lower().replace("_", " ").replace("-", " ")
    if not key:
        return None
    compact = key.replace(" ", "_")
    if compact in VALID_INTENTS:
        return compact
    if key in VALID_INTENTS:
        return key
    for fragment, intent in _INTENT_ALIASES.items():
        if fragment in key or fragment in compact:
            return intent
    return None


def coerce_intent(raw: str | None, *, default: str = DEFAULT_INTENT) -> str:
    """Always return a valid playbook intent (legacy-safe default)."""
    resolved = normalize_intent(raw)
    if resolved:
        return resolved
    fallback = normalize_intent(default) or DEFAULT_INTENT
    return fallback


def intent_from_manual(manual: Mapping[str, Any] | None) -> str:
    """Resolve playbook intent from run ``manual_inputs`` (backward compatible)."""
    if not isinstance(manual, dict):
        return DEFAULT_INTENT
    for key in (
        "Intent",
        "intent",
        "Search Intent",
        "search_intent",
    ):
        val = manual.get(key)
        if val is None:
            continue
        resolved = normalize_intent(str(val))
        if resolved:
            return resolved
    return DEFAULT_INTENT


def intent_from_manifest(manifest: Mapping[str, Any] | None) -> str:
    if not isinstance(manifest, dict):
        return DEFAULT_INTENT
    manual = manifest.get("manual_inputs")
    return intent_from_manual(manual if isinstance(manual, dict) else None)


def get_playbook(intent: str | None = None) -> Playbook:
    key = coerce_intent(intent)
    return _PLAYBOOKS[key]


def ensure_manual_intent(
    manual: dict[str, str] | None,
    *,
    default: str = DEFAULT_INTENT,
) -> dict[str, str]:
    """Return a copy of manual inputs with a normalized ``Intent`` label set."""
    out: dict[str, str] = dict(manual or {})
    current = intent_from_manual(out)
    out["Intent"] = coerce_intent(current, default=default)
    # Drop free-text Search Intent when it only duplicated the enum (keeps display clean).
    legacy = (out.get("Search Intent") or "").strip()
    if legacy and normalize_intent(legacy) == out["Intent"] and legacy.lower() in {
        *VALID_INTENTS,
        "informational",
        "commercial",
        "solution_page",
        "solution-page",
        "solution page",
    }:
        out.pop("Search Intent", None)
    return out


def format_playbook_block(playbook: Playbook | None = None, *, intent: str | None = None) -> str:
    """Stable delimited PLAYBOOK block for prompt injection (cache-friendly)."""
    pb = playbook or get_playbook(intent)
    lines: list[str] = [
        f"=== PLAYBOOK (intent={pb.intent}) ===",
        "Follow this playbook for structure, research focus, tone, and CTA offers.",
        "Do not invent facts, statistics, case studies, or sources. If proof is missing, say so.",
        "Hard rule: exactly 1 CTA at the end of the body, immediately before the FAQ "
        "(none in the opening, mid-article, or after the FAQ). Set CTA_COUNT=2 only to "
        "restore the legacy soft+direct pair.",
        "",
        "SECTION PLAN (ordered):",
    ]
    for i, section in enumerate(pb.section_plan, start=1):
        lines.append(
            f"{i}. {section.name} [{section.format}] — {section.purpose}"
        )
    lines.append("")
    lines.append("RESEARCH QUESTIONS (answer from verified research only):")
    for q in pb.research_questions:
        lines.append(f"- {q}")
    lines.append("")
    lines.append(
        "CTA PLAN (exactly 1 CTA before the FAQ; lead magnet optional as that single offer):"
    )
    lines.append(f"- Primary offer: {pb.cta_plan.direct_offer}")
    lines.append(
        f"- Optional lead-magnet framing (same single CTA): {pb.cta_plan.soft_offer}"
    )
    lines.append("")
    lines.append(f"TONE: {pb.tone}")
    lines.append(
        "CHECKS (advisory lead-gen): "
        + ", ".join(pb.checks.rules)
    )
    lines.append("=== END PLAYBOOK ===")
    return "\n".join(lines).strip() + "\n"


def format_playbook_block_for_run(client_id: str, run_id: str) -> str:
    """Load intent from the run manifest and format the playbook block."""
    from . import artifacts

    manifest = artifacts.read_run_manifest(client_id, run_id) or {}
    intent = intent_from_manifest(manifest)
    return format_playbook_block(intent=intent)


__all__ = [
    "DEFAULT_INTENT",
    "VALID_INTENTS",
    "CtaPlan",
    "Playbook",
    "PlaybookChecks",
    "SectionTemplate",
    "coerce_intent",
    "ensure_manual_intent",
    "format_playbook_block",
    "format_playbook_block_for_run",
    "get_playbook",
    "intent_from_manual",
    "intent_from_manifest",
    "normalize_intent",
]
