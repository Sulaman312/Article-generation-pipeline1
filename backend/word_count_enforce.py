"""Structure-preserving article length control (section budgets + section trim)."""

from __future__ import annotations

import logging
import re
from typing import Any

from . import config
from . import editorial_input
from .integrations import anthropic as claude

logger = logging.getLogger(__name__)

# Opening takeaways H2 only — do not match body headings that merely mention "takeaways".
_TAKEAWAYS_H2 = re.compile(
    r"^##\s+(key\s+takeaways?|[àa]\s+retenir|points?\s+cl[ée]s?)\s*$",
    re.I,
)


def _section_repair_cap() -> int:
    try:
        return int(getattr(config, "SECTION_REPAIR_MAX_TOKENS", 2200) or 2200)
    except (TypeError, ValueError):
        return 2200


def _max_tokens_for_target(target: int | None) -> int:
    cap = _section_repair_cap()
    if not target:
        return cap
    return min(cap, max(512, int(target * 2.2) + 400))


def _trim_max_passes(max_passes: int | None) -> int:
    if max_passes is not None:
        return max(1, int(max_passes))
    try:
        return max(1, int(getattr(config, "WORD_COUNT_TRIM_MAX_PASSES", 3) or 3))
    except (TypeError, ValueError):
        return 3


def _bounds_for(
    target: int,
    *,
    low: int | None = None,
    high: int | None = None,
    spec: editorial_input.WordCountSpec | None = None,
) -> tuple[int, int]:
    if spec is not None:
        return spec.bounds()
    return editorial_input.word_count_bounds(target, low=low, high=high)


def _claude_trim_call(
    system_msg: Any,
    trim_user: str,
    *,
    step_label: str,
    max_tokens: int,
) -> str:
    from .prompt_cache import CachedPrompt

    if isinstance(system_msg, CachedPrompt):
        return claude.chat_complete(
            system_msg.with_unique(trim_user, step_label=step_label),
            max_tokens=max_tokens,
            temperature=0.3,
        ).strip()
    return claude.chat_complete(
        system_msg,
        trim_user,
        step_label=step_label,
        max_tokens=max_tokens,
        temperature=0.3,
    ).strip()


def trim_section_body(
    *,
    heading: str,
    body: str,
    cap_words: int,
    system_msg: Any,
    step_label: str,
) -> str:
    """Tighten one H2 body to a word cap without dropping the section."""
    current = editorial_input.count_article_words(body)
    if current <= cap_words:
        return body
    trim_user = (
        f"Shorten ONLY this article section. Keep the H2 heading line unchanged.\n"
        f"- Current section words: {current:,}\n"
        f"- Target for THIS section: about {cap_words:,} words (hard max {cap_words:,})\n"
        f"Rules:\n"
        f"- Keep the same H2 heading and any H3s inside it.\n"
        f"- Remove redundancy and filler; keep the section complete and useful.\n"
        f"- Do not invent new facts, numbers, or claims.\n"
        f"- Preserve markdown links in this section.\n"
        f"- Output ONLY the section starting with the H2 line, then its body.\n\n"
        f"---SECTION---\n{heading.strip()}\n{body.strip()}\n"
    )
    trimmed = _claude_trim_call(
        system_msg,
        trim_user,
        step_label=step_label,
        max_tokens=_max_tokens_for_target(cap_words),
    )
    if trimmed.startswith("## "):
        parts = trimmed.split("\n", 1)
        return parts[1].strip() if len(parts) > 1 else ""
    return trimmed


def _content_tokens(text: str) -> set[str]:
    return {
        t.lower()
        for t in re.findall(r"\b[\w''’-]+\b", text or "", flags=re.UNICODE)
        if len(t) > 2
    }


def _overlap_ratio(a: str, b: str) -> float:
    sa, sb = _content_tokens(a), _content_tokens(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(1, len(sa | sb))


def drop_redundant_overlapping_sections(
    article: str,
    *,
    min_overlap: float = 0.52,
) -> tuple[str, list[str]]:
    """Delete body H2s that mostly repeat Key takeaways or FAQ. Never invents content."""
    sections = editorial_input.split_article_h2_sections(article)
    if len(sections) < 3:
        return (article or "").strip(), []

    takeaways = ""
    faq_body = ""
    for sec in sections:
        heading = sec.get("heading") or ""
        if _TAKEAWAYS_H2.search(heading):
            takeaways = sec.get("body") or ""
        if sec.get("is_faq"):
            faq_body = sec.get("body") or ""

    kept: list[dict] = []
    dropped: list[str] = []
    for sec in sections:
        heading = (sec.get("heading") or "").strip()
        if not heading or sec.get("is_faq") or _TAKEAWAYS_H2.search(heading):
            kept.append(sec)
            continue
        body = sec.get("body") or ""
        label = re.sub(r"^##\s+", "", heading).strip() or heading
        if takeaways and _overlap_ratio(body, takeaways) >= min_overlap:
            dropped.append(label)
            continue
        if faq_body and _overlap_ratio(body, faq_body) >= min_overlap:
            dropped.append(label)
            continue
        kept.append(sec)

    if not dropped:
        return (article or "").strip(), []
    text = editorial_input.reassemble_h2_sections(kept)
    return text, dropped


def outline_thin_sections(
    article: str,
    outline: str,
    *,
    ratio: float = 0.45,
) -> list[str]:
    """Name outline H2s whose article body is well under the planned budget."""
    budgets = editorial_input.parse_outline_section_budgets(outline)
    if not budgets:
        return []
    sections = editorial_input.split_article_h2_sections(article)
    thin: list[str] = []
    used: set[int] = set()
    for title, planned in budgets:
        if planned <= 0:
            continue
        matched = None
        for i, sec in enumerate(sections):
            if i in used or sec.get("is_faq"):
                continue
            heading = re.sub(r"^##\s+", "", sec.get("heading") or "").strip()
            if not heading:
                continue
            if title.lower() in heading.lower() or heading.lower() in title.lower():
                matched = i
                break
        if matched is None:
            thin.append(f"{title} (missing; planned ~{planned:,})")
            continue
        used.add(matched)
        words = int(sections[matched].get("words") or 0)
        if words < max(40, int(planned * ratio)):
            thin.append(f"{title} ({words:,} words; planned ~{planned:,})")
    return thin


def trim_article_by_sections(
    article: str,
    target: int,
    *,
    system_msg: Any = None,
    outline: str = "",
    step_label: str = "section trim",
    max_passes: int | None = None,
    low: int | None = None,
    high: int | None = None,
    spec: editorial_input.WordCountSpec | None = None,
    prefer_drop_redundant: bool = True,
    repair_log: list[str] | None = None,
) -> str:
    """Shrink overweight content until within bounds or max passes.

    Prefers deleting takeaway/FAQ-overlapping sections over rewriting. Never adds facts.
    """
    bounds_low, bounds_high = _bounds_for(target, low=low, high=high, spec=spec)
    passes = _trim_max_passes(max_passes)
    text = (article or "").strip()
    current = editorial_input.count_article_words(text)
    log = repair_log if repair_log is not None else []

    if current <= bounds_high:
        return text

    if prefer_drop_redundant:
        before_drop = current
        text, dropped = drop_redundant_overlapping_sections(text)
        current = editorial_input.count_article_words(text)
        if dropped:
            note = (
                f"word_count drop redundant: {before_drop:,} → {current:,} "
                f"(removed: {', '.join(dropped)}; max {bounds_high:,})"
            )
            log.append(note)
            logger.info("%s", note)
        if current <= bounds_high:
            return text

    sys = system_msg or (
        "You are a publishing editor. Tighten prose section-by-section "
        "without removing headings, inventing facts, or making the article incomplete."
    )

    for pass_i in range(passes):
        before = current
        sections = editorial_input.split_article_h2_sections(text)
        if not sections:
            break
        caps = editorial_input.allocate_section_word_caps(
            sections,
            target,
            outline=outline,
            low=bounds_low,
            high=bounds_high,
        )
        over = [
            (i, sections[i]["words"] - caps[i])
            for i in range(len(sections))
            if not sections[i].get("is_faq")
            and not _TAKEAWAYS_H2.search(sections[i].get("heading") or "")
            and sections[i]["words"] > caps[i] + 25
        ]
        over.sort(key=lambda x: x[1], reverse=True)
        if not over:
            break
        i, _overage = over[0]
        sec = sections[i]
        if not sec.get("heading"):
            break
        new_body = trim_section_body(
            heading=sec["heading"],
            body=sec.get("body") or "",
            cap_words=caps[i],
            system_msg=sys,
            step_label=f"{step_label} longest section",
        )
        if not new_body.strip() or new_body.strip() == (sec.get("body") or "").strip():
            note = (
                f"word_count trim pass {pass_i + 1}: no change "
                f"({before:,} words; max {bounds_high:,})"
            )
            log.append(note)
            logger.info("%s", note)
            break
        sections[i]["body"] = new_body
        sections[i]["words"] = editorial_input.count_article_words(new_body)
        text = editorial_input.reassemble_h2_sections(sections)
        current = editorial_input.count_article_words(text)
        note = (
            f"word_count trim pass {pass_i + 1}: {before:,} → {current:,} "
            f"(target {target:,}, bounds {bounds_low:,}-{bounds_high:,})"
        )
        log.append(note)
        logger.info("%s", note)
        if current <= bounds_high:
            break

    if current > bounds_high:
        logger.warning(
            "article still over after section trim: %s words (max %s, target %s)",
            current,
            bounds_high,
            target,
        )
    return text


def expand_section_body(
    *,
    heading: str,
    body: str,
    add_words: int,
    system_msg: Any,
    step_label: str,
) -> str:
    """Add substance to one H2 body only."""
    current = editorial_input.count_article_words(body)
    target = current + max(40, int(add_words))
    expand_user = (
        f"Expand ONLY this article section. Keep the H2 heading line unchanged.\n"
        f"- Current section words: {current:,}\n"
        f"- Add about {add_words:,} words of useful detail (target ~{target:,}).\n"
        "Rules:\n"
        "- Keep the same H2 heading and any H3s inside it.\n"
        "- Add examples, steps, or concrete detail. No filler or repetition.\n"
        "- Preserve markdown links in this section.\n"
        "- Output ONLY the section starting with the H2 line, then its body.\n\n"
        f"---SECTION---\n{heading.strip()}\n{body.strip()}\n"
    )
    expanded = _claude_trim_call(
        system_msg,
        expand_user,
        step_label=step_label,
        max_tokens=_max_tokens_for_target(target)
    )
    if expanded.startswith("## "):
        parts = expanded.split("\n", 1)
        return parts[1].strip() if len(parts) > 1 else ""
    return expanded


def expand_shortest_section(
    article: str,
    target: int,
    *,
    system_msg: Any = None,
    outline: str = "",
    step_label: str = "section expand",
    low: int | None = None,
    high: int | None = None,
    spec: editorial_input.WordCountSpec | None = None,
) -> str:
    """Grow only the shortest body H2. Never regenerates the full article."""
    bounds_low, _bounds_high = _bounds_for(target, low=low, high=high, spec=spec)
    text = (article or "").strip()
    current = editorial_input.count_article_words(text)
    if current >= bounds_low:
        return text
    shortage = bounds_low - current
    sections = editorial_input.split_article_h2_sections(text)
    candidates = [
        (i, sec)
        for i, sec in enumerate(sections)
        if not sec.get("is_faq") and (sec.get("heading") or "").startswith("## ")
        and editorial_input.count_article_words(sec.get("body") or "") >= 20
    ]
    if not candidates:
        return text
    # Skip opening takeaways; prefer a content H2.
    content = [
        (i, sec)
        for i, sec in candidates
        if not _TAKEAWAYS_H2.search(sec.get("heading") or "")
    ]
    pool = content or candidates
    i, sec = min(
        pool,
        key=lambda item: editorial_input.count_article_words(item[1].get("body") or ""),
    )
    sys = system_msg or (
        "You are a publishing editor. Expand one section with useful detail "
        "without changing the rest of the article."
    )
    new_body = expand_section_body(
        heading=sec["heading"],
        body=sec.get("body") or "",
        add_words=shortage,
        system_msg=sys,
        step_label=step_label,
    )
    if not new_body.strip() or new_body.strip() == (sec.get("body") or "").strip():
        return text
    sections[i]["body"] = new_body
    sections[i]["words"] = editorial_input.count_article_words(new_body)
    result = editorial_input.reassemble_h2_sections(sections)
    logger.info(
        "section expand: %s words -> %s (target %s)",
        current,
        editorial_input.count_article_words(result),
        target,
    )
    return result
