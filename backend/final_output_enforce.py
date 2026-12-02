"""Repair final_output artifacts: FAQ section, external links, word count, JSON-LD."""

from __future__ import annotations

import logging
import re

from . import artifacts
from . import config
from . import french_language
from . import editorial_input
from . import faq_schema
from . import writing_format_enforce
from .integrations import anthropic as claude

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"https?://[^\s\)\]>\"']+")
_SKIP_URL_SUBSTR = ("youtube.com", "youtu.be", "facebook.com", "twitter.com", "x.com/")

def extract_citable_urls(*texts: str, exclude_host_substrings: tuple[str, ...] = ()) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in texts:
        for m in _URL_RE.finditer(raw or ""):
            url = m.group(0).rstrip(".,;:")
            low = url.lower()
            if any(s in low for s in _SKIP_URL_SUBSTR):
                continue
            if any(s in low for s in exclude_host_substrings):
                continue
            if url not in seen:
                seen.add(url)
                out.append(url)
    return out


_INTERNAL_STANDALONE_RE = re.compile(
    r"^\[INTERNAL LINK:\s*(.+?)\s*→\s*(.+?)\]\s*$",
    re.I | re.M,
)
_INTERNAL_INLINE_RE = re.compile(r"\]\(INTERNAL:\s*[^)]+\)", re.I)


def count_internal_link_placeholders(markdown: str) -> int:
    if not markdown:
        return 0
    n_standalone = len(re.findall(r"\[INTERNAL LINK:", markdown, re.I))
    n_inline = len(_INTERNAL_INLINE_RE.findall(markdown))
    return n_standalone + n_inline


def _short_anchor(text: str, max_words: int = 3) -> str:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", text or "")
    if not words:
        return "learn more"
    return " ".join(words[:max_words])


def _pick_phrase_for_link(sentence: str, max_words: int = 3) -> str | None:
    """Pick a 2–3 word phrase in a sentence that is not already inside a link."""
    if re.search(r"\[[^\]]+\]\(", sentence):
        return None
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", sentence)
    if len(words) < 5:
        return None
    start = max(1, len(words) // 2 - 1)
    chunk = words[start : start + max_words]
    if len(chunk) < 2:
        chunk = words[-3:] if len(words) >= 3 else words
    return " ".join(chunk[:max_words])


def _wrap_first_phrase(sentence: str, phrase: str, link_inner: str) -> str:
    """Replace the first occurrence of phrase with [phrase](link_inner)."""
    if not phrase or phrase not in sentence:
        return sentence
    pattern = re.compile(re.escape(phrase), re.I)
    return pattern.sub(f"[{phrase}]({link_inner})", sentence, count=1)


def _last_nonempty_line_index(lines: list[str]) -> int:
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip():
            return i
    return -1


def inline_standalone_internal_links(article: str) -> str:
    """Move standalone [INTERNAL LINK: …] lines into the previous paragraph."""
    lines = article.split("\n")
    out: list[str] = []
    for line in lines:
        m = _INTERNAL_STANDALONE_RE.match(line.strip())
        if m and out:
            anchor = _short_anchor(m.group(1).strip())
            cluster = m.group(2).strip()
            link = f"[{anchor}](INTERNAL: {cluster})"
            idx = _last_nonempty_line_index(out)
            if idx < 0:
                out.append(link)
                continue
            prev = out[idx].rstrip()
            if prev and not prev.endswith((".", "?", "!")):
                prev += "."
            out[idx] = f"{prev} {link}" if prev else link
            continue
        out.append(line)
    return _merge_orphan_link_lines(out)


_ORPHAN_LINK_LINE_RE = re.compile(
    r"^\[([^\]]{1,60})\]\((INTERNAL:[^)]+|https?://[^)]+)\)\s*$",
    re.I,
)


def _merge_orphan_link_lines(lines: list[str]) -> str:
    """Attach a paragraph that is only a markdown link to the prior paragraph."""
    out: list[str] = []
    for line in lines:
        m = _ORPHAN_LINK_LINE_RE.match(line.strip())
        if m and out:
            idx = _last_nonempty_line_index(out)
            if idx >= 0:
                prev = out[idx].rstrip()
                if prev and not prev.endswith((".", "?", "!")):
                    prev += "."
                out[idx] = f"{prev} {line.strip()}" if prev else line.strip()
                continue
        out.append(line)
    return "\n".join(out)


def move_trailing_external_links_inline(article: str) -> str:
    """Turn end-of-sentence (Host) links into mid-sentence 2–3 word anchors."""
    trailing = re.compile(
        r"(?<=[.!?])\s*\(\[([^\]]+)\]\((https?://[^)]+)\)\)",
        re.I,
    )

    def _fix_para(para: str) -> str:
        while True:
            m = trailing.search(para)
            if not m:
                break
            url = m.group(2)
            para = para[: m.start()] + para[m.end() :]
            sentences = re.split(r"(?<=[.!?])\s+", para.strip())
            if not sentences:
                break
            placed = False
            for idx in range(len(sentences) - 1, -1, -1):
                sent = sentences[idx].strip()
                if not sent or re.search(r"\]\(https?://", sent, re.I):
                    continue
                phrase = _pick_phrase_for_link(sent)
                if not phrase:
                    continue
                sentences[idx] = _wrap_first_phrase(sent, phrase, url)
                placed = True
                break
            if not placed and sentences:
                phrase = _pick_phrase_for_link(sentences[0]) or "research shows"
                sentences[0] = _wrap_first_phrase(sentences[0], phrase, url)
            para = " ".join(sentences)
        return para

    parts = article.split("\n\n")
    return "\n\n".join(_fix_para(p) if p.strip() else p for p in parts)


def _cluster_match_paragraph(para: str, cluster: str) -> bool:
    tokens = re.findall(r"[a-z]{4,}", (cluster or "").lower())
    text = para.lower()
    hits = sum(1 for t in tokens if t in text)
    return hits >= 2 or any(t in text for t in tokens[:3] if len(t) > 6)


def inject_internal_links_programmatic(
    article: str, clusters: list[str], max_links: int = 4
) -> str:
    """Weave internal placeholders inline with short anchors when the model skipped them."""
    if not clusters or count_internal_link_placeholders(article) >= 2:
        return article

    paragraphs = article.split("\n\n")
    used_clusters: set[str] = set()
    link_n = 0
    out: list[str] = []
    for para in paragraphs:
        if link_n >= max_links:
            out.append(para)
            continue
        stripped = para.strip()
        if (
            not stripped
            or stripped.startswith("#")
            or "[INTERNAL LINK:" in stripped
            or _INTERNAL_INLINE_RE.search(stripped)
            or len(stripped) < 80
        ):
            out.append(para)
            continue
        chosen = None
        for cluster in clusters:
            if cluster in used_clusters:
                continue
            if _cluster_match_paragraph(stripped, cluster):
                chosen = cluster
                break
        if not chosen:
            out.append(para)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", stripped)
        target_i = next(
            (
                i
                for i, s in enumerate(sentences)
                if s.strip() and not re.search(r"\]\(INTERNAL:", s, re.I)
            ),
            0,
        )
        phrase = _pick_phrase_for_link(sentences[target_i]) or _short_anchor(chosen)
        sentences[target_i] = _wrap_first_phrase(
            sentences[target_i],
            phrase,
            f"INTERNAL: {chosen}",
        )
        out.append(" ".join(sentences))
        used_clusters.add(chosen)
        link_n += 1
    return "\n\n".join(out)


def inject_form_internal_links(
    article: str, links: list[dict[str, str]] | None, max_links: int = 6
) -> str:
    """Weave missing article-form Internal Links into body prose mid-sentence."""
    missing = editorial_input.missing_form_internal_links(article, links)
    if not missing:
        return article

    paragraphs = article.split("\n\n")
    used = 0
    link_i = 0
    out: list[str] = []
    skip_next_body = False
    for para in paragraphs:
        if used >= max_links or link_i >= len(missing):
            out.append(para)
            continue
        stripped = para.strip()
        heading_m = re.match(
            r"^##\s+(key\s+takeaways?|frequently asked|questions)",
            stripped,
            re.I,
        )
        if heading_m:
            skip_next_body = True
            out.append(para)
            continue
        if (
            not stripped
            or stripped.startswith("#")
            or "[INTERNAL LINK:" in stripped
            or len(stripped) < 70
            or skip_next_body
        ):
            if stripped:
                skip_next_body = False
            out.append(para)
            continue

        item = missing[link_i]
        href = editorial_input.form_internal_link_href(item)
        if not href or editorial_input.article_has_form_internal_href(stripped, href):
            out.append(para)
            continue

        title_words = re.findall(r"[A-Za-z0-9]{3,}", item.get("title") or "")
        hay = stripped.lower()
        title_hit = sum(1 for w in title_words if w.lower() in hay) >= max(1, min(2, len(title_words)))
        if not title_hit and used == 0 and link_i == 0:
            # First missing link can go in the first suitable body paragraph.
            title_hit = True
        elif not title_hit and used > 0:
            # Prefer a later paragraph that mentions the page title.
            remaining = "\n\n".join(paragraphs[len(out) + 1 :])
            if any(w.lower() in remaining.lower() for w in title_words[:3]):
                out.append(para)
                continue

        sentences = re.split(r"(?<=[.!?])\s+", stripped)
        target_i = next(
            (
                i
                for i, s in enumerate(sentences)
                if s.strip() and not re.search(r"\]\([^)]+\)", s)
            ),
            0,
        )
        phrase = None
        sent = sentences[target_i]
        for n in (3, 2):
            chunk = " ".join(title_words[:n])
            if chunk and re.search(re.escape(chunk), sent, re.I):
                phrase = re.search(re.escape(chunk), sent, re.I).group(0)
                break
        if not phrase:
            phrase = _pick_phrase_for_link(sent) or _short_anchor(
                item.get("title") or href
            )
        if phrase and phrase.lower() in sent.lower():
            sentences[target_i] = _wrap_first_phrase(sent, phrase, href)
        else:
            anchor = _short_anchor(item.get("title") or href)
            sentences[target_i] = f"{sent.rstrip()} [{anchor}]({href})"
        out.append(" ".join(sentences))
        used += 1
        link_i += 1
    return "\n\n".join(out)


def count_external_markdown_links(markdown: str) -> int:
    if not markdown:
        return 0
    n = 0
    for m in re.finditer(r"\[([^\]]+)\]\((https?://[^)]+)\)", markdown, re.I):
        if "internal link:" in m.group(1).lower():
            continue
        n += 1
    return n


def _needs_faq(article_md: str, manual: dict | None) -> bool:
    if not editorial_input.should_include_faq(manual):
        return False
    return len(faq_schema.extract_faq_pairs(article_md)) < 2


def _needs_external(article_md: str, manual: dict | None) -> bool:
    if not editorial_input.should_include_external_links(manual):
        return False
    return count_external_markdown_links(article_md) < 3


def inject_external_links_programmatic(article: str, urls: list[str], max_links: int = 5) -> str:
    """Weave outbound [2–3 word](https://…) links into prose — never append at paragraph end."""
    if not urls or count_external_markdown_links(article) >= 3:
        return article

    paragraphs = article.split("\n\n")
    url_i = 0
    out: list[str] = []
    for para in paragraphs:
        if url_i >= max_links:
            out.append(para)
            continue
        stripped = para.strip()
        if (
            not stripped
            or stripped.startswith("#")
            or "[INTERNAL LINK:" in stripped
            or _INTERNAL_INLINE_RE.search(stripped)
            or count_external_markdown_links(stripped) >= 1
        ):
            out.append(para)
            continue
        if len(stripped) < 60:
            out.append(para)
            continue
        url = urls[url_i % len(urls)]
        sentences = re.split(r"(?<=[.!?])\s+", stripped)
        placed = False
        for idx, sent in enumerate(sentences):
            if re.search(r"\]\(https?://", sent, re.I):
                continue
            phrase = _pick_phrase_for_link(sent)
            if not phrase:
                continue
            sentences[idx] = _wrap_first_phrase(sent, phrase, url)
            placed = True
            break
        if not placed and sentences:
            phrase = _pick_phrase_for_link(sentences[0]) or "industry research"
            sentences[0] = _wrap_first_phrase(sentences[0], phrase, url)
        out.append(" ".join(sentences))
        url_i += 1
    return "\n\n".join(out)


def normalize_article_links(article: str, clusters: list[str] | None = None) -> str:
    """Inline standalone internal links and trailing external citations."""
    text = inline_standalone_internal_links(article)
    text = move_trailing_external_links_inline(text)
    if clusters:
        text = inject_internal_links_programmatic(text, clusters)
    return text


# Kept for tests / callers that still import the old single-triple map.
# Prefer ``cta_policy.resolve_cta_fill_plan`` for soft vs direct fills.
_CTA_COPY: dict[str, tuple[str, str, str]] = {
    "en": (
        "Want a practical checklist for this?",
        "Download a short checklist your team can apply on the next project without rewriting your process.",
        "Get the checklist",
    ),
    "fr": (
        "Besoin d'une checklist concrète ?",
        "Téléchargez une checklist courte que votre équipe peut appliquer dès le prochain projet.",
        "Obtenir la checklist",
    ),
}
_CTA_SKIP_HEADING = re.compile(
    r"^##\s+(key\s+takeaways?|à\s+retenir|frequently asked|questions\s+fr[ée]quentes|"
    r"conclusion|summary|r[ée]sum[ée])",
    re.I,
)


def count_cta_blocks(article: str, cta_href: str | None) -> int:
    """Markdown CTA triples plus HTML CTA anchors that point at the CTA URL."""
    from . import cta_html

    n = len(cta_html.find_markdown_ctas(article, cta_href=cta_href))
    preferred = (cta_href or "").strip()
    if preferred:
        for m in re.finditer(
            r'<a\b[^>]*\bhref\s*=\s*["\']([^"\']+)["\']',
            article or "",
            re.I,
        ):
            if cta_html.href_matches_preferred(m.group(1), preferred):
                n += 1
    return n


MAX_CTAS = 2
_TAKEAWAY_HEADING = re.compile(
    r"^##\s+(key\s+takeaways?|à\s+retenir|points?\s+cl[ée]s?)", re.I
)
_FAQ_HEADING = re.compile(
    r"^##\s+(frequently asked|questions\s+fr[ée]quentes)", re.I | re.M
)
_PROOF_LINE_RE = re.compile(
    r"(?im)^(?:[-*]\s+|(?:\d+[.)]\s+))?(.{40,280}(?:\d|%|certif|case|conform|complian|roi|réduit|reduced|saved|clients?).{0,120})$"
)


def _line_offsets(lines: list[str]) -> list[int]:
    offsets, pos = [], 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1
    return offsets


def _drop_spans(article: str, spans: list[tuple[int, int]]) -> str:
    for start, end in sorted(spans, reverse=True):
        article = article[:start].rstrip("\n") + "\n\n" + article[end:].lstrip("\n")
    return article


def _first_content_h2_offset(article: str) -> int | None:
    """Char offset of the first H2 that is not the opening takeaways block."""
    for m in re.finditer(r"(?m)^##\s+\S.*$", article):
        if not _TAKEAWAY_HEADING.match(m.group(0).strip()):
            return m.start()
    return None


def _faq_char_offset(article: str) -> int | None:
    m = _FAQ_HEADING.search(article or "")
    return m.start() if m else None


def _insert_block_before_offset(article: str, offset: int | None, block: str) -> str:
    """Insert a markdown block immediately before ``offset`` (or at end)."""
    chunk = (block or "").strip("\n")
    if not chunk:
        return article
    if offset is None or offset >= len(article or ""):
        base = (article or "").rstrip()
        return f"{base}\n\n{chunk}\n"
    before = (article or "")[:offset].rstrip()
    after = (article or "")[offset:].lstrip("\n")
    return f"{before}\n\n{chunk}\n\n{after}"


def _pick_proof_paragraph(
    *,
    client_id: str = "",
    run_id: str = "",
    lang: str = "en",
) -> str | None:
    """Best-effort sourced proof line from research pack / proof library only."""
    from . import original_assets

    blobs: list[str] = []
    if client_id:
        assets = original_assets.combined_assets_text(client_id=client_id)
        if assets and not original_assets.is_empty_or_placeholder(assets):
            blobs.append(assets)
    if client_id and run_id:
        try:
            for name in (
                "research_audit",
                "research",
                "source_research",
                "case_study_research",
            ):
                try:
                    blobs.append(artifacts.load_artifact(client_id, run_id, name))
                except FileNotFoundError:
                    continue
        except Exception:
            logger.exception("proof pack load failed")
    text = "\n".join(b for b in blobs if (b or "").strip())
    if not text.strip():
        return None
    # Prefer bullet / short factual lines with a number or compliance cue.
    for m in _PROOF_LINE_RE.finditer(text):
        line = re.sub(r"\s+", " ", (m.group(1) or "").strip()).strip(" -*")
        if len(line) < 40:
            continue
        low = line.lower()
        if any(
            tok in low
            for tok in (
                "do not claim",
                "placeholder",
                "todo",
                "tbd",
                "never invent",
                "approved original proof",
            )
        ):
            continue
        # Keep as a single prose sentence (no heading markers).
        if line.startswith("#") or line.startswith("|"):
            continue
        return line
    return None


def _paragraph_before_looks_like_proof(article: str, cta_start: int) -> bool:
    before = (article or "")[:cta_start].rstrip()
    if not before:
        return False
    paras = [p.strip() for p in re.split(r"\n\s*\n", before) if p.strip()]
    if not paras:
        return False
    last = paras[-1]
    if last.startswith("#") or last.startswith("**"):
        return False
    return bool(
        re.search(
            r"(\d|%|certif|case study|conform|complian|roi|réduit|reduced|saved)",
            last,
            re.I,
        )
    )


def ensure_proof_before_cta(
    article: str,
    *,
    cta_href: str | None = None,
    client_id: str = "",
    run_id: str = "",
    lang: str = "en",
) -> str:
    """Insert a sourced proof paragraph immediately before the (single) CTA."""
    from . import cta_html

    found = cta_html.find_markdown_ctas(article, cta_href=cta_href)
    if len(found) != 1:
        return article
    c = found[0]
    if _paragraph_before_looks_like_proof(article, c.start):
        return article
    proof = _pick_proof_paragraph(client_id=client_id, run_id=run_id, lang=lang)
    if not proof:
        return article
    return article[: c.start].rstrip() + f"\n\n{proof}\n\n" + article[c.start :]


def _cta_href_for_article(article: str, cta_href: str | None) -> str:
    from . import cta_link

    raw = (cta_href or "").strip() or "/contact"
    campaign = cta_link.article_slug_from_markdown(article)
    return cta_link.with_utm_params(raw, campaign=campaign)


def _ensure_single_cta(
    article: str,
    *,
    href: str,
    lang: str,
    cta_examples: list[str] | None,
    client_id: str,
    run_id: str,
    fill_plan,
) -> tuple[str, int]:
    """Exactly one CTA immediately before the FAQ (or end of body if no FAQ)."""
    from . import cta_html
    from . import cta_policy

    text = article
    first_content = _first_content_h2_offset(text)
    if first_content is not None:
        early = [
            (c.start, c.end)
            for c in cta_html.find_markdown_ctas(text, cta_href=href)
            if c.start < first_content
        ]
        if early:
            logger.info("removed %s opening CTA block(s)", len(early))
            text = _drop_spans(text, early)

    faq_at = _faq_char_offset(text)
    found = cta_html.find_markdown_ctas(text, cta_href=href)
    # Valid candidates sit after the first content H2 and before the FAQ (if any).
    valid = []
    for c in found:
        if first_content is not None and c.start < first_content:
            continue
        if faq_at is not None and c.start >= faq_at:
            continue
        valid.append(c)

    kept_copy = None
    sole_before_faq = False
    if valid:
        target = faq_at if faq_at is not None else len(text)
        best = min(valid, key=lambda c: abs(c.end - target))
        kept_copy = cta_policy.CtaCopy(
            headline=best.headline, body=best.body, button=best.button
        )
        if len(found) == 1 and len(valid) == 1:
            sole_before_faq = 0 <= (target - best.end) < 120

    # Strip every CTA (opening / mid / after-FAQ / duplicates), then place one.
    if found:
        text = _drop_spans(text, [(c.start, c.end) for c in found])
        faq_at = _faq_char_offset(text)

    plan = fill_plan
    if kept_copy is None:
        if fill_plan is not None:
            primary = cta_policy.primary_cta_copy(fill_plan)
            plan = fill_plan
        else:
            primary, plan = cta_policy.resolve_primary_cta_copy(
                client_id=client_id, run_id=run_id, lang=lang
            )
        for ex in cta_examples or []:
            ex = (ex or "").strip()
            if 1 <= len(ex.split()) <= 6 and "\u2014" not in ex and "\u2013" not in ex:
                primary = cta_policy.CtaCopy(
                    primary.headline, primary.body, ex.rstrip(".")
                )
                break
        kept_copy = primary
    elif plan is None:
        plan = cta_policy.resolve_cta_fill_plan(
            client_id=client_id, run_id=run_id, lang=lang
        )

    block = kept_copy.as_markdown(href)
    remaining = cta_html.find_markdown_ctas(text, cta_href=href)
    if remaining:
        text = _drop_spans(text, [(c.start, c.end) for c in remaining])
        faq_at = _faq_char_offset(text)

    text = _insert_block_before_offset(text, faq_at, block)
    text = ensure_proof_before_cta(
        text,
        cta_href=href,
        client_id=client_id,
        run_id=run_id,
        lang=lang,
    )
    # 0 when a single valid CTA was already immediately before the FAQ.
    inserted = 0 if sole_before_faq else 1
    logger.info(
        "single-CTA enforce done (had=%s valid=%s inserted=%s sources=%s)",
        len(found),
        len(valid),
        inserted,
        getattr(plan, "sources", None),
    )
    return text, inserted


def ensure_min_ctas(
    article: str,
    *,
    cta_href: str | None,
    lang: str = "en",
    cta_examples: list[str] | None = None,
    min_ctas: int | None = None,
    max_ctas: int | None = None,
    client_id: str = "",
    run_id: str = "",
    fill_plan=None,
) -> tuple[str, int]:
    """Enforce CTA_COUNT blocks. Default 1 = end-of-body before FAQ.

    ``CTA_COUNT=1`` (default): exactly one CTA immediately before the FAQ
    (or at the end of the body when there is no FAQ). Opening / mid / after-FAQ
    CTAs are removed; if the model wrote several, the one nearest the FAQ is kept.

    ``CTA_COUNT=2``: restore soft (mid) + direct (end) behaviour.

    Returns ``(article, number_inserted)``.
    """
    from . import cta_html
    from . import cta_policy

    if not (article or "").strip():
        return article, 0

    count = cta_policy.configured_cta_count()
    if min_ctas is None:
        min_ctas = count
    if max_ctas is None:
        max_ctas = count
    min_ctas = max(1, min(int(min_ctas), MAX_CTAS))
    max_ctas = max(min_ctas, min(int(max_ctas), MAX_CTAS))

    href = _cta_href_for_article(article, cta_href)

    if max_ctas == 1:
        return _ensure_single_cta(
            article,
            href=href,
            lang=lang,
            cta_examples=cta_examples,
            client_id=client_id,
            run_id=run_id,
            fill_plan=fill_plan,
        )

    text = article

    # 1. Opening block: no CTA before the first content section.
    first_content = _first_content_h2_offset(text)
    if first_content is not None:
        early = [
            (c.start, c.end)
            for c in cta_html.find_markdown_ctas(text, cta_href=href)
            if c.start < first_content
        ]
        if early:
            logger.info("removed %s CTA block(s) from the opening of the article", len(early))
            text = _drop_spans(text, early)

    # 2. Never more than max_ctas.
    found = cta_html.find_markdown_ctas(text, cta_href=href)
    if len(found) > max_ctas:
        mid = len(text) / 2
        keep = {len(found) - 1}
        others = sorted(range(len(found) - 1), key=lambda k: abs(found[k].start - mid))
        keep.update(others[: max(0, max_ctas - 1)])
        extra = [(c.start, c.end) for k, c in enumerate(found) if k not in keep]
        logger.info("removed %s extra CTA block(s) (max %s)", len(extra), max_ctas)
        text = _drop_spans(text, extra)

    # 3. Top up to min_ctas — only when detection truly finds fewer than needed.
    have = count_cta_blocks(text, href)
    need = min(min_ctas, max_ctas) - have
    if need <= 0:
        return text, 0

    lines = text.split("\n")
    offsets = _line_offsets(lines)
    h2_idx = [i for i, ln in enumerate(lines) if re.match(r"^##\s+\S", ln)]
    content_h2 = [i for i in h2_idx if not _TAKEAWAY_HEADING.match(lines[i].strip())]
    existing = cta_html.find_markdown_ctas(text, cta_href=href)

    def occupied(slot: int) -> bool:
        """A CTA already sits in the section right before this slot."""
        prev = max((h for h in h2_idx if h < slot), default=-1)
        lo = offsets[prev] if prev >= 0 else 0
        hi = offsets[slot] if slot < len(offsets) else len(text)
        return any(lo <= c.start < hi for c in existing)

    middle = [
        i
        for i in content_h2[1:]
        if not _CTA_SKIP_HEADING.match(lines[i].strip()) and not occupied(i)
    ]
    faq = next((i for i in h2_idx if _FAQ_HEADING.match(lines[i].strip())), None)
    end_slot = faq if faq is not None else len(lines)
    end_free = not occupied(end_slot)

    total = len(text) or 1
    late = any(c.start / total > 0.65 for c in existing)
    wants: list[str] = []
    if need >= 2:
        wants = ["middle", "end"]
    elif late:
        wants = ["middle"]
    else:
        wants = ["end"]

    chosen: list[tuple[int, str]] = []
    for want in wants:
        kind = "soft" if want == "middle" else "direct"
        if want == "middle" and middle:
            target = total * 0.5
            slot = min(middle, key=lambda i: abs(offsets[i] - target))
            middle.remove(slot)
            chosen.append((slot, kind))
        elif want == "end" and end_free and end_slot not in {c[0] for c in chosen}:
            chosen.append((end_slot, kind))
        elif middle:
            slot = min(middle, key=lambda i: abs(offsets[i] - total * 0.8))
            middle.remove(slot)
            chosen.append((slot, "soft" if want == "middle" else kind))
        elif end_slot not in {c[0] for c in chosen}:
            chosen.append((end_slot, "direct"))
    if len(chosen) < need and len(lines) not in {c[0] for c in chosen}:
        chosen.append((len(lines), "direct" if any(k == "soft" for _, k in chosen) else "soft"))
    if not chosen:
        return text, 0

    plan = fill_plan
    if plan is None:
        plan = cta_policy.resolve_cta_fill_plan(
            client_id=client_id,
            run_id=run_id,
            lang=lang,
        )
    soft = plan.soft
    direct = plan.direct
    for ex in cta_examples or []:
        ex = (ex or "").strip()
        if 1 <= len(ex.split()) <= 6 and "\u2014" not in ex and "\u2013" not in ex:
            soft = cta_policy.CtaCopy(soft.headline, soft.body, ex.rstrip("."))
            break

    for slot, kind in sorted(chosen, key=lambda t: t[0], reverse=True):
        copy = soft if kind == "soft" else direct
        block = copy.as_markdown(href)
        if slot >= len(lines):
            while lines and not lines[-1].strip():
                lines.pop()
            lines.extend([""] + block.split("\n"))
        else:
            lines[slot:slot] = block.split("\n") + [""]
    logger.info(
        "inserted %s fallback CTA block(s) (model wrote %s; sources=%s)",
        len(chosen),
        have,
        getattr(plan, "sources", None),
    )
    return "\n".join(lines), len(chosen)


def inject_faq_template(
    article: str,
    topic: str = "",
    *,
    manual: dict | None = None,
    paa_faq_research: str = "",
) -> str:
    """Insert a minimal FAQ block before Conclusion when the model skipped it."""
    if len(faq_schema.extract_faq_pairs(article)) >= 2:
        return article

    lang = editorial_input.article_language_from_manual(manual)
    heading = editorial_input.faq_heading_for_language(lang)
    from . import paa_faq

    bank_prompt = paa_faq.format_faq_bank_for_prompt(paa_faq_research)
    pairs = _generate_faq_pairs(
        article,
        topic=topic,
        lang=lang,
        heading=heading,
        faq_bank_prompt=bank_prompt,
    )
    if len(pairs) >= 2:
        return faq_schema.insert_faq_block(article, pairs, heading=heading)
    logger.warning("FAQ injection produced fewer than 2 Q&As; leaving article unchanged")
    return article


def _generate_faq_pairs(
    article: str,
    *,
    topic: str,
    lang: str,
    heading: str,
    faq_bank_prompt: str = "",
) -> list[tuple[str, str]]:
    """Ask the model for a FAQ section only; splice pairs into the original article."""
    language_label = editorial_input.language_label_for_code(lang)
    french = (lang or "").lower() == "fr"
    system = (
        f"Return ONLY a markdown FAQ section in {language_label} starting with H2 "
        f"`{heading}`. Do not return the rest of the article. Prefer the provided "
        "FAQ bank questions. Do not invent brands, products, or prices. "
        "Each FAQ answer must be one normal paragraph of 2-4 sentences (max ~70 words). "
        "Do not use bullets, numbered lists, or one sentence per line."
    )
    if french:
        system += (
            f"\n{french_language.FRENCH_RULE}\nUse a French term, never an English one "
            "(bol, collation, formule, accompagnement...). Each answer must really answer "
            "its question."
        )
    bank = faq_bank_prompt.strip() or (
        "No FAQ bank provided — write only as many specific questions as the topic supports "
        "(prefer 4–7; fewer if thin)."
    )
    excerpt = faq_schema.strip_faq_section(article).strip()[:4000]
    user = (
        f"Topic: {topic or 'article'}\n\n"
        f"{bank}\n\n"
        "Write the FAQ from this article excerpt. Return only the FAQ markdown.\n\n"
        f"---ARTICLE EXCERPT---\n{excerpt}\n"
    )
    raw = claude.chat_complete(
        system,
        user,
        step_label=f"Final output FAQ inject ({language_label})",
        max_tokens=int(getattr(config, "FAQ_REPAIR_MAX_TOKENS", 1800) or 1800),
        temperature=0.35,
    ).strip()
    return faq_schema.extract_faq_pairs(raw)


def _trim_article_llm(article_md: str, target: int, topic: str) -> str:
    """Section-preserving backup trim (prefer draft-time length control)."""
    from . import word_count_enforce

    low, high = editorial_input.word_count_bounds(target)
    current = editorial_input.count_article_words(article_md)
    if current <= high:
        return article_md
    logger.info(
        "final_output section trim: %s words -> target %s (%s–%s) topic=%r",
        current,
        target,
        low,
        high,
        (topic or "")[:80],
    )
    return word_count_enforce.trim_article_by_sections(
        article_md,
        target,
        step_label="Final output section trim",
        max_passes=None,
        low=low,
        high=high,
    )


def _update_metadata_counts(full_text: str, article_md: str, word_target: int | None) -> str:
    faq_n = len(faq_schema.extract_faq_pairs(article_md))
    ext_n = count_external_markdown_links(article_md)
    int_n = count_internal_link_placeholders(article_md)
    wc = editorial_input.count_article_words(article_md)
    text = full_text
    if "INTERNAL LINKS ADDED:" in text:
        text = re.sub(
            r"INTERNAL LINKS ADDED:\s*\d+",
            f"INTERNAL LINKS ADDED: {int_n}",
            text,
            count=1,
        )
    if faq_n >= 2:
        if "FAQ COUNT:" in text:
            text = re.sub(r"FAQ COUNT:\s*\d+", f"FAQ COUNT: {faq_n}", text, count=1)
        elif "---PUBLISHING METADATA" in text:
            text = text.replace(
                "STATUS: READY FOR CMS",
                f"FAQ COUNT: {faq_n}\nSTATUS: READY FOR CMS",
                1,
            )
        if "FAQ section:" in text:
            text = re.sub(
                r"FAQ section:\s*\[PASS / ADDED[^\]]*\]",
                "FAQ section: ADDED — pipeline",
                text,
                count=1,
            )
            text = re.sub(
                r"FAQ section:\s*\[PASS[^\]]*\]",
                "FAQ section: PASS",
                text,
                count=1,
            )
    if "EXTERNAL LINKS ADDED:" in text:
        text = re.sub(
            r"EXTERNAL LINKS ADDED:\s*\d+",
            f"EXTERNAL LINKS ADDED: {ext_n}",
            text,
            count=1,
        )
    elif ext_n and "INTERNAL LINKS ADDED:" in text:
        text = text.replace(
            "INTERNAL LINKS ADDED:",
            f"EXTERNAL LINKS ADDED: {ext_n}\nINTERNAL LINKS ADDED:",
            1,
        )
    if "ESTIMATED WORD COUNT:" in text:
        text = re.sub(
            r"ESTIMATED WORD COUNT:\s*[\d,]+",
            f"ESTIMATED WORD COUNT: {wc:,}",
            text,
            count=1,
        )
    elif word_target and "---PUBLISHING METADATA" in text:
        text = text.replace(
            "INTERNAL LINKS ADDED:",
            f"ESTIMATED WORD COUNT: {wc:,}\nINTERNAL LINKS ADDED:",
            1,
        )
    return text


def _load_faq_reference_markdown(client_id: str, run_id: str) -> str:
    """Best prior artifact to preserve FAQ Q&As from (fact-check, then draft)."""
    for step in ("fact_check", "draft"):
        try:
            raw = artifacts.load_artifact(client_id, run_id, step)
        except FileNotFoundError:
            continue
        body = (
            faq_schema.extract_corrected_article_body(raw)
            if step == "fact_check"
            else (raw or "").strip()
        )
        if faq_schema.extract_faq_pairs(body):
            return body
    return ""


def _preserve_faq_from_prior_steps(
    article: str,
    client_id: str,
    run_id: str,
    *,
    heading: str | None = None,
) -> str:
    reference = _load_faq_reference_markdown(client_id, run_id)
    if not reference:
        return article
    restored = faq_schema.ensure_faq_from_reference(
        article, reference, heading=heading
    )
    if restored != article:
        before = len(faq_schema.extract_faq_pairs(article))
        after = len(faq_schema.extract_faq_pairs(restored))
        logger.info(
            "FAQ restored for %s/%s: %s -> %s question(s)",
            client_id,
            run_id,
            before,
            after,
        )
    return restored


def _load_source_urls(client_id: str, run_id: str) -> list[str]:
    chunks: list[str] = []
    for step in ("serp_research", "research", "fact_check"):
        try:
            chunks.append(artifacts.load_artifact(client_id, run_id, step))
        except FileNotFoundError:
            pass
    return extract_citable_urls(*chunks, exclude_host_substrings=("arsuno.ai",))


def enforce_final_output(
    final_output: str,
    client_id: str,
    run_id: str,
    *,
    allow_llm_repair: bool = False,
) -> str:
    """Inject FAQ + external links + JSON-LD. Optional LLM trim runs last only."""
    text = (final_output or "").strip()
    if not text:
        return final_output

    manifest = artifacts.read_run_manifest(client_id, run_id) or {}
    manual = manifest.get("manual_inputs")
    if not isinstance(manual, dict):
        manual = {}
    word_target = editorial_input.word_count_target_from_manifest(manifest)
    topic = (manifest.get("topic") or manual.get("Topic") or "").strip()
    lang = editorial_input.article_language_from_manual(manual)
    faq_heading = editorial_input.faq_heading_for_language(lang)

    paa_faq = ""
    try:
        paa_faq = artifacts.load_artifact(client_id, run_id, "paa_faq_research")
    except FileNotFoundError:
        paa_faq = ""

    article = faq_schema.extract_final_article_body(text) or faq_schema.strip_publishing_metadata_block(text) or text
    # Undo pasted HTML/CSS templates (CTA shell, table preview) before anything
    # counts CTAs or words; real HTML CTAs are re-applied at the very end.
    from . import html_leak
    from .context_extractor import resolve_cta_href as _resolve_cta_href

    if html_leak.has_leaked_html(article):
        article = html_leak.strip_leaked_html(
            article, cta_href=_resolve_cta_href(client_id)
        )
        logger.warning(
            "final_output: removed leaked HTML/CSS template from article for %s/%s",
            client_id,
            run_id,
        )
    article = faq_schema.consolidate_faq_sections(
        article, heading=faq_heading, lang=lang
    )
    urls = _load_source_urls(client_id, run_id)

    from .context_extractor import extract_for_step_7

    clusters = extract_for_step_7(client_id).get("clusters") or []
    article = normalize_article_links(article, clusters)
    form_links = editorial_input.parse_form_internal_links(manual)
    if form_links:
        article = inject_form_internal_links(article, form_links)

    if _needs_faq(article, manual):
        article = inject_faq_template(
            article, topic, manual=manual, paa_faq_research=paa_faq
        )

    article = _preserve_faq_from_prior_steps(
        article, client_id, run_id, heading=faq_heading
    )

    if _needs_external(article, manual) and urls:
        article = inject_external_links_programmatic(article, urls)

    article = normalize_article_links(article, clusters)

    from .context_extractor import resolve_cta_href
    from . import cta_html

    cta_href = resolve_cta_href(client_id)
    article_lang = editorial_input.article_language_from_manual(manual)
    if not clusters:
        logger.warning(
            "no internal-link clusters parsed from %s/context/internal_links.md "
            "(missing file or unrecognised format): cluster links will not be added",
            client_id,
        )
    # The model sometimes skips CTAs; enforce CTA_COUNT (default: one before FAQ).
    from .context_extractor import extract_for_step_7 as _ctx7
    from . import cta_policy
    from . import cta_link

    cta_plan = cta_policy.resolve_cta_fill_plan(
        client_id=client_id,
        run_id=run_id,
        lang=article_lang,
    )
    article, _ = ensure_min_ctas(
        article,
        cta_href=cta_href,
        lang=article_lang,
        cta_examples=_ctx7(client_id).get("cta_examples"),
        client_id=client_id,
        run_id=run_id,
        fill_plan=cta_plan,
    )
    # Keep CTAs as markdown through lint / trim / hard gates — HTML wrap is last.
    article = writing_format_enforce.enforce_article(
        article,
        stage="final",
        allow_llm_repair=allow_llm_repair,
        cta_href=cta_href,
        lang=article_lang,
    )
    if form_links:
        article = inject_form_internal_links(article, form_links)

    if word_target:
        _, high = editorial_input.word_count_bounds(word_target)
        if allow_llm_repair and editorial_input.count_article_words(article) > high:
            try:
                article = _trim_article_llm(article, word_target, topic)
            except Exception:
                logger.exception(
                    "final_output trim failed for %s/%s", client_id, run_id
                )

    article = _preserve_faq_from_prior_steps(
        article, client_id, run_id, heading=faq_heading
    )
    article = faq_schema.consolidate_faq_sections(
        article, heading=faq_heading, lang=lang
    )
    article = faq_schema.enforce_faq_answer_length(article, heading=faq_heading)

    from . import internal_markers

    article, internal_report = internal_markers.resolve_internal_markers(
        article,
        client_id=client_id,
        run_id=run_id,
        form_links=form_links,
        strip_unresolved=bool(
            getattr(config, "INTERNAL_MARKER_STRIP_UNRESOLVED", True)
        ),
    )

    if faq_schema.FINAL_OUTPUT_START in text:
        text = faq_schema.replace_final_article_body(text, article)
    elif faq_schema.FINAL_ARTICLE_START in text:
        text = faq_schema.replace_final_article_body(text, article)
    elif article.strip():
        text = faq_schema.wrap_final_article(article)

    text = faq_schema.strip_publishing_metadata_block(text)
    if (
        faq_schema.FINAL_OUTPUT_START not in text
        and faq_schema.FINAL_ARTICLE_START not in text
        and article.strip()
    ):
        text = faq_schema.wrap_final_article(article)

    text = faq_schema.ensure_faq_schema_block(text)

    from . import hard_gates

    text = hard_gates.enforce_article_gates(
        text,
        client_id=client_id,
        run_id=run_id,
        stage="final",
        allow_llm_repair=allow_llm_repair,
        raise_on_fail=True,
    )

    # After all LLM/markdown repairs: wrap markdown CTAs in the workspace HTML shell.
    body = faq_schema.extract_final_article_body(text) or text
    # Re-enforce CTA_COUNT after repairs (position + count) before HTML shell.
    body_policy, _ = ensure_min_ctas(
        body,
        cta_href=cta_href,
        lang=article_lang,
        cta_examples=_ctx7(client_id).get("cta_examples"),
        client_id=client_id,
        run_id=run_id,
        fill_plan=cta_plan,
    )
    # Prefer the UTM-tagged href for HTML wrap + quality notes.
    tagged_href = _cta_href_for_article(body_policy, cta_href)
    wrapped = cta_html.apply_workspace_cta_html(
        body_policy, client_id=client_id, cta_href=tagged_href
    )
    # HTML wrap keeps model/fallback headline+body; it only shells the markdown.
    final_body = wrapped
    if final_body != body:
        if faq_schema.FINAL_OUTPUT_START in text or faq_schema.FINAL_ARTICLE_START in text:
            text = faq_schema.replace_final_article_body(text, final_body)
        else:
            text = final_body
        if wrapped != body_policy:
            logger.info(
                "workspace HTML CTAs applied for %s (%s markdown CTA block(s))",
                client_id,
                len(cta_html.find_markdown_ctas(body_policy, cta_href=cta_href)),
            )

    # Append CTA / lead_gen / link-check notes for human review.
    notes: list[str] = []
    lead_note = cta_policy.lead_gen_fallback_note(cta_plan)
    if lead_note:
        notes.append(lead_note)
    for finding in cta_policy.check_cta_quality(
        body_policy, cta_href=tagged_href or cta_href, client_id=client_id
    ):
        notes.append(f"[{finding['code']}] {finding['message']}")
    if getattr(config, "CTA_LINK_CHECK_ENABLED", True):
        try:
            from .context_extractor import extract_for_step_7 as _site_ctx

            site_base = ""
            try:
                site_base = (_site_ctx(client_id).get("website") or "").strip()
            except Exception:
                site_base = ""
            status = cta_link.check_cta_href_reachable(
                tagged_href or cta_href or "",
                site_base=site_base,
            )
            if not status.ok:
                kind = "network" if status.network_error else "http"
                notes.append(
                    f"[cta_link_check] WARN ({kind}): CTA href unreachable — "
                    f"{status.reason}"
                )
        except Exception:
            logger.exception("CTA link check at final_output failed (non-blocking)")
            notes.append(
                "[cta_link_check] WARN: CTA link check could not run (network/error)"
            )
    if notes:
        report = "\n".join(f"- {n}" for n in notes)
        if "## CTA quality report" not in text:
            text = text.rstrip() + "\n\n## CTA quality report\n" + report + "\n"

    # Refresh missing brief/form links against the post-CTA body.
    final_check_body = faq_schema.extract_final_article_body(text) or text
    if form_links:
        still_missing = editorial_input.missing_form_internal_links(
            final_check_body, form_links
        )
        internal_report.missing_brief_links = [
            f"{(item.get('title') or 'page').strip()} → {(item.get('href') or '').strip()}"
            for item in still_missing
            if (item.get("href") or "").strip()
        ]
    report_notes = internal_report.notes()
    if report_notes and "## Internal links report" not in text:
        body = "\n".join(f"- {n}" for n in report_notes)
        text = text.rstrip() + f"\n\n## Internal links report\n{body}\n"
    return text
