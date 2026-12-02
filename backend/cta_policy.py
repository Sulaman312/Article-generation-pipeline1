"""CTA copy resolution and quality checks.

Single-CTA mode (``CTA_COUNT=1``, default) uses one end-of-body CTA. Copy
precedence for that primary CTA:
1. Assignment brief ``CTA PLACEMENT`` block
2. Intent playbook offer
3. ``lead_gen.md`` (workspace) when filled
4. ``cta_guidelines.md`` examples
5. Hardcoded language fallback

Two-CTA mode (``CTA_COUNT=2``) keeps soft (mid) + direct (end) with
lead_gen → playbook → brief → guidelines → hardcoded per slot.

Detection of model-written CTAs lives in ``cta_html`` (href variants).
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from typing import Any

logger = logging.getLogger(__name__)

LEAD_GEN_FILENAME = "lead_gen.md"
LEAD_GEN_EMPTY_MSG = "lead_gen.md not filled: CTAs use fallback copy"

_GENERIC_BUTTONS = frozenset(
    {
        "contact us",
        "talk to our team",
        "learn more",
        "click here",
        "read more",
        "nous contacter",
        "en savoir plus",
        "parler à l'équipe",
        "parler a l'equipe",
    }
)

_CTA_PLACEMENT_RE = re.compile(
    r"(?is)CTA\s+PLACEMENT\s*:\s*(.+?)(?=\n[A-Z][A-Z0-9 &/]{2,}:\s|\n---|\Z)"
)


@dataclass(frozen=True)
class CtaCopy:
    headline: str
    body: str
    button: str

    def as_markdown(self, href: str) -> str:
        return f"**{self.headline}**\n\n{self.body}\n\n[{self.button}]({href})\n"

    def fingerprint(self) -> tuple[str, str, str]:
        return (
            _norm_text(self.headline),
            _norm_text(self.body),
            _norm_text(self.button),
        )

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class CtaFillPlan:
    soft: CtaCopy
    direct: CtaCopy
    lead_gen_empty: bool = False
    used_hardcoded_fallback: bool = False
    sources: dict[str, str] | None = None

    def slot_copy(self, slot_kind: str) -> CtaCopy:
        return self.soft if slot_kind == "soft" else self.direct


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _is_placeholder_text(text: str | None) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    low = raw.lower()
    # Built-in workspace stub (see lead_gen_placeholder).
    if "headline for soft offer" in low and "headline for direct offer" in low:
        return True
    if "when empty, the pipeline uses playbook" in low:
        return True
    if len(raw) < 40 and ("todo" in low or "placeholder" in low or "tbd" in low):
        return True
    # Default stub headings only.
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    contentish = [
        ln
        for ln in lines
        if not ln.startswith("#")
        and not ln.startswith("---")
        and "paste" not in ln.lower()
        and "optional" not in ln.lower()
    ]
    if not contentish:
        return True
    joined = " ".join(contentish).lower()
    if joined in {"soft cta", "direct cta", "soft:", "direct:"}:
        return True
    # Still only instructional / label lines — no real offer copy.
    if all(
        any(
            tok in ln.lower()
            for tok in (
                "soft button",
                "direct button",
                "one sentence",
                "headline for",
                "when empty",
                "optional soft",
            )
        )
        for ln in contentish
    ):
        return True
    return False


def lead_gen_placeholder() -> str:
    return (
        "# Lead-gen CTA copy\n\n"
        "Optional soft and direct CTA triples for this workspace. "
        "When empty, the pipeline uses playbook / brief / cta_guidelines / hardcoded fallbacks.\n\n"
        "## Soft CTA\n\n"
        "**Headline for soft offer**\n\n"
        "One sentence describing the soft offer (checklist, template, sample).\n\n"
        "[Soft button label](/contact)\n\n"
        "## Direct CTA\n\n"
        "**Headline for direct offer**\n\n"
        "One sentence inviting a demo, quote, or conversation.\n\n"
        "[Direct button label](/contact)\n"
    )


def read_lead_gen_md(client_id: str) -> str:
    try:
        from . import artifacts

        return artifacts.read_context_file(client_id, LEAD_GEN_FILENAME) or ""
    except Exception:
        logger.exception("read lead_gen.md failed")
        return ""


def lead_gen_is_empty(client_id: str) -> bool:
    return _is_placeholder_text(read_lead_gen_md(client_id))


# Hardcoded last-resort triples — soft and direct MUST differ.
_HARDCODED: dict[str, dict[str, CtaCopy]] = {
    "en": {
        "soft": CtaCopy(
            "Want a practical checklist for this?",
            "Download a short checklist your team can apply on the next project without rewriting your process.",
            "Get the checklist",
        ),
        "direct": CtaCopy(
            "Ready to talk through your situation?",
            "Book a short call with our team and leave with a clear next step tailored to your stack.",
            "Book a call",
        ),
    },
    "fr": {
        "soft": CtaCopy(
            "Besoin d'une checklist concrète ?",
            "Téléchargez une checklist courte que votre équipe peut appliquer dès le prochain projet.",
            "Obtenir la checklist",
        ),
        "direct": CtaCopy(
            "Prêt à parler de votre situation ?",
            "Réservez un échange court avec notre équipe et repartez avec une prochaine étape claire.",
            "Réserver un appel",
        ),
    },
}


def _parse_cta_triple_block(block: str) -> CtaCopy | None:
    """Parse ``**Headline**\\n\\nbody\\n\\n[Button](href)`` from a section."""
    from . import cta_html

    found = cta_html.find_markdown_ctas(block, cta_href=None)
    # find_markdown_ctas without preferred still requires CTA-like href.
    # Also accept any link for lead_gen / brief parsing.
    if found:
        c = found[0]
        return CtaCopy(headline=c.headline, body=c.body, button=c.button)

    bold = re.search(r"(?m)^\*\*(?P<head>[^*][^\n*]*)\*\*\s*$", block or "")
    link = re.search(
        r"(?m)^\[(?P<label>[^\]]{1,120})\]\((?P<href>[^)\s]+)\)\s*$", block or ""
    )
    if not bold or not link:
        return None
    head_end = bold.end()
    link_start = link.start()
    body = (block[head_end:link_start] or "").strip()
    body = re.sub(r"\s+", " ", body)
    if not body:
        return None
    return CtaCopy(
        headline=bold.group("head").strip(),
        body=body,
        button=link.group("label").strip(),
    )


def parse_lead_gen_copy(text: str) -> tuple[CtaCopy | None, CtaCopy | None]:
    if _is_placeholder_text(text):
        return None, None
    soft = direct = None
    soft_m = re.search(
        r"(?is)##\s*Soft\s*CTA\s*\n+(?P<body>.*?)(?=\n##\s|\Z)", text or ""
    )
    direct_m = re.search(
        r"(?is)##\s*Direct\s*CTA\s*\n+(?P<body>.*?)(?=\n##\s|\Z)", text or ""
    )
    if soft_m:
        soft = _parse_cta_triple_block(soft_m.group("body"))
    if direct_m:
        direct = _parse_cta_triple_block(direct_m.group("body"))
    return soft, direct


def _brief_offers(brief: str) -> tuple[str | None, str | None]:
    m = _CTA_PLACEMENT_RE.search(brief or "")
    if not m:
        return None, None
    block = m.group(1).strip()
    soft_offer = direct_offer = None
    sm = re.search(
        r"(?i)(?:CTA\s*1|soft(?:\s+offer)?)\s*[:\-–]\s*(.+?)(?:\.|;|\n|$)", block
    )
    dm = re.search(
        r"(?i)(?:CTA\s*2|direct(?:\s+offer)?)\s*[:\-–]\s*(.+?)(?:\.|;|\n|$)", block
    )
    if sm:
        soft_offer = sm.group(1).strip().strip("`\"'")
    if dm:
        direct_offer = dm.group(1).strip().strip("`\"'")
    return soft_offer, direct_offer


def parse_brief_cta_copies(brief: str, *, lang: str = "en") -> tuple[CtaCopy | None, CtaCopy | None]:
    m = _CTA_PLACEMENT_RE.search(brief or "")
    if not m:
        return None, None
    block = m.group(1).strip()
    triples = re.findall(
        r"\*\*([^*]+)\*\*\s*\n+([^\n\[][^\n]*)\s*\n+\[([^\]]+)\]\([^)]+\)",
        block,
    )
    soft = direct = None
    if len(triples) >= 1:
        soft = CtaCopy(triples[0][0].strip(), triples[0][1].strip(), triples[0][2].strip())
    if len(triples) >= 2:
        direct = CtaCopy(triples[1][0].strip(), triples[1][1].strip(), triples[1][2].strip())
    if soft and direct:
        return soft, direct
    soft_offer, direct_offer = _brief_offers(brief)
    if soft_offer and not soft:
        soft = copy_from_offer(soft_offer, kind="soft", lang=lang)
    if direct_offer and not direct:
        direct = copy_from_offer(direct_offer, kind="direct", lang=lang)
    return soft, direct


def copy_from_offer(offer: str, *, kind: str, lang: str = "en") -> CtaCopy:
    """Expand a short playbook/brief offer into a CTA triple."""
    offer = re.sub(r"\s+", " ", (offer or "").strip())
    offer = re.sub(r"\s*\(.*?\)\s*", " ", offer).strip(" .;")
    if not offer:
        return _HARDCODED.get(lang, _HARDCODED["en"])[kind]
    lang_key = "fr" if (lang or "").lower().startswith("fr") else "en"
    if lang_key == "fr":
        if kind == "soft":
            return CtaCopy(
                f"Envie de {offer} ?",
                f"Accédez à {offer} pour avancer sans tout reconstruire vous-même.",
                "Obtenir l'offre",
            )
        return CtaCopy(
            f"Prêt pour {offer} ?",
            f"Parlons de {offer} : vous repartez avec une prochaine étape claire.",
            "Demander un échange",
        )
    if kind == "soft":
        return CtaCopy(
            f"Want {offer}?",
            f"Get {offer} so your team can move forward without rebuilding everything from scratch.",
            "Get the resource",
        )
    return CtaCopy(
        f"Ready for {offer}?",
        f"Talk with our team about {offer} and leave with a clear next step.",
        "Talk with us",
    )


def parse_guidelines_examples(cta_text: str, *, lang: str = "en") -> tuple[CtaCopy | None, CtaCopy | None]:
    """Build soft/direct from cta_guidelines recommended phrases / labeled sections."""
    text = cta_text or ""
    soft = direct = None
    soft_sec = re.search(
        r"(?is)##\s*Soft(?:\s+CTA)?\s*\n+(?P<body>.*?)(?=\n##\s|\Z)", text
    )
    direct_sec = re.search(
        r"(?is)##\s*Direct(?:\s+CTA)?\s*\n+(?P<body>.*?)(?=\n##\s|\Z)", text
    )
    if soft_sec:
        soft = _parse_cta_triple_block(soft_sec.group("body"))
    if direct_sec:
        direct = _parse_cta_triple_block(direct_sec.group("body"))

    phrases: list[str] = []
    if "✅ Recommended Phrases" in text:
        ex_section = text.split("✅ Recommended Phrases", 1)[1]
        ex_section = ex_section.split("❌ Phrases to Avoid", 1)[0]
        phrases = re.findall(r'"([^"]+)"', ex_section)[:6]
    if not phrases:
        phrases = re.findall(
            r"(?im)^[-*]\s+[\"“]?([^\"”\n]{3,60})[\"”]?\s*$", text
        )[:6]

    base_soft = soft or _HARDCODED.get(lang, _HARDCODED["en"])["soft"]
    base_direct = direct or _HARDCODED.get(lang, _HARDCODED["en"])["direct"]
    if phrases:
        soft = CtaCopy(base_soft.headline, base_soft.body, phrases[0].rstrip("."))
        btn2 = phrases[1].rstrip(".") if len(phrases) > 1 else base_direct.button
        if _norm_text(btn2) == _norm_text(soft.button):
            btn2 = base_direct.button
        direct = CtaCopy(base_direct.headline, base_direct.body, btn2)
    return soft, direct


def resolve_cta_fill_plan(
    *,
    client_id: str = "",
    run_id: str = "",
    lang: str = "en",
    intent: str | None = None,
    brief_text: str = "",
    cta_guidelines_text: str = "",
) -> CtaFillPlan:
    """Resolve distinct soft + direct copy.

    Precedence (first concrete win per slot): ``lead_gen.md`` → playbook offers →
    brief CTA PLACEMENT → ``cta_guidelines.md`` examples → hardcoded fallbacks.
    Soft and direct always differ in headline, body, and button.
    """
    lang_key = "fr" if (lang or "").lower().startswith("fr") else "en"
    sources: dict[str, str] = {}
    lead_text = read_lead_gen_md(client_id) if client_id else ""
    lead_empty = _is_placeholder_text(lead_text)

    soft: CtaCopy | None = None
    direct: CtaCopy | None = None

    def _take(kind: str, copy: CtaCopy | None, source: str) -> None:
        nonlocal soft, direct
        if copy is None:
            return
        if kind == "soft" and soft is None:
            soft = copy
            sources["soft"] = source
        elif kind == "direct" and direct is None:
            direct = copy
            sources["direct"] = source

    if not lead_empty:
        lg_s, lg_d = parse_lead_gen_copy(lead_text)
        _take("soft", lg_s, "lead_gen.md")
        _take("direct", lg_d, "lead_gen.md")

    # Playbook offers
    try:
        from . import playbooks

        resolved_intent = intent
        if client_id and run_id and not resolved_intent:
            from . import artifacts

            manifest = artifacts.read_run_manifest(client_id, run_id) or {}
            resolved_intent = playbooks.intent_from_manifest(manifest)
        pb = playbooks.get_playbook(resolved_intent)
        if pb.cta_plan.soft_offer:
            _take(
                "soft",
                copy_from_offer(pb.cta_plan.soft_offer, kind="soft", lang=lang_key),
                "playbook",
            )
        if pb.cta_plan.direct_offer:
            _take(
                "direct",
                copy_from_offer(pb.cta_plan.direct_offer, kind="direct", lang=lang_key),
                "playbook",
            )
    except Exception:
        logger.exception("playbook CTA copy failed")

    if not brief_text and client_id and run_id:
        try:
            from . import artifacts

            brief_text = artifacts.load_artifact(client_id, run_id, "assignment_brief")
        except Exception:
            brief_text = ""
    b_soft, b_direct = parse_brief_cta_copies(brief_text, lang=lang_key)
    # Brief can refine when it supplies full triples (prefer over offer expansion).
    if b_soft and sources.get("soft") == "playbook":
        soft = b_soft
        sources["soft"] = "brief"
    else:
        _take("soft", b_soft, "brief")
    if b_direct and sources.get("direct") == "playbook":
        direct = b_direct
        sources["direct"] = "brief"
    else:
        _take("direct", b_direct, "brief")

    if not cta_guidelines_text and client_id:
        try:
            from . import artifacts

            cta_guidelines_text = (
                artifacts.read_context_file(client_id, "cta_guidelines.md") or ""
            )
        except Exception:
            cta_guidelines_text = ""
    g_soft, g_direct = parse_guidelines_examples(cta_guidelines_text, lang=lang_key)
    # Guidelines fill gaps, or upgrade playbook offer-expansions to richer guideline triples.
    if g_soft:
        if soft is None or sources.get("soft") == "playbook":
            soft = g_soft
            sources["soft"] = "cta_guidelines.md"
        elif sources.get("soft") == "brief":
            soft = CtaCopy(soft.headline, soft.body, g_soft.button)
            sources["soft_button"] = "cta_guidelines.md"
    if g_direct:
        if direct is None or sources.get("direct") == "playbook":
            direct = g_direct
            sources["direct"] = "cta_guidelines.md"
        elif sources.get("direct") == "brief":
            direct = CtaCopy(direct.headline, direct.body, g_direct.button)
            sources["direct_button"] = "cta_guidelines.md"

    used_hardcoded = False
    hard = _HARDCODED[lang_key]
    if soft is None:
        soft = hard["soft"]
        sources["soft"] = "hardcoded"
        used_hardcoded = True
    if direct is None:
        direct = hard["direct"]
        sources["direct"] = "hardcoded"
        used_hardcoded = True

    if soft.fingerprint() == direct.fingerprint():
        direct = hard["direct"]
        if soft.fingerprint() == direct.fingerprint():
            direct = CtaCopy(
                hard["direct"].headline,
                hard["direct"].body,
                "Start a conversation" if lang_key == "en" else "Lancer la discussion",
            )
        sources["direct"] = "hardcoded"
        used_hardcoded = True

    return CtaFillPlan(
        soft=soft,
        direct=direct,
        lead_gen_empty=lead_empty,
        used_hardcoded_fallback=used_hardcoded,
        sources=sources,
    )


def workspace_required_button_label(client_id: str = "", cta_guidelines_text: str = "") -> str | None:
    """If guidelines force a specific button label, return it."""
    text = cta_guidelines_text
    if not text and client_id:
        try:
            from . import artifacts

            text = artifacts.read_context_file(client_id, "cta_guidelines.md") or ""
        except Exception:
            text = ""
    m = re.search(
        r"(?im)(?:required|fixed|always use)\s+button\s*(?:label|text)?\s*[:\-]\s*[\"“]?([^\"”\n]+)[\"”]?",
        text or "",
    )
    if m:
        return m.group(1).strip()
    return None


def is_generic_button(label: str) -> bool:
    return _norm_text(label) in _GENERIC_BUTTONS


def configured_cta_count() -> int:
    from . import config

    try:
        n = int(getattr(config, "CTA_COUNT", 1) or 1)
    except (TypeError, ValueError):
        n = 1
    return 2 if n >= 2 else 1


def primary_cta_copy(plan: CtaFillPlan) -> CtaCopy:
    """Single-CTA mode uses the direct (outcome) offer as the primary block."""
    return plan.direct if plan.direct else plan.soft


def resolve_primary_cta_copy(
    *,
    client_id: str = "",
    run_id: str = "",
    lang: str = "en",
    brief_text: str = "",
    intent: str | None = None,
    cta_guidelines_text: str = "",
) -> tuple[CtaCopy, CtaFillPlan]:
    """Brief → playbook → lead_gen → guidelines → hardcoded for the single CTA."""
    lang_key = "fr" if (lang or "").lower().startswith("fr") else "en"
    sources: dict[str, str] = {}
    soft: CtaCopy | None = None
    direct: CtaCopy | None = None

    if not brief_text and client_id and run_id:
        try:
            from . import artifacts

            brief_text = artifacts.load_artifact(client_id, run_id, "assignment_brief")
        except Exception:
            brief_text = ""
    b_soft, b_direct = parse_brief_cta_copies(brief_text, lang=lang_key)
    if b_direct:
        direct = b_direct
        sources["direct"] = "brief"
    if b_soft:
        soft = b_soft
        sources["soft"] = "brief"

    if soft is None or direct is None:
        try:
            from . import playbooks

            resolved_intent = intent
            if client_id and run_id and not resolved_intent:
                from . import artifacts

                manifest = artifacts.read_run_manifest(client_id, run_id) or {}
                resolved_intent = playbooks.intent_from_manifest(manifest)
            pb = playbooks.get_playbook(resolved_intent)
            if soft is None and pb.cta_plan.soft_offer:
                soft = copy_from_offer(
                    pb.cta_plan.soft_offer, kind="soft", lang=lang_key
                )
                sources["soft"] = "playbook"
            if direct is None and pb.cta_plan.direct_offer:
                direct = copy_from_offer(
                    pb.cta_plan.direct_offer, kind="direct", lang=lang_key
                )
                sources["direct"] = "playbook"
        except Exception:
            logger.exception("primary CTA playbook resolve failed")

    lead_text = read_lead_gen_md(client_id) if client_id else ""
    lead_empty = _is_placeholder_text(lead_text)
    if not lead_empty and (soft is None or direct is None):
        lg_s, lg_d = parse_lead_gen_copy(lead_text)
        if soft is None and lg_s:
            soft = lg_s
            sources["soft"] = "lead_gen.md"
        if direct is None and lg_d:
            direct = lg_d
            sources["direct"] = "lead_gen.md"

    if not cta_guidelines_text and client_id:
        try:
            from . import artifacts

            cta_guidelines_text = (
                artifacts.read_context_file(client_id, "cta_guidelines.md") or ""
            )
        except Exception:
            cta_guidelines_text = ""
    if soft is None or direct is None:
        g_soft, g_direct = parse_guidelines_examples(
            cta_guidelines_text, lang=lang_key
        )
        if soft is None and g_soft:
            soft = g_soft
            sources["soft"] = "cta_guidelines.md"
        if direct is None and g_direct:
            direct = g_direct
            sources["direct"] = "cta_guidelines.md"

    used_hardcoded = False
    hard = _HARDCODED[lang_key]
    if soft is None:
        soft = hard["soft"]
        sources["soft"] = "hardcoded"
        used_hardcoded = True
    if direct is None:
        direct = hard["direct"]
        sources["direct"] = "hardcoded"
        used_hardcoded = True

    plan = CtaFillPlan(
        soft=soft,
        direct=direct,
        lead_gen_empty=lead_empty,
        used_hardcoded_fallback=used_hardcoded,
        sources=sources,
    )
    # Prefer brief-sourced offer; soft (lead magnet) is a valid single CTA.
    if sources.get("direct") == "brief":
        return direct, plan
    if sources.get("soft") == "brief":
        return soft, plan
    if sources.get("direct") in {"playbook", "lead_gen.md", "cta_guidelines.md"}:
        return direct, plan
    if sources.get("soft") in {"playbook", "lead_gen.md", "cta_guidelines.md"}:
        return soft, plan
    return primary_cta_copy(plan), plan


def _tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9àâäéèêëïîôùûüçœæ]{3,}", (text or "").lower())
        if t
        not in {
            "the",
            "and",
            "for",
            "with",
            "your",
            "you",
            "our",
            "des",
            "les",
            "une",
            "pour",
            "dans",
        }
    }


def cta_shares_topic_keyword(
    cta: Any,
    *,
    title: str = "",
    primary_keyword: str = "",
    offer_text: str = "",
) -> bool:
    """True when CTA headline/body/button share a token with title/keyword/offer."""
    cta_text = " ".join(
        [
            getattr(cta, "headline", "") or "",
            getattr(cta, "body", "") or "",
            getattr(cta, "button", "") or "",
        ]
    )
    pool = _tokens(f"{title} {primary_keyword} {offer_text}")
    if not pool:
        return True  # nothing to check against
    return bool(_tokens(cta_text) & pool)


def check_cta_quality(
    article: str,
    *,
    cta_href: str | None = None,
    client_id: str = "",
    required_button: str | None = None,
    strict: bool | None = None,
    title: str = "",
    primary_keyword: str = "",
    offer_text: str = "",
) -> list[dict[str, Any]]:
    """Return findings for count/position/generic/topic/href issues.

    Each finding: ``{code, message, severity, blocking}``.
    """
    from . import config
    from . import cta_html
    from . import cta_link

    if strict is None:
        strict = bool(getattr(config, "CTA_QUALITY_STRICT", False))
    count = configured_cta_count()
    findings: list[dict[str, Any]] = []
    found = cta_html.find_markdown_ctas(article, cta_href=cta_href)

    if count == 1:
        if len(found) != 1:
            findings.append(
                {
                    "code": "cta_count",
                    "message": f"Article must have exactly 1 CTA before the FAQ "
                    f"(found {len(found)}).",
                    "severity": "error",
                    "blocking": True,
                }
            )
        elif found:
            faq = re.search(
                r"(?im)^##\s+(frequently asked|questions\s+fr[ée]quentes).*$",
                article or "",
            )
            c = found[0]
            if faq and not (c.end <= faq.start()):
                findings.append(
                    {
                        "code": "cta_position",
                        "message": "The CTA must sit at the end of the body, "
                        "immediately before the FAQ section.",
                        "severity": "error",
                        "blocking": True,
                    }
                )
            first_content = None
            for m in re.finditer(r"(?m)^##\s+\S.*$", article or ""):
                if not re.match(
                    r"(?i)^##\s+(key\s+takeaways?|à\s+retenir)",
                    m.group(0).strip(),
                ):
                    first_content = m.start()
                    break
            if first_content is not None and c.start < first_content:
                findings.append(
                    {
                        "code": "cta_opening",
                        "message": "CTA must not appear in the opening (before the first content H2).",
                        "severity": "error",
                        "blocking": True,
                    }
                )
    else:
        if len(found) >= 2:
            a, b = found[0], found[1]
            if (
                _norm_text(a.headline) == _norm_text(b.headline)
                and _norm_text(a.body) == _norm_text(b.body)
                and _norm_text(a.button) == _norm_text(b.button)
            ):
                findings.append(
                    {
                        "code": "cta_identical",
                        "message": "The two CTAs are identical (headline, body, and button). "
                        "Soft and direct offers must differ.",
                        "severity": "warn",
                        "blocking": bool(strict),
                    }
                )

    href_ok, href_reason = cta_link.validate_cta_href(cta_href)
    if not href_ok:
        findings.append(
            {
                "code": "cta_href_invalid",
                "message": href_reason,
                "severity": "error",
                "blocking": True,
            }
        )

    req = required_button
    if req is None and client_id:
        req = workspace_required_button_label(client_id)

    for c in found:
        if is_generic_button(c.button):
            allowed = False
            if req and _norm_text(req) == _norm_text(c.button):
                specific = (
                    len(c.headline.split()) >= 4
                    and len(c.body.split()) >= 8
                    and not is_generic_button(c.headline)
                )
                allowed = specific
            if not allowed:
                findings.append(
                    {
                        "code": "cta_generic_button",
                        "message": f"CTA button text is generic ({c.button!r}). "
                        "Use a specific verb (e.g. Get the checklist, Book a call) "
                        "unless the workspace requires this label and the "
                        "headline/body are specific.",
                        "severity": "warn",
                        "blocking": bool(strict),
                    }
                )
        if not cta_shares_topic_keyword(
            c,
            title=title,
            primary_keyword=primary_keyword,
            offer_text=offer_text,
        ):
            findings.append(
                {
                    "code": "cta_off_topic",
                    "message": "CTA copy does not share a keyword with the article "
                    "title, primary keyword, or brief offer.",
                    "severity": "warn",
                    "blocking": bool(strict),
                }
            )
    return findings


def lead_gen_fallback_note(plan: CtaFillPlan | None = None, *, client_id: str = "") -> str | None:
    empty = plan.lead_gen_empty if plan is not None else lead_gen_is_empty(client_id)
    if empty:
        return LEAD_GEN_EMPTY_MSG
    return None


__all__ = [
    "LEAD_GEN_EMPTY_MSG",
    "LEAD_GEN_FILENAME",
    "CtaCopy",
    "CtaFillPlan",
    "check_cta_quality",
    "configured_cta_count",
    "copy_from_offer",
    "cta_shares_topic_keyword",
    "is_generic_button",
    "lead_gen_fallback_note",
    "lead_gen_is_empty",
    "lead_gen_placeholder",
    "parse_brief_cta_copies",
    "parse_guidelines_examples",
    "parse_lead_gen_copy",
    "primary_cta_copy",
    "read_lead_gen_md",
    "resolve_cta_fill_plan",
    "resolve_primary_cta_copy",
    "workspace_required_button_label",
]
