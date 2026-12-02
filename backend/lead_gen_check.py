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
        from . import cta_policy

        expect = cta_policy.configured_cta_count()
        cta_n = _cta_count_estimate(body)
        if cta_n < expect:
            if expect == 1:
                add(
                    "cta_offers",
                    "Playbook CTA plan expects one end-of-body CTA before the FAQ "
                    f"(offer: {pb.cta_plan.direct_offer} / optional lead magnet: "
                    f"{pb.cta_plan.soft_offer}); estimated CTA blocks={cta_n}.",
                )
            else:
                add(
                    "cta_offers",
                    f"Playbook CTA plan expects soft ({pb.cta_plan.soft_offer}) and "
                    f"direct ({pb.cta_plan.direct_offer}) offers; "
                    f"estimated CTA blocks={cta_n}.",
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
    bench_json: dict | None = None
    if client_id and run_id:
        try:
            from . import artifacts
            from . import layout_research as layout_mod

            bench_json = layout_mod.load_layout_benchmark(
                client_id=client_id, run_id=run_id
            )
            if not outline:
                try:
                    outline = artifacts.load_artifact(client_id, run_id, "outline")
                except FileNotFoundError:
                    outline = ""
            if not benchmark:
                if bench_json:
                    benchmark = layout_mod.layout_benchmark_as_text(bench_json)
                else:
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
        body,
        layout_benchmark=benchmark or None,
        outline_text=outline or None,
        layout_benchmark_json=bench_json,
    ):
        add(vf.rule, vf.message, severity=vf.severity)

    # Layout-benchmark advisories when aggregate JSON exists.
    if isinstance(bench_json, dict) and (bench_json.get("pages_measured") or 0) > 0:
        try:
            # Same body-only counter as hard gates / draft (FAQ + JSON-LD + HTML shells excluded).
            from . import editorial_input

            body_words = editorial_input.count_article_words(body)
            median_words = bench_json.get("median_words")
            if isinstance(median_words, int) and median_words > 0 and body_words > 0:
                lo = int(median_words * 0.6)
                hi = int(median_words * 1.6)
                if body_words < lo or body_words > hi:
                    add(
                        "layout_word_count",
                        f"Article ~{body_words} words vs competitor median_words={median_words} "
                        f"(soft band {lo}–{hi}; body only, FAQ excluded).",
                        severity="advisory",
                    )
            median_ctas = bench_json.get("median_ctas")
            if isinstance(median_ctas, int) and median_ctas >= 2:
                cta_n = _cta_count_estimate(body)
                if cta_n < max(1, median_ctas // 2):
                    add(
                        "layout_cta_density",
                        f"Estimated CTA blocks={cta_n}; competitor median_ctas={median_ctas}.",
                        severity="advisory",
                    )
            share_faq = bench_json.get("share_faq")
            if isinstance(share_faq, (int, float)) and share_faq >= 0.5:
                if not re.search(
                    r"(?im)^#{1,3}\s+.*(faq|frequently asked|questions?\s+fr)",
                    body or "",
                ):
                    add(
                        "layout_faq_expected",
                        f"Most measured competitors include FAQ (share_faq={share_faq}); "
                        "none detected in the article.",
                        severity="advisory",
                    )
        except Exception:
            logger.exception("layout_benchmark advisories failed (ignored)")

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
