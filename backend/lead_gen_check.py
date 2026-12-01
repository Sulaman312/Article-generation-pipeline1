"""Advisory lead-generation checks (never block a pipeline run).

``check_article`` inspects the publishable article against the active playbook
intent and original-asset usage. Findings are informational for editors;
callers must not raise on them.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping

from . import original_assets
from . import playbooks

logger = logging.getLogger(__name__)

_DEF_RE = re.compile(
    r"(?i)\b(definition|defined as|means that|refers to|qu['’]est-ce que|"
    r"d[ée]finition|d[ée]signe|signifie)\b"
)
_TABLE_RE = re.compile(r"(?m)^\|.+\|\s*$")
_CRITERIA_RE = re.compile(
    r"(?i)\b(selection criteria|decision criteria|how to choose|"
    r"crit[èe]res? de (?:s[ée]lection|choix)|comment choisir)\b"
)
_PRICING_TIMELINE_RE = re.compile(
    r"(?i)\b(pric(?:e|ing)|cost|fee|timeline|delivery|turnaround|"
    r"tarif|prix|co[uû]t|d[ée]lai|planning|roadmap)\b"
)
_FORM_LANDING_RE = re.compile(
    r"(?i)\b(request a (?:demo|quote)|book a (?:demo|call)|get a quote|"
    r"contact (?:us|form)|landing page|demander (?:une )?d[ée]mo|"
    r"demander un devis|prendre rendez-vous|formulaire)\b"
)
_CTA_MARKERS = re.compile(
    r"(?i)(\*\*[^*]+\*\*.*\n+.+\n+\[.+\]\(.+\))|(cta-|class=\"[^\"]*cta)"
)


@dataclass(frozen=True)
class LeadGenFinding:
    rule: str
    severity: str  # advisory | warn
    message: str
    intent: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _has_markdown_table(text: str, *, min_rows: int = 2) -> bool:
    rows = [ln for ln in (text or "").splitlines() if _TABLE_RE.match(ln.strip())]
    dataish = [
        r
        for r in rows
        if not re.match(r"^\|\s*:?-{3,}", r.strip())
    ]
    return len(dataish) >= max(1, min_rows)


def _cta_count_estimate(text: str) -> int:
    blocks = re.findall(
        r"(?im)^(?:\*\*[^*\n]+\*\*\s*\n+[^\n]+\n+\[[^\]]+\]\([^)]+\))",
        text or "",
    )
    if blocks:
        return len(blocks)
    return len(_CTA_MARKERS.findall(text or ""))


def check_article(
    text: str,
    *,
    intent: str | None = None,
    playbook: playbooks.Playbook | None = None,
    manual: Mapping[str, Any] | None = None,
    original_assets_text: str | None = None,
    client_id: str | None = None,
    run_id: str | None = None,
    layout_benchmark: str | None = None,
    outline_text: str | None = None,
) -> list[LeadGenFinding]:
    """Return advisory findings for the article vs playbook intent + original assets.

    Never raises for content issues. Safe to call on empty text.
    """
    pb = playbook or playbooks.get_playbook(
        intent or playbooks.intent_from_manual(manual)
    )
    body = text or ""
    findings: list[LeadGenFinding] = []
    rules = set(pb.checks.rules)
    thresholds = dict(pb.checks.thresholds or {})

    def add(rule: str, message: str, *, severity: str = "advisory") -> None:
        findings.append(
            LeadGenFinding(
                rule=rule,
                severity=severity,
                message=message,
                intent=pb.intent,
            )
        )

    if "definition_block" in rules:
        need = int(thresholds.get("min_definition_hits") or 1)
        hits = len(_DEF_RE.findall(body))
        if hits < need:
            add(
                "definition_block",
                "Informational playbook expects a clear definition block; none detected.",
            )

    if "comparison_table" in rules:
        min_rows = int(thresholds.get("min_table_rows") or 2)
        if not _has_markdown_table(body, min_rows=min_rows):
            add(
                "comparison_table",
                "Commercial playbook expects a comparison table with sourced rows.",
            )

    if "selection_criteria" in rules:
        if not _CRITERIA_RE.search(body):
            add(
                "selection_criteria",
                "Commercial playbook expects an explicit selection-criteria section.",
            )

    if "pricing_or_timeline" in rules and thresholds.get(
        "require_pricing_or_timeline", True
    ):
        if not _PRICING_TIMELINE_RE.search(body):
            add(
                "pricing_or_timeline",
                "Solution-page playbook expects a pricing or timeline mention "
                "(or an explicit statement that pricing/timeline is unknown).",
            )

    if "form_or_landing_cta" in rules:
        if not _FORM_LANDING_RE.search(body):
            add(
                "form_or_landing_cta",
                "Solution-page playbook expects a form / demo / quote / landing CTA.",
            )

    if "soft_cta_offer" in rules or "direct_cta_offer" in rules:
        cta_n = _cta_count_estimate(body)
        if cta_n < 2:
            add(
                "cta_offers",
                f"Playbook CTA plan expects soft ({pb.cta_plan.soft_offer}) and "
                f"direct ({pb.cta_plan.direct_offer}) offers; estimated CTA blocks={cta_n}.",
            )

    # Original-value check (always on; severity warn). Never blocks the run.
    assets = (original_assets_text or "").strip()
    if not assets:
        assets = original_assets.combined_assets_text(
            manual=manual, client_id=client_id
        )
    if not assets or original_assets.is_empty_or_placeholder(assets):
        add(
            "no_original_value",
            "No original assets provided (per-article field and proof_library.md "
            "are empty). Article risks commodity SERP restatement.",
            severity="warn",
        )
    elif not original_assets.assets_reflected_in_body(assets, body):
        add(
            "no_original_value",
            "Original assets were provided, but none of their distinctive numbers "
            "or proper nouns appear in the article body.",
            severity="warn",
        )

    # Visual / alt advisory (placeholders only — never fetch images).
    from . import visual_plan

    benchmark = (layout_benchmark or "").strip()
    outline = (outline_text or "").strip()
    if client_id and run_id and (not benchmark or not outline):
        try:
            from . import artifacts

            if not outline:
                try:
                    outline = artifacts.load_artifact(client_id, run_id, "outline")
                except FileNotFoundError:
                    outline = ""
            if not benchmark:
                parts = []
                for name in ("layout_research", "research", "serp_research"):
                    try:
                        parts.append(artifacts.load_artifact(client_id, run_id, name))
                    except FileNotFoundError:
                        continue
                benchmark = "\n\n".join(p for p in parts if (p or "").strip())
        except Exception:
            logger.exception("visual benchmark load failed (ignored)")

    for vf in visual_plan.check_visuals(
        body, layout_benchmark=benchmark or None, outline_text=outline or None
    ):
        add(vf.rule, vf.message, severity=vf.severity)

    return findings


def check_article_safe(
    text: str,
    *,
    intent: str | None = None,
    playbook: playbooks.Playbook | None = None,
    manual: Mapping[str, Any] | None = None,
    original_assets_text: str | None = None,
    client_id: str | None = None,
    run_id: str | None = None,
    layout_benchmark: str | None = None,
    outline_text: str | None = None,
) -> list[LeadGenFinding]:
    """Best-effort wrapper: never raises."""
    try:
        return check_article(
            text,
            intent=intent,
            playbook=playbook,
            manual=manual,
            original_assets_text=original_assets_text,
            client_id=client_id,
            run_id=run_id,
            layout_benchmark=layout_benchmark,
            outline_text=outline_text,
        )
    except Exception:
        logger.exception("lead_gen_check failed (advisory; ignored)")
        return []


__all__ = [
    "LeadGenFinding",
    "check_article",
    "check_article_safe",
]
