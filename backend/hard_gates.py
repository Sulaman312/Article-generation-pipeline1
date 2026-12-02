"""Hard quality gates — fail the step when critical SEO/trust checks fail.

These are deterministic checks (not prompt hope). Call after draft / final generation.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field

from . import editorial_input
from . import faq_schema
from . import french_language
from . import image_alt
from . import paa_faq
from . import url_verify
from .step_markers import extract_step_body

logger = logging.getLogger(__name__)

LEDE_MIN_WORDS = 40
LEDE_MAX_WORDS = 80
FIRST_N_BODY_WORDS = 100
FAQ_ANSWER_MIN_SENTENCES = 2
FAQ_ANSWER_MAX_SENTENCES = 4

_H1 = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_H2 = re.compile(r"^##\s+.+$", re.MULTILINE)
# Required opening H2 immediately after H1 (localized Key takeaways — not a summary).
_OPENING_TAKEAWAYS_H2 = re.compile(
    r"^##\s+("
    r"key\s+takeaways?|takeaways?|"
    r"[àa]\s+retenir|points?\s+cl[ée]s?|"
    r"wichtige\s+punkte|puntos?\s+clave|punti\s+chiave"
    r")\s*$",
    re.IGNORECASE | re.MULTILINE,
)
# Duplicate / late takeaway-style or "summary" openings — only valid as the first H2 after H1.
_LATE_OPENING_H2 = re.compile(
    r"^#{1,3}\s+(key\s+takeaways?|takeaways?|[àa]\s+retenir|points?\s+cl[ée]s?|"
    r"what\s+you'?ll\s+learn|"
    r"in\s+this\s+article|what\s+we\s+(cover|discuss|explore)|"
    r"summary|résumé|resume|zusammenfassung|"
    r"quick\s+summary|article\s+summary|top\s+takeaways?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_TAKEAWAY_BULLET_RE = re.compile(r"^[-*+]\s+\S", re.MULTILINE)
_EN_FAQ_H2_RE = re.compile(
    r"^##\s+Frequently\s+Asked\s+Questions\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_EN_TAKEAWAYS_H2_RE = re.compile(
    r"^##\s+Key\s+takeaways?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_ANY_TAKEAWAYS_H2_RE = re.compile(
    r"^##\s+(?:key\s+takeaways?|takeaways?|[àa]\s+retenir|points?\s+cl[ée]s?|"
    r"wichtige\s+punkte|puntos?\s+clave|punti\s+chiave)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
TAKEAWAY_BULLET_MIN = 3
TAKEAWAY_BULLET_MAX = 5
_IMAGE_MD = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MONEY_OR_STAT = re.compile(
    r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|CAD|AUD)\b"
    r"|\b\d{1,3}(?:\.\d+)?\s?%\b)",
    re.IGNORECASE,
)
_HTTPS_LINK = re.compile(r"\]\(https?://[^)]+\)", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_CLAIM_LINE = re.compile(
    r"^\s*[-*]\s*CLAIM\s*:\s*(.+?)(?:\s*\|\s*WHY:.*)?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_APPROVED_FAQ_NUM = re.compile(r"^\s*\d+\.\s+(.+?)\s*$", re.MULTILINE)
_STATUS_RE = re.compile(
    r"STATUS\s*:\s*(APPROVED|NO APPROVED CASE STUDY)\b", re.IGNORECASE
)
_SOURCE_URL_RE = re.compile(r"SOURCE URL\s*:\s*(https?://\S+)", re.IGNORECASE)
_URL_CHECK_RE = re.compile(r"URL CHECK\s*:\s*(OK|FAIL|n/a)\b", re.IGNORECASE)
_PRIMARY_KW_LINE = re.compile(
    r"^PRIMARY KEYWORD\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE
)


class HardGateError(RuntimeError):
    """Raised when hard gates fail after repair attempts."""

    def __init__(self, report: "GateReport"):
        self.report = report
        super().__init__(report.failure_message())


@dataclass
class GateIssue:
    code: str
    message: str
    blocking: bool = True


@dataclass
class GateReport:
    issues: list[GateIssue] = field(default_factory=list)
    lede_words: int | None = None
    body_words: int | None = None
    primary_keyword: str = ""
    faq_count: int = 0
    repair_attempts: list[str] = field(default_factory=list)
    word_count_low: int | None = None
    word_count_high: int | None = None

    @property
    def ok(self) -> bool:
        return not any(i.blocking for i in self.issues)

    def blocking_issues(self) -> list[GateIssue]:
        return [i for i in self.issues if i.blocking]

    def failure_message(self) -> str:
        lines = ["Hard gates failed:"]
        for i in self.blocking_issues():
            lines.append(f"- [{i.code}] {i.message}")
        non_blocking = [i for i in self.issues if not i.blocking]
        for i in non_blocking:
            lines.append(f"- [{i.code}] {i.message}")
        if self.repair_attempts:
            lines.append("Repairs attempted:")
            for note in self.repair_attempts:
                lines.append(f"- {note}")
        remaining: list[str] = []
        if self.body_words is not None:
            bound = ""
            if self.word_count_low is not None and self.word_count_high is not None:
                bound = f" (required {self.word_count_low:,}-{self.word_count_high:,})"
            remaining.append(f"body words={self.body_words:,}{bound}")
        if self.lede_words is not None:
            remaining.append(
                f"lede words={self.lede_words:,} (required {LEDE_MIN_WORDS}-{LEDE_MAX_WORDS})"
            )
        if remaining:
            lines.append("Remaining after repairs: " + "; ".join(remaining))
        return "\n".join(lines)

    def as_prompt_block(self) -> str:
        if self.ok:
            return "All hard gates passed."
        lines = ["Fix these hard-gate failures (mandatory):"]
        for i in self.blocking_issues():
            lines.append(f"- [{i.code}] {i.message}")
        return "\n".join(lines)


def _article_body(text: str, *, stage: str = "draft") -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    if stage == "final":
        body = (
            faq_schema.extract_final_article_body(raw)
            or faq_schema.strip_publishing_metadata_block(raw)
            or raw
        )
    elif stage == "draft":
        body = extract_step_body("draft", raw) or raw
        # Unwrap ---DRAFT START--- if present inside
        m = re.search(
            r"---DRAFT START---\s*(.*?)\s*---DRAFT END---",
            body,
            re.IGNORECASE | re.DOTALL,
        )
        if m:
            body = m.group(1).strip()
    else:
        body = raw
    return body.strip()


def _word_tokens(text: str) -> list[str]:
    cleaned = re.sub(r"^#{1,6}\s+", "", text or "", flags=re.MULTILINE)
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    return re.findall(r"\b[\w''’-]+\b", cleaned, flags=re.UNICODE)


def extract_lede_text(article: str) -> str:
    """Key-takeaways text between ``## Key takeaways`` and the hero image (or next H2)."""
    text = (article or "").replace("\r\n", "\n").strip()
    if not text:
        return ""
    h1 = _H1.search(text)
    if not h1:
        return ""
    after_h1 = text[h1.end() :]
    h2s = list(_H2.finditer(after_h1))
    if not h2s:
        return after_h1.strip()
    first = h2s[0]
    if not _OPENING_TAKEAWAYS_H2.match(first.group(0).strip()):
        # Legacy plain-lede articles: prose between H1 and first H2.
        return after_h1[: first.start()].strip()
    zone_end = h2s[1].start() if len(h2s) > 1 else len(after_h1)
    zone = after_h1[first.end() : zone_end]
    img = _IMAGE_MD.search(zone)
    prose = zone[: img.start()] if img else zone
    return prose.strip()


def check_lede(article: str, *, lang: str | None = None) -> GateIssue | None:
    """Require H1 → localized Key takeaways → bullets → hero image → next H2."""
    preferred = editorial_input.key_takeaways_heading_for_language(lang or "en")
    text = (article or "").replace("\r\n", "\n").strip()
    if not text:
        return GateIssue(
            "lede_missing",
            f"Opening missing — need {preferred} ({LEDE_MIN_WORDS}–{LEDE_MAX_WORDS} words, "
            f"{TAKEAWAY_BULLET_MIN}–{TAKEAWAY_BULLET_MAX} bullets) then a hero image after H1.",
        )
    h1 = _H1.search(text)
    if not h1:
        return GateIssue("h1_missing", "Article must start with an H1 title.")
    after_h1 = text[h1.end() :]
    h2s = list(_H2.finditer(after_h1))
    if not h2s:
        return GateIssue(
            "summary_missing",
            f'First block after H1 must be "{preferred}", then takeaway bullets, then a hero image.',
        )
    first_h2 = h2s[0].group(0).strip()
    if not _OPENING_TAKEAWAYS_H2.match(first_h2):
        return GateIssue(
            "summary_heading",
            f'First H2 after H1 must be "{preferred}" '
            f"(order: H1 → {preferred} → Image → content). Do not use ## Summary.",
        )
    code = (lang or "").strip().lower()
    if code and code != "en":
        expected = preferred.strip().lower()
        if first_h2.lower() != expected:
            return GateIssue(
                "summary_heading_lang",
                f'For {editorial_input.language_label_for_code(code)} articles, the opening H2 '
                f'must be "{preferred}" (not English "Key takeaways").',
            )
    zone_end = h2s[1].start() if len(h2s) > 1 else len(after_h1)
    zone = after_h1[h2s[0].end() : zone_end]
    img = _IMAGE_MD.search(zone)
    if not img:
        return GateIssue(
            "summary_image",
            f"Place a hero image immediately after the {preferred} block, before the next H2 "
            "(`![descriptive alt text](IMAGE: slug)`).",
        )
    prose = zone[: img.start()].strip()
    trailing = zone[img.end() :].strip()
    if trailing and _word_tokens(trailing):
        return GateIssue(
            "summary_order",
            f"Order must be H1 → {preferred} → takeaway bullets → image → next H2 "
            "(no extra body prose between the image and the next H2).",
        )
    if not prose:
        return GateIssue(
            "lede_missing",
            f"{preferred} content missing — need {LEDE_MIN_WORDS}–{LEDE_MAX_WORDS} words "
            "before the hero image.",
        )
    n = len(_word_tokens(prose))
    if n < LEDE_MIN_WORDS or n > LEDE_MAX_WORDS:
        return GateIssue(
            "lede_length",
            f"{preferred} is {n} words; required {LEDE_MIN_WORDS}-{LEDE_MAX_WORDS}.",
        )
    return None


def check_takeaways_bullets(article: str) -> GateIssue | None:
    """Key takeaways / À retenir must be 3–5 markdown bullets (not prose-only)."""
    prose = extract_lede_text(article)
    if not prose:
        return None
    bullets = _TAKEAWAY_BULLET_RE.findall(prose)
    n = len(bullets)
    if n < TAKEAWAY_BULLET_MIN:
        return GateIssue(
            "takeaways_bullets",
            f"Opening takeaways must use {TAKEAWAY_BULLET_MIN}–{TAKEAWAY_BULLET_MAX} "
            f"markdown bullets (found {n}). Rewrite as a bullet list, not plain paragraphs.",
        )
    if n > TAKEAWAY_BULLET_MAX:
        return GateIssue(
            "takeaways_bullets",
            f"Opening takeaways have {n} bullets; keep {TAKEAWAY_BULLET_MIN}–"
            f"{TAKEAWAY_BULLET_MAX}.",
        )
    return None


def check_french_structural_headings(article: str, *, lang: str | None = None) -> list[GateIssue]:
    """French articles must not keep English Key takeaways / FAQ labels."""
    if (lang or "").strip().lower() != "fr":
        return []
    text = (article or "").replace("\r\n", "\n")
    issues: list[GateIssue] = []
    if _EN_TAKEAWAYS_H2_RE.search(text):
        issues.append(
            GateIssue(
                "fr_heading_takeaways",
                'French articles must use "## À retenir", not "## Key takeaways".',
            )
        )
    if _EN_FAQ_H2_RE.search(text):
        issues.append(
            GateIssue(
                "fr_heading_faq",
                'French articles must use "## Questions fréquentes", '
                'not "## Frequently Asked Questions".',
            )
        )
    return issues


def localize_structural_headings(article: str, *, lang: str | None = None) -> str:
    """Rewrite English structural H2s to the article language (deterministic)."""
    code = (lang or "en").strip().lower()
    if code == "en" or not (article or "").strip():
        return article
    text = article.replace("\r\n", "\n")
    takeaways = editorial_input.key_takeaways_heading_for_language(code)
    faq = editorial_input.faq_heading_for_language(code)

    def _sub_takeaways(match: re.Match[str]) -> str:
        return takeaways

    text = _ANY_TAKEAWAYS_H2_RE.sub(_sub_takeaways, text, count=1)
    # Only rewrite the first FAQ-looking English heading; leave other H2s alone.
    text = _EN_FAQ_H2_RE.sub(faq, text, count=1)
    # Also catch generic "FAQ" as sole H2 title when French.
    if code == "fr":
        text = re.sub(
            r"^##\s+FAQ\s*$",
            faq,
            text,
            count=1,
            flags=re.IGNORECASE | re.MULTILINE,
        )
    return text


def ensure_takeaways_as_bullets(article: str) -> str:
    """If the opening takeaways block is prose-only, convert sentences to bullets."""
    text = (article or "").replace("\r\n", "\n")
    if not text.strip():
        return article
    h1 = _H1.search(text)
    if not h1:
        return article
    after_h1_start = h1.end()
    after_h1 = text[after_h1_start:]
    h2s = list(_H2.finditer(after_h1))
    if not h2s or not _OPENING_TAKEAWAYS_H2.match(h2s[0].group(0).strip()):
        return article
    zone_end = h2s[1].start() if len(h2s) > 1 else len(after_h1)
    zone = after_h1[h2s[0].end() : zone_end]
    img = _IMAGE_MD.search(zone)
    prose = zone[: img.start()] if img else zone
    if len(_TAKEAWAY_BULLET_RE.findall(prose)) >= TAKEAWAY_BULLET_MIN:
        return article
    plain = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", prose)
    plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
    plain = re.sub(r"^[-*+]\s+", "", plain, flags=re.MULTILINE)
    plain = re.sub(r"\s+", " ", plain).strip()
    if not plain:
        return article
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", plain) if p.strip()]
    if not parts:
        return article
    # Keep 3–5 bullets; merge extras into the last bullet if needed.
    if len(parts) > TAKEAWAY_BULLET_MAX:
        head = parts[: TAKEAWAY_BULLET_MAX - 1]
        tail = " ".join(parts[TAKEAWAY_BULLET_MAX - 1 :])
        parts = head + [tail]
    while len(parts) < TAKEAWAY_BULLET_MIN and parts:
        # Split the longest sentence on commas/semicolons when possible.
        longest_i = max(range(len(parts)), key=lambda i: len(parts[i]))
        chunk = parts[longest_i]
        bits = [b.strip() for b in re.split(r"[;:] ", chunk) if b.strip()]
        if len(bits) < 2:
            break
        parts = parts[:longest_i] + bits + parts[longest_i + 1 :]
        if len(parts) > TAKEAWAY_BULLET_MAX:
            parts = parts[:TAKEAWAY_BULLET_MAX]
            break
    bullets = "\n".join(f"- {p}" for p in parts[:TAKEAWAY_BULLET_MAX])
    new_zone = f"\n\n{bullets}\n\n"
    if img:
        new_zone += zone[img.start() :]
    rebuilt_after = after_h1[: h2s[0].end()] + new_zone + after_h1[zone_end:]
    return text[:after_h1_start] + rebuilt_after


def _answer_sentence_count(answer: str) -> int:
    text = re.sub(r"\s+", " ", (answer or "").strip())
    if not text:
        return 0
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(text) if p.strip()]
    return len(parts)


def check_cited_numbers(article: str) -> list[GateIssue]:
    """Block concrete prices/stats that lack an inline HTTPS citation in-paragraph."""
    text = (article or "").replace("\r\n", "\n")
    # Ignore code fences and image lines
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = _IMAGE_MD.sub(" ", text)
    issues: list[GateIssue] = []
    seen: set[str] = set()
    for para in re.split(r"\n\s*\n", text):
        if not para.strip() or para.strip().startswith("#"):
            continue
        if faq_schema._FAQ_HEADING.match(para.strip()):
            continue
        m = _MONEY_OR_STAT.search(para)
        if not m:
            continue
        if _HTTPS_LINK.search(para):
            continue
        snippet = m.group(0).strip()
        if snippet in seen:
            continue
        seen.add(snippet)
        issues.append(
            GateIssue(
                "uncited_number",
                f'Price/stat "{snippet}" must include an inline HTTPS citation in the same '
                "paragraph, or remove/generalize the number (no invented prices).",
            )
        )
    return issues


def generalize_uncited_numbers(article: str, *, lang: str | None = None) -> str:
    """Replace uncited prices/stats in that paragraph only. No LLM."""
    text = (article or "").replace("\r\n", "\n")
    if not text.strip():
        return article
    french = (lang or "").lower() == "fr"
    fee = "des frais affichés" if french else "a listed fee"
    share = "une part importante" if french else "a substantial share"

    def _generic(match: re.Match[str]) -> str:
        return share if "%" in match.group(0) else fee

    out: list[str] = []
    for para in re.split(r"(\n\s*\n)", text):
        if not para.strip() or para.strip().startswith("#") or _HTTPS_LINK.search(para):
            out.append(para)
            continue
        if not _MONEY_OR_STAT.search(para):
            out.append(para)
            continue
        out.append(_MONEY_OR_STAT.sub(_generic, para))
    return "".join(out)


def strip_urls_to_anchor(article: str, urls: list[str] | set[str]) -> str:
    """Turn `[anchor](fail-url)` into `anchor` for the listed URLs. No LLM."""
    text = article or ""
    for url in urls:
        raw = (url or "").rstrip("/")
        if not raw:
            continue
        text = re.sub(
            rf"\[([^\]]+)\]\({re.escape(raw)}/?\)",
            r"\1",
            text,
            flags=re.I,
        )
    return text


def strip_flagged_claim_sentences(article: str, claims: list[str]) -> str:
    """Drop the sentence that contains a flagged claim. No LLM."""
    text = article or ""
    for claim in claims:
        needle = _normalize_phrase(claim)
        probe = needle[:48] if len(needle) > 48 else needle
        if len(probe) < 12:
            continue
        parts = re.split(r"(\n\s*\n)", text)
        rebuilt: list[str] = []
        for part in parts:
            if not part.strip() or part.startswith("#"):
                rebuilt.append(part)
                continue
            if probe not in _normalize_phrase(part):
                rebuilt.append(part)
                continue
            sentences = re.split(r"(?<=[.!?])\s+", part)
            kept = [
                s for s in sentences if probe not in _normalize_phrase(s)
            ]
            rebuilt.append(" ".join(kept).strip() or part)
        text = "".join(rebuilt)
    return text


def check_no_late_takeaways(article: str) -> GateIssue | None:
    """Fail if takeaways/summary headings appear again after the opening Key takeaways block."""
    text = (article or "").replace("\r\n", "\n").strip()
    if not text:
        return None
    h1 = _H1.search(text)
    if not h1:
        return None
    after_h1 = text[h1.end():]
    h2s = list(_H2.finditer(after_h1))
    # Skip the first H2 (## Key takeaways) — only scan the rest of the body.
    body_after_opening = after_h1[h2s[1].start():] if len(h2s) > 1 else ""
    if not body_after_opening:
        return None
    m = _LATE_OPENING_H2.search(body_after_opening)
    if m:
        heading = m.group(0).strip()
        return GateIssue(
            "late_takeaways",
            f'"{heading}" must not appear in the article body. '
            "Key takeaways belong only in the ## Key takeaways block at the top — "
            "not as ## Summary and not repeated later. Merge into the opening block.",
        )
    return None


def check_word_count(
    article: str,
    target: int | None,
    *,
    spec: editorial_input.WordCountSpec | None = None,
) -> tuple[GateIssue | None, int]:
    words = editorial_input.count_article_words(article)
    if spec is not None:
        low, high = spec.bounds()
        if words < low or words > high:
            return GateIssue("word_count", spec.gate_message(words)), words
        return None, words
    if not target:
        return None, words
    low, high = editorial_input.word_count_bounds(target)
    if words < low or words > high:
        return (
            GateIssue(
                "word_count",
                f"Body word count is {words:,}; required {low:,}–{high:,} "
                f"(target {target:,}, FAQ excluded).",
            ),
            words,
        )
    return None, words


def replace_lede_prose(article: str, new_prose: str) -> str:
    """Replace only the Key takeaways prose between the opening H2 and the hero image."""
    text = (article or "").replace("\r\n", "\n")
    if not text.strip():
        return article
    h1 = _H1.search(text)
    if not h1:
        return article
    after_h1_start = h1.end()
    after_h1 = text[after_h1_start:]
    h2s = list(_H2.finditer(after_h1))
    if not h2s or not _OPENING_TAKEAWAYS_H2.match(h2s[0].group(0).strip()):
        return article
    zone_end = h2s[1].start() if len(h2s) > 1 else len(after_h1)
    zone = after_h1[h2s[0].end() : zone_end]
    img = _IMAGE_MD.search(zone)
    prose_new = (new_prose or "").strip()
    new_zone = f"\n\n{prose_new}\n\n"
    if img:
        new_zone += zone[img.start() :]
    rebuilt_after = after_h1[: h2s[0].end()] + new_zone + after_h1[zone_end:]
    return text[:after_h1_start] + rebuilt_after


def _deterministic_lede_fit(prose: str) -> str:
    """Fit takeaways into LEDE_MIN–LEDE_MAX without inventing claims."""
    bullets = [m.group(0) for m in re.finditer(r"^[-*+]\s+.+$", prose or "", re.M)]
    if not bullets:
        tokens = _word_tokens(prose)
        if len(tokens) > LEDE_MAX_WORDS:
            return " ".join(tokens[:LEDE_MAX_WORDS])
        return (prose or "").strip()

    def _bullet_text(line: str) -> str:
        return re.sub(r"^[-*+]\s+", "", line).strip()

    bodies = [_bullet_text(b) for b in bullets]
    # Too long: trim trailing filler from the longest bullets, keep digits/claims.
    guard = 0
    while len(_word_tokens("\n".join(f"- {b}" for b in bodies))) > LEDE_MAX_WORDS and guard < 80:
        guard += 1
        longest_i = max(range(len(bodies)), key=lambda i: len(_word_tokens(bodies[i])))
        words = bodies[longest_i].split()
        if len(words) <= 4:
            if len(bodies) > TAKEAWAY_BULLET_MIN:
                bodies.pop(longest_i)
            else:
                break
            continue
        # Drop a trailing clause after comma/em-dash when present; else last non-digit word.
        joined = bodies[longest_i]
        cut = re.split(r"\s*[,—–-]\s+", joined)
        if len(cut) > 1 and len(_word_tokens(cut[-1])) <= 8:
            bodies[longest_i] = " ".join(cut[:-1]).rstrip(" ,;:")
            continue
        while words and not re.search(r"\d", words[-1]):
            words.pop()
            break
        if not words:
            break
        bodies[longest_i] = " ".join(words).rstrip(" ,;:")

    # Too short: keep claims; lightly expand phrasing only by restoring punctuation spacing.
    text = "\n".join(f"- {b.strip()}" for b in bodies if b.strip())
    n = len(_word_tokens(text))
    if n < LEDE_MIN_WORDS and bodies:
        # Merge cannot invent facts — leave as-is for LLM or report.
        return text
    return text


def repair_lede_takeaways(
    article: str,
    *,
    lang: str | None = None,
    allow_llm: bool = True,
) -> tuple[str, str | None]:
    """Rewrite only the Key takeaways block to LEDE_MIN–LEDE_MAX. No new facts."""
    prose = extract_lede_text(article)
    if not prose.strip():
        return article, None
    before = len(_word_tokens(prose))
    if LEDE_MIN_WORDS <= before <= LEDE_MAX_WORDS:
        return article, None

    preferred = editorial_input.key_takeaways_heading_for_language(lang or "en")
    fitted = _deterministic_lede_fit(prose)
    after_det = len(_word_tokens(fitted))
    text = replace_lede_prose(article, fitted) if fitted.strip() else article

    if LEDE_MIN_WORDS <= after_det <= LEDE_MAX_WORDS:
        note = f"lede_length repair (deterministic): {before} → {after_det} words"
        logger.info("%s", note)
        return text, note

    if not allow_llm:
        note = (
            f"lede_length repair attempted (deterministic only): {before} → {after_det} "
            f"(required {LEDE_MIN_WORDS}-{LEDE_MAX_WORDS})"
        )
        logger.info("%s", note)
        return text, note

    try:
        from .integrations import anthropic as claude

        prompt = (
            f"Rewrite ONLY this {preferred} bullet list so it has "
            f"{LEDE_MIN_WORDS}-{LEDE_MAX_WORDS} words total.\n"
            "Rules:\n"
            f"- Keep every claim and every number; do not invent new facts.\n"
            f"- Keep {TAKEAWAY_BULLET_MIN}-{TAKEAWAY_BULLET_MAX} markdown bullets.\n"
            "- Output ONLY the bullet list (no heading, no image, no extra prose).\n\n"
            f"---TAKEAWAYS---\n{extract_lede_text(text)}\n"
        )
        rewritten = claude.chat_complete(
            "You are a careful editorial assistant. Compress or rephrase without new facts.",
            prompt,
            step_label="hard gate lede repair",
            max_tokens=400,
            temperature=0.2,
        ).strip()
        if rewritten:
            # Strip accidental heading / fences
            rewritten = re.sub(r"^```(?:markdown)?\s*", "", rewritten)
            rewritten = re.sub(r"\s*```$", "", rewritten)
            rewritten = re.sub(r"^##\s+.+\n+", "", rewritten).strip()
            n = len(_word_tokens(rewritten))
            if n > 0:
                text = replace_lede_prose(text, rewritten)
                after = len(_word_tokens(extract_lede_text(text)))
                note = f"lede_length repair (llm): {before} → {after} words"
                logger.info("%s", note)
                return text, note
    except Exception:
        logger.exception("lede_length LLM repair failed")

    after = len(_word_tokens(extract_lede_text(text)))
    note = (
        f"lede_length repair incomplete: {before} → {after} "
        f"(required {LEDE_MIN_WORDS}-{LEDE_MAX_WORDS})"
    )
    logger.info("%s", note)
    return text, note


def _normalize_phrase(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _phrase_tokens(phrase: str) -> list[str]:
    """Keyword tokens using the same rules as body prose (punctuation ignored)."""
    return [w.lower() for w in _word_tokens(phrase)]


def _plain_keyword(primary: str) -> str:
    return " ".join(_word_tokens(primary or ""))


def _count_phrase_in_words(words: list[str], phrase: str) -> int:
    """Count non-overlapping occurrences of phrase token sequence in word list."""
    needle = _phrase_tokens(phrase)
    if not needle:
        return 0
    n = len(needle)
    hay = [w.lower() for w in words]
    count = 0
    i = 0
    while i <= len(hay) - n:
        if hay[i : i + n] == needle:
            count += 1
            i += n
        else:
            i += 1
    return count


def _body_prose_for_keyword(article: str) -> str:
    """Body prose used for the first-100 keyword scan.

    H1 and other headings do not count. FAQ is excluded.
    """
    body = faq_schema.strip_faq_section(article)
    body_no_h1 = _H1.sub("", body, count=1)
    return re.sub(r"^#{1,6}\s+.*$", "", body_no_h1, flags=re.MULTILINE)


def _keyword_counts(article: str, primary: str) -> tuple[int, int]:
    tokens = _word_tokens(_body_prose_for_keyword(article))
    first = tokens[:FIRST_N_BODY_WORDS]
    rest = tokens[FIRST_N_BODY_WORDS:]
    return (
        _count_phrase_in_words(first, primary),
        _count_phrase_in_words(rest, primary),
    )


def keyword_rule_mode(mode: str | None = None) -> str:
    """Return ``strict`` or ``natural``. Unknown values fall back to config / strict."""
    from . import config

    raw = (mode if mode is not None else getattr(config, "KEYWORD_RULE_MODE", "strict")) or "strict"
    value = str(raw).strip().lower()
    return value if value in ("strict", "natural") else "strict"


def _body_keyword_total(article: str, primary: str) -> tuple[int, int]:
    """Return (exact body matches, body word count) excluding headings/FAQ."""
    tokens = _word_tokens(_body_prose_for_keyword(article))
    return _count_phrase_in_words(tokens, primary), len(tokens)


_LAYOUT_MENTION_RE = re.compile(
    r"(?:keyword|phrase|primary)\s+(?:used|appears?|mentioned|repeated)\s+"
    r"(?:about\s+|around\s+|roughly\s+)?(\d+)\s*(?:[-–—to]+|\s+to\s+)\s*(\d+)\s*"
    r"(?:times|mentions?|uses?)",
    re.IGNORECASE,
)
_LAYOUT_SINGLE_MENTION_RE = re.compile(
    r"(?:keyword|phrase|primary)\s+(?:used|appears?|mentioned|repeated)\s+"
    r"(?:about\s+|around\s+|roughly\s+)?(\d+)\s*(?:times|mentions?|uses?)",
    re.IGNORECASE,
)
_LAYOUT_HEADING_BULLET_RE = re.compile(
    r"(?m)^\s*[-*+]\s*H[1-3]\s*:",
    re.IGNORECASE,
)


def derive_natural_keyword_ceiling(
    body_words: int,
    layout_benchmark: str | None = None,
) -> int:
    """Absolute exact-match ceiling for natural mode.

    Prefer a range parsed from layout/SERP benchmark text; else ~1 mention per
    ~400 body words, clamped to configured min/max.
    """
    from . import config
    import math

    lo = int(getattr(config, "KEYWORD_NATURAL_CEILING_MIN", 3) or 3)
    hi = int(getattr(config, "KEYWORD_NATURAL_CEILING_MAX", 8) or 8)
    if hi < lo:
        hi = lo

    text = (layout_benchmark or "").strip()
    if text:
        m = _LAYOUT_MENTION_RE.search(text)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            mid = max(a, b) if a and b else max(a, b)
            return max(lo, min(hi, mid))
        m = _LAYOUT_SINGLE_MENTION_RE.search(text)
        if m:
            return max(lo, min(hi, int(m.group(1))))
        heads = len(_LAYOUT_HEADING_BULLET_RE.findall(text))
        if heads >= 2:
            # Roughly one natural mention opportunity per major heading, capped.
            return max(lo, min(hi, heads))

    words = max(0, int(body_words or 0))
    if words <= 0:
        return lo
    estimated = int(math.ceil(words / 400.0))
    return max(lo, min(hi, estimated))


def _paragraphs_for_keyword(article: str) -> list[str]:
    prose = _body_prose_for_keyword(article)
    parts = re.split(r"\n\s*\n", prose)
    return [p for p in parts if p.strip()]


def _has_consecutive_keyword_repeat(article: str, primary: str) -> bool:
    """True when the exact phrase repeats back-to-back (or nearly) in one paragraph."""
    needle = _phrase_tokens(primary)
    if not needle:
        return False
    n = len(needle)
    for para in _paragraphs_for_keyword(article):
        words = [w.lower() for w in _word_tokens(para)]
        positions: list[int] = []
        i = 0
        while i <= len(words) - n:
            if words[i : i + n] == needle:
                positions.append(i)
                i += n
            else:
                i += 1
        for a, b in zip(positions, positions[1:]):
            gap = b - (a + n)
            if gap <= 2:
                return True
    return False


def _opening_prose_bounds(article: str) -> tuple[int, int] | None:
    """Character span of the opening prose (Key takeaways, else the first paragraph)."""
    text = (article or "").replace("\r\n", "\n")
    h1 = _H1.search(text)
    if not h1:
        return None
    after = text[h1.end() :]
    h2s = list(_H2.finditer(after))
    if h2s and _OPENING_TAKEAWAYS_H2.match(h2s[0].group(0).strip()):
        zone_rel_start = h2s[0].end()
        zone_rel_end = h2s[1].start() if len(h2s) > 1 else len(after)
        zone = after[zone_rel_start:zone_rel_end]
        img = _IMAGE_MD.search(zone)
        end = h1.end() + zone_rel_start + (img.start() if img else len(zone))
        return h1.end() + zone_rel_start, end
    nxt = _H2.search(after)
    start_rel = re.search(r"\S", after)
    if not start_rel:
        return None
    start = h1.end() + start_rel.start()
    end = h1.end() + nxt.start() if nxt else len(text)
    return start, end


def _keyword_lead(keyword: str) -> str:
    kw = keyword.strip().rstrip(".")
    lower = kw.lower()
    if lower.startswith(("a ", "an ", "the ", "how ", "what ", "why ", "when ", "where ")):
        return kw[0].upper() + kw[1:] if kw[:1].islower() else kw
    article = "an" if lower[:1] in "aeiou" else "a"
    return f"{article} {kw}"


def _weave_keyword_into_line(line: str, keyword: str) -> str:
    m = re.match(r"^(\s*(?:[-*+]|\d+[.)])\s+)(.*)$", line)
    if m:
        prefix, text = m.group(1), m.group(2)
    else:
        m2 = re.match(r"^(\s*)(.*)$", line)
        prefix, text = (m2.group(1), m2.group(2)) if m2 else ("", line)
    rest = text.strip()
    if rest and _count_phrase_in_words(_word_tokens(rest), keyword):
        return line
    lead = _keyword_lead(keyword)
    if rest:
        if rest[0].isupper():
            rest = rest[0].lower() + rest[1:]
        woven = f"For {lead}, {rest}"
    else:
        woven = f"{lead[0].upper() + lead[1:]}."
    return prefix + woven


def _strip_keyword_phrase(text: str, keyword: str) -> str:
    """Remove later exact uses so the opening placement stays the only body use."""
    kw = (keyword or "").strip()
    if not kw:
        return text
    pattern = re.compile(
        r"(?i)\b(?:(?:a|an|the)\s+)?" + re.escape(kw) + r"\b"
    )
    out_lines: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith("!["):
            out_lines.append(line)
            continue
        cleaned = pattern.sub("", line)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r" +([.,;:!?])", r"\1", cleaned)
        cleaned = re.sub(r"\(\s*\)", "", cleaned)
        out_lines.append(cleaned)
    return "\n".join(out_lines)


def _keyword_sentence(phrase: str) -> str:
    lead = phrase.strip()
    if lead and lead[0].islower():
        lead = lead[0].upper() + lead[1:]
    if not lead.endswith("."):
        lead = f"{lead} belongs in the opening of this article."
    return lead


def ensure_primary_keyword_in_first_100(
    article: str,
    primary: str,
    *,
    lang: str | None = None,
    mode: str | None = None,
) -> str:
    """Put the exact primary keyword in the first 100 body words.

    Headings do not count. When the phrase is missing from that window, it is
    woven into the first Key takeaways sentence (or the first paragraph).

    In ``strict`` mode (default), later exact repeats in body prose are removed.
    In ``natural`` mode, later natural repeats are left alone (stuffing is gated
    separately).

    The weaving uses English sentence frames ("For a …"), so it only runs for
    English articles. In any other language the article is left untouched: the
    keyword gate then fails and the model rewrites the sentence so the keyword sits
    inside a grammatically correct sentence (never a pasted-in fragment).
    """
    if (lang or "en").strip().lower() != "en":
        return article
    kw = _plain_keyword(primary)
    if not kw or kw.lower() in ("your target keyword", "not provided"):
        return article
    if not (article or "").strip():
        return article
    strict = keyword_rule_mode(mode) == "strict"

    def _maybe_strip(chunk: str) -> str:
        return _strip_keyword_phrase(chunk, kw) if strict else chunk

    text = article.replace("\r\n", "\n")
    in_first, _in_rest = _keyword_counts(text, kw)
    if in_first >= 1:
        return article
    bounds = _opening_prose_bounds(text)
    if bounds:
        start, end = bounds
        block = text[start:end]
        lines = block.split("\n")
        edited = False
        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped.startswith("![") or stripped.startswith("#"):
                continue
            lines[i] = _weave_keyword_into_line(line, kw)
            edited = True
            head = lines[: i + 1]
            tail = _maybe_strip("\n".join(lines[i + 1 :]))
            lines = head + ([tail] if lines[i + 1 :] else [])
            break
        if edited:
            text = text[:start] + "\n".join(lines) + _maybe_strip(text[end:])
        else:
            sentence = _keyword_sentence(kw)
            text = (
                text[:start]
                + sentence
                + "\n\n"
                + block.lstrip("\n")
                + _maybe_strip(text[end:])
            )
    else:
        sentence = _keyword_sentence(kw)
        h1 = _H1.search(text)
        if h1:
            text = text[: h1.end()] + "\n\n" + sentence + "\n" + text[h1.end() :]
        else:
            text = sentence + "\n\n" + text
    in_first, _in_rest = _keyword_counts(text, kw)
    if in_first >= 1:
        return text
    sentence = _keyword_sentence(kw)
    h1 = _H1.search(text)
    if h1:
        return text[: h1.end()] + "\n\n" + sentence + "\n" + text[h1.end() :]
    return sentence + "\n\n" + text


def check_primary_keyword(
    article: str,
    primary: str,
    *,
    mode: str | None = None,
    layout_benchmark: str | None = None,
) -> GateIssue | None:
    """Return the first blocking primary-keyword issue, or None.

    ``strict`` (default): exact phrase once in the first 100 body words, never again.
    ``natural``: at least once in the first 100; capped natural repeats allowed;
    stuffing and consecutive repeats still fail.
    """
    issues = check_primary_keyword_issues(
        article,
        primary,
        mode=mode,
        layout_benchmark=layout_benchmark,
    )
    return issues[0] if issues else None


def check_primary_keyword_issues(
    article: str,
    primary: str,
    *,
    mode: str | None = None,
    layout_benchmark: str | None = None,
) -> list[GateIssue]:
    kw = (primary or "").strip()
    if not kw or kw.lower() in ("your target keyword", "not provided"):
        return []
    resolved = keyword_rule_mode(mode)
    # Only count keyword occurrences in body prose, not in headings.
    in_first, in_rest = _keyword_counts(article, kw)
    issues: list[GateIssue] = []

    if resolved == "strict":
        if in_first != 1:
            issues.append(
                GateIssue(
                    "keyword_first_100",
                    f'Primary keyword "{kw}" must appear verbatim exactly once in the first '
                    f"{FIRST_N_BODY_WORDS} body words (found {in_first}). "
                    "Headings do not count. Put it in the first Key takeaways sentence.",
                )
            )
        if in_rest > 0:
            issues.append(
                GateIssue(
                    "keyword_repeat",
                    f'Primary keyword "{kw}" is repeated {in_rest} more time(s) after the '
                    f"first {FIRST_N_BODY_WORDS} body words — exact-match body repeats are not allowed.",
                )
            )
        return issues

    # --- natural mode ---
    from . import config

    if in_first < 1:
        issues.append(
            GateIssue(
                "keyword_first_100",
                f'Primary keyword "{kw}" must appear verbatim at least once in the first '
                f"{FIRST_N_BODY_WORDS} body words (found {in_first}). "
                "Headings do not count. Put it in the first Key takeaways sentence.",
            )
        )

    total, body_words = _body_keyword_total(article, kw)
    if _has_consecutive_keyword_repeat(article, kw):
        issues.append(
            GateIssue(
                "keyword_consecutive",
                f'Primary keyword "{kw}" is repeated consecutively in the same paragraph — '
                "that reads as stuffing. Space natural repeats across sections.",
            )
        )

    max_per_1000 = float(getattr(config, "KEYWORD_NATURAL_MAX_PER_1000", 6) or 6)
    if body_words > 0 and total > 0:
        density = total * 1000.0 / body_words
        if density > max_per_1000 + 1e-9:
            issues.append(
                GateIssue(
                    "keyword_stuffing",
                    f'Primary keyword "{kw}" appears {total} time(s) in {body_words} body words '
                    f"({density:.1f} per 1000) — above the natural-mode ceiling of "
                    f"{max_per_1000:g} per 1000 words.",
                )
            )

    ceiling = derive_natural_keyword_ceiling(body_words, layout_benchmark)
    if total > ceiling:
        issues.append(
            GateIssue(
                "keyword_ceiling",
                f'Primary keyword "{kw}" appears {total} time(s) in body prose — above the '
                f"natural-mode ceiling of {ceiling} "
                f"(from layout benchmark or length-based default).",
            )
        )
    return issues


def parse_primary_keyword(*texts: str) -> str:
    for text in texts:
        if not text:
            continue
        m = _PRIMARY_KW_LINE.search(text)
        if m:
            val = m.group(1).strip()
            if val and val.lower() not in ("not provided", "[not provided]"):
                return val
    return ""


def parse_audit_flagged_claims(audit: str) -> list[str]:
    section = _section(audit, r"Flagged\s*/\s*reject list")
    if not section:
        return []
    claims: list[str] = []
    for m in _CLAIM_LINE.finditer(section):
        claim = m.group(1).strip().rstrip("|").strip()
        if len(claim) >= 8:
            claims.append(claim)
    return claims


def parse_audit_approved_faq(audit: str) -> list[str]:
    section = _section(audit, r"Approved FAQ questions")
    if not section:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for m in _APPROVED_FAQ_NUM.finditer(section):
        q = paa_faq.clean_faq_question(m.group(1))
        if not q:
            continue
        key = _norm_q(q)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(q)
    return out


def parse_audit_case_study(audit: str) -> dict:
    section = _section(audit, r"Approved case study")
    if not section:
        return {"status": "", "url": "", "url_check": ""}
    status_m = _STATUS_RE.search(section)
    url_m = _SOURCE_URL_RE.search(section)
    check_m = _URL_CHECK_RE.search(section)
    url = (url_m.group(1).strip().rstrip(".,);]") if url_m else "")
    return {
        "status": (status_m.group(1).upper() if status_m else ""),
        "url": url,
        "url_check": (check_m.group(1).upper() if check_m else ""),
    }


def parse_pipeline_fail_urls(*texts: str) -> list[str]:
    """URLs marked [FAIL] in pipeline URL verification sections."""
    fails: list[str] = []
    for text in texts:
        for m in re.finditer(
            r"\[FAIL\]\s*`?(https?://[^`\s]+)`?", text or "", re.IGNORECASE
        ):
            fails.append(m.group(1).rstrip(".,);]"))
    return fails


def _section(text: str, heading_pat: str) -> str:
    if not text:
        return ""
    m = re.search(
        rf"##\s+{heading_pat}.*?\n(.*?)(?=\n##\s+|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    return m.group(1).strip() if m else ""


def check_flagged_claims(article: str, claims: list[str]) -> list[GateIssue]:
    issues: list[GateIssue] = []
    hay = _normalize_phrase(faq_schema.strip_faq_section(article))
    for claim in claims:
        needle = _normalize_phrase(claim)
        if len(needle) < 12:
            continue
        # Require a substantial substring match (first 48 chars) to reduce false positives
        probe = needle[:48] if len(needle) > 48 else needle
        if probe in hay:
            issues.append(
                GateIssue(
                    "flagged_claim",
                    f'Research-audit FLAGGED claim appears in article: "{claim[:80]}"',
                )
            )
    return issues


def check_case_study_urls(article: str, audit: str, case_study_raw: str) -> list[GateIssue]:
    issues: list[GateIssue] = []
    meta = parse_audit_case_study(audit)
    fail_urls = set(parse_pipeline_fail_urls(audit, case_study_raw))
    article_urls = set(url_verify.extract_http_urls(article, limit=50))

    for url in article_urls & fail_urls:
        issues.append(
            GateIssue(
                "fail_url",
                f"Article links to a pipeline FAIL URL (unreachable/rejected): {url}",
            )
        )

    status = meta.get("status") or ""
    approved_url = (meta.get("url") or "").rstrip("/")
    url_check = meta.get("url_check") or ""

    if status.startswith("NO APPROVED"):
        # If audit forbids a case study, don't require one — but still block FAIL urls above.
        return issues

    if status == "APPROVED" and approved_url:
        if url_check == "FAIL":
            issues.append(
                GateIssue(
                    "case_study_url_fail",
                    f"Approved case study URL failed verification and must not be used: {approved_url}",
                )
            )
        elif url_check == "OK":
            # If the article mentions a case-study-like narrative with a different URL
            # from case_study_research that isn't the approved one — soft check:
            # only fail if approved URL is missing AND another case-study research URL is present.
            cs_urls = set(url_verify.extract_http_urls(case_study_raw, limit=20))
            other = (article_urls & cs_urls) - {approved_url, approved_url + "/"}
            # normalize trailing slash
            normalized_article = {u.rstrip("/") for u in article_urls}
            if approved_url.rstrip("/") not in normalized_article and other:
                issues.append(
                    GateIssue(
                        "case_study_wrong_url",
                        "Article cites a case-study research URL that is not the "
                        f"audit-approved OK URL ({approved_url}).",
                    )
                )
    return issues


def _norm_q(q: str) -> str:
    return re.sub(r"[^\w\s]", "", _normalize_phrase(q))


def check_faq(
    article: str,
    *,
    require_faq: bool,
    approved_faq: list[str],
    paa_bank: list[str],
) -> list[GateIssue]:
    if not require_faq:
        return []
    pairs = faq_schema.extract_faq_pairs(article)
    issues: list[GateIssue] = []
    allowed = approved_faq or paa_bank
    min_n = 2
    if allowed:
        min_n = min(5, max(2, len(allowed)))
    else:
        min_n = 5

    if len(pairs) < min_n:
        issues.append(
            GateIssue(
                "faq_count",
                f"FAQ has {len(pairs)} question(s); need at least {min_n}.",
            )
        )

    if allowed:
        allowed_norm = [_norm_q(q) for q in allowed]
        for q, _a in pairs:
            nq = _norm_q(q)
            if not any(
                nq == aq or nq in aq or aq in nq
                for aq in allowed_norm
                if aq
            ):
                issues.append(
                    GateIssue(
                        "faq_unapproved",
                        f'FAQ question not in approved/PAA bank: "{q[:90]}"',
                    )
                )

    for q, a in pairs:
        n = _answer_sentence_count(a)
        words = faq_schema.faq_answer_word_count(a)
        lines = len([ln for ln in (a or "").splitlines() if ln.strip()]) or n
        if (
            n < FAQ_ANSWER_MIN_SENTENCES
            or n > FAQ_ANSWER_MAX_SENTENCES
            or lines > FAQ_ANSWER_MAX_SENTENCES
            or words > faq_schema.FAQ_ANSWER_MAX_WORDS
        ):
            issues.append(
                GateIssue(
                    "faq_answer_length",
                    f'FAQ answer for "{q[:70]}" is {n} sentence(s) / {lines} line(s) / '
                    f"{words} words; need {FAQ_ANSWER_MIN_SENTENCES}-{FAQ_ANSWER_MAX_SENTENCES} "
                    f"sentences in one paragraph (max {faq_schema.FAQ_ANSWER_MAX_WORDS} words, "
                    "no bullets). "
                    "Hit the article word count in body sections, not FAQ.",
                )
            )
    return issues


_FAQ_LANGS = frozenset({"en", "fr", "de", "es", "it"})
_FAQ_MAX_QUESTIONS = 7


def _detect_faq_language(
    article: str,
    *,
    lang_hint: str = "",
    questions: list[str] | None = None,
) -> str:
    hint = (lang_hint or "").strip().lower()
    if hint in _FAQ_LANGS and hint != "en":
        return hint
    sections = faq_schema.extract_faq_sections(article or "")
    if sections:
        heading = sections[0][0].lower()
        if "fréquent" in heading or "foire aux" in heading:
            return "fr"
        if "häufig" in heading:
            return "de"
        if "preguntas" in heading:
            return "es"
        if "domande" in heading:
            return "it"
    sample = " ".join(questions or [])
    if not sample and sections:
        sample = " ".join(q for _h, pairs in sections for q, _a in pairs)
    low = sample.lower()
    if re.search(
        r"\b(comment|pourquoi|quel(?:le)?s?|combien|quand|où|est-ce|d['’]|qu['’])\b"
        r"|[àâäéèêëïîôùûüç]",
        low,
    ):
        return "fr"
    if hint in _FAQ_LANGS:
        return hint
    return "en"


def _looks_wrong_faq_lang(answer: str, lang: str) -> bool:
    """True when an answer is clearly not in the article FAQ language."""
    text = (answer or "").strip()
    if not text or lang == "en":
        return False
    low = text.lower()
    if lang == "fr":
        has_fr = bool(
            re.search(
                r"\b(le|la|les|des|une|pour|avec|dans|vous|votre|cela|commencez|"
                r"préparez|ajoutez|selon)\b|[àâäéèêëïîôùûüç]",
                low,
            )
        )
        has_en = bool(
            re.search(
                r"\b(the|and|with|your|start|depends|review|before|tools|task)\b",
                low,
            )
        )
        return has_en and not has_fr
    return False


_FAQ_TOKEN_RE = re.compile(r"[a-zà-ÿ']{3,}", re.I)
_FAQ_STOPWORDS = frozenset(
    """
    a ai aie aient aies ait alors au aucun aussi autre aux avec avoir beaucoup
    c ceci cela celle celles celui ce ces cet cette ceux ci comme comment dans
    de des du elle elles en encore est et eux faire font etre ici il ils je la
    le les leur leurs lui ma mais me meme mes moi mon ne ni notre nous on ou
    par pas peu pour qu que quel quelle lesquelles lesquels qui sa sans se ses
    soi son sont sous suis sur ta te tes toi ton tu un une vos votre vous y
    dit doit peuvent peut plus tres bien tout tous toute toutes donc car si
    lorsque quand pourquoi dont lequel plusieur plusieurs
    the a an and or to of in for on with is are was were be this that it you
    your not but from they their have has had can will
    """.split()
)


def _fold_faq_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _faq_content_tokens(text: str) -> set[str]:
    folded = _fold_faq_text(text)
    return {
        word
        for word in _FAQ_TOKEN_RE.findall(folded)
        if word not in _FAQ_STOPWORDS and len(word) >= 3
    }


def _faq_answers_question(question: str, answer: str) -> bool:
    """True when the answer shares enough content words with the question."""
    q_tokens = _faq_content_tokens(question)
    a_tokens = _faq_content_tokens(answer)
    if not q_tokens:
        return True
    overlap = q_tokens & a_tokens
    if len(overlap) >= 2:
        return True
    if len(overlap) == 1 and (len(q_tokens) <= 4 or len(overlap) / len(q_tokens) >= 0.2):
        return True
    for qword in q_tokens:
        stem = qword[:4] if len(qword) >= 4 else qword
        if any(
            aword.startswith(stem) or qword.startswith(aword[:4])
            for aword in a_tokens
            if len(aword) >= 4
        ):
            return True
    return False


def _detect_answer_lang(text: str) -> dict[str, float]:
    """ISO language probabilities from langdetect, or {} if unavailable."""
    sample = (text or "").strip()
    if len(sample) < 20:
        return {}
    try:
        from langdetect import DetectorFactory, detect_langs

        DetectorFactory.seed = 0
        return {item.lang: float(item.prob) for item in detect_langs(sample)}
    except Exception:
        return {}


def _faq_answer_not_french(answer: str) -> bool:
    """Cheap language check: langdetect first, regex fallback."""
    scores = _detect_answer_lang(answer)
    if scores:
        fr = scores.get("fr", 0.0)
        top = max(scores.values())
        if fr >= 0.65:
            return False
        if fr < 0.35 or top > fr + 0.15:
            return True
        return fr < 0.5
    return _looks_wrong_faq_lang(answer, "fr")


def _faq_fail_needs_llm(reason: str) -> bool:
    """Language / on-topic cheap fails can be confirmed by the model; structural fails cannot."""
    low = (reason or "").lower()
    return any(
        token in low
        for token in (
            "pas en français",
            "not french",
            "ne répond pas",
            "hors sujet",
            "off-topic",
        )
    )


def _expected_faq_questions(article: str, allowed: list[str]) -> list[str]:
    """Questions the FAQ must contain: the approved/PAA bank, else what the article has."""
    questions: list[str] = []
    seen: set[str] = set()
    source = list(allowed or [])
    if not source:
        source = [q for q, _a in faq_schema.extract_faq_pairs(article or "")]
    for raw in source:
        q = paa_faq.clean_faq_question(raw)
        if not q:
            continue
        key = _norm_q(q)
        if not key or key in seen:
            continue
        seen.add(key)
        questions.append(q if q.endswith("?") else f"{q}?")
        if len(questions) >= _FAQ_MAX_QUESTIONS:
            break
    return questions


def _existing_answers(
    article: str, questions: list[str], faq_lang: str
) -> list[str]:
    """Answer already in the article for each question ('' when none is usable).

    Matches by question wording, then by position when the wording drifted. An answer
    that is clearly in the wrong language is dropped so it gets regenerated, never
    reused and never replaced by stock text.
    """
    pairs = faq_schema.extract_faq_pairs(article)
    answers: list[str] = []
    for idx, q in enumerate(questions):
        nq = _norm_q(q)
        answer = ""
        for existing_q, existing_a in pairs:
            en = _norm_q(existing_q)
            if nq and en and (nq == en or nq in en or en in nq):
                answer = existing_a
                break
        if not answer and idx < len(pairs):
            answer = pairs[idx][1]
        if answer and faq_lang != "en" and _looks_wrong_faq_lang(answer, faq_lang):
            answer = ""
        answers.append(faq_schema.trim_faq_answer(answer) if answer else "")
    return answers


def align_faq_to_allowed(
    article: str,
    allowed: list[str],
    *,
    lang: str = "",
) -> str:
    """Use the approved / PAA bank wording for FAQ questions.

    Questions without a usable answer are left out. Nothing is invented here: the
    FAQ quality step regenerates the missing answers with the model.
    """
    questions = _expected_faq_questions(article, allowed)
    if not questions or not (article or "").strip():
        return article
    faq_lang = _detect_faq_language(article, lang_hint=lang, questions=questions)
    answers = _existing_answers(article, questions, faq_lang)
    sections = faq_schema.extract_faq_sections(article)
    heading = (
        sections[0][0]
        if sections
        else editorial_input.faq_heading_for_language(faq_lang)
    )
    pairs = [(q, a) for q, a in zip(questions, answers) if a]
    if not pairs:
        return article
    return faq_schema.insert_faq_block(article, pairs, heading=heading)


# ---------------------------------------------------------------------------
# FAQ quality: every answer is in the article language AND answers its question.
# Anything else is regenerated (retries), never replaced by default text.
# ---------------------------------------------------------------------------


def _faq_answer_problem(question: str, answer: str, faq_lang: str, glossary) -> str:
    """Cheap reason an FAQ answer is unusable ('' when it passes).

    French answers are checked with glossary scan, langdetect, and keyword overlap.
    The LLM judge is only used later to confirm language / on-topic failures.
    """
    if not (answer or "").strip():
        return "réponse manquante" if faq_lang == "fr" else "missing answer"
    sentences = _answer_sentence_count(answer)
    if sentences < FAQ_ANSWER_MIN_SENTENCES:
        return (
            "réponse trop courte (2 à 4 phrases attendues)"
            if faq_lang == "fr"
            else "answer too short (2-4 sentences required)"
        )
    if faq_lang != "fr":
        return ""
    found = french_language.scan_french(
        f"{question}\n{answer}", glossary=glossary, spelling=False
    )
    found = french_language.blocking_issues(found)
    if found:
        return "; ".join(i.message() for i in found[:3])
    if _faq_answer_not_french(answer):
        return "réponse pas en français"
    if not _faq_answers_question(question, answer):
        return "ne répond pas à la question (hors sujet)"
    return ""


def _parse_json_payload(raw: str):
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    for opener, closer in (("[", "]"), ("{", "}")):
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError("model reply is not valid JSON")


def _llm_json(system: str, user: str, *, label: str, max_tokens: int, temperature: float):
    """Call the model and parse JSON. Retry; raise when every attempt fails."""
    from . import config
    from .integrations import anthropic as claude

    attempts = config.QUALITY_RETRY_ATTEMPTS
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            raw = claude.chat_complete(
                system,
                user,
                step_label=f"{label} (essai {attempt + 1})",
                max_tokens=max_tokens,
                temperature=temperature,
            )
            return _parse_json_payload(raw)
        except ValueError as e:
            last = e
            logger.warning("%s: unusable reply (attempt %s/%s): %s", label, attempt + 1, attempts, e)
    raise RuntimeError(f"{label}: no usable reply after {attempts} attempts: {last}")


def _judge_faq_answers(
    questions: list[str],
    answers: list[str],
    indexes: list[int],
    *,
    faq_lang: str,
    glossary,
) -> dict[int, str]:
    """LLM confirmation for answers that already failed a cheap language/on-topic check.

    Returns ``{index: reason}`` for the answers the model still rejects.
    """
    if not indexes:
        return {}
    items = [
        {"n": i + 1, "question": questions[i], "reponse": answers[i]} for i in indexes
    ]
    system = (
        "Vous êtes un relecteur éditorial francophone, strict et factuel. "
        f"{french_language.FRENCH_RULE}\n"
        "Pour chaque entrée de FAQ, jugez deux points :\n"
        "1. en_francais : la question ET la réponse sont entièrement en français "
        "(aucun mot anglais, hors noms propres et marques).\n"
        "2. repond : la réponse répond directement et précisément à la question posée. "
        "Faux si elle est générique, hors sujet, évasive ou si elle pourrait convenir à "
        "n'importe quelle autre question.\n"
        "Répondez uniquement par un tableau JSON, sans texte autour : "
        '[{"n": 1, "en_francais": true, "repond": true, "raison": "..."}]. '
        "Une entrée par numéro reçu."
    )
    user = (
        "Entrées de FAQ à juger :\n"
        + json.dumps(items, ensure_ascii=False, indent=2)
    )
    payload = _llm_json(
        system, user, label="Contrôle des réponses de FAQ", max_tokens=2000, temperature=0.0
    )
    if isinstance(payload, dict):
        payload = payload.get("resultats") or payload.get("results") or [payload]
    verdicts = {int(v.get("n", 0)): v for v in payload if isinstance(v, dict)}
    failed: dict[int, str] = {}
    for i in indexes:
        verdict = verdicts.get(i + 1)
        if verdict is None:
            failed[i] = "aucun verdict reçu"
            continue
        reasons = []
        if verdict.get("en_francais") is not True:
            reasons.append("pas entièrement en français")
        if verdict.get("repond") is not True:
            reasons.append("ne répond pas à la question")
        if reasons:
            extra = str(verdict.get("raison") or "").strip()
            failed[i] = ", ".join(reasons) + (f" ({extra})" if extra else "")
    return failed


def _regenerate_faq_answers(
    article: str,
    questions: list[str],
    answers: list[str],
    bad: dict[int, str],
    *,
    faq_lang: str,
    glossary,
) -> dict[int, tuple[str, str]]:
    """Regenerate the failing answers. Returns ``{index: (question, answer)}``."""
    from . import config

    context = faq_schema.strip_faq_section(article).strip()[:9000]
    language_label = editorial_input.language_label_for_code(faq_lang)
    items = [
        {
            "n": i + 1,
            "question": questions[i],
            "ancienne_reponse": answers[i],
            "probleme": reason,
        }
        for i, reason in sorted(bad.items())
    ]
    if faq_lang == "fr":
        system = (
            "Vous êtes un rédacteur web francophone expert. "
            f"{french_language.FRENCH_RULE}\n"
            "Vous rédigez des réponses de FAQ qui répondent vraiment à la question.\n"
            "Règles :\n"
            "- Chaque réponse est un seul paragraphe de 2 à 4 phrases (70 mots au maximum), "
            "sans puces ni liste.\n"
            "- La première phrase répond directement à la question ; les suivantes "
            "précisent ou nuancent.\n"
            "- Appuyez-vous sur l'article fourni. N'inventez ni chiffre, ni prix, ni marque, "
            "ni source.\n"
            "- Aucun mot anglais. Mots interdits et remplacements :\n"
            + french_language._banned_lines(glossary)
            + "\n- Termes de marque exacts : "
            + (" / ".join(glossary.brand_terms) or "(aucun)")
            + ".\n"
            "- Gardez la question telle quelle, sauf si elle contient un mot anglais : "
            "dans ce cas, traduisez-la en français naturel.\n"
            "Répondez uniquement par un objet JSON, sans texte autour : "
            '{"1": {"question": "...", "reponse": "..."}, "2": {...}}, avec les numéros reçus.'
        )
        user = (
            "---ARTICLE (sans la FAQ)---\n"
            f"{context}\n---FIN DE L'ARTICLE---\n\n"
            "Entrées de FAQ à rédiger ou à corriger :\n"
            + json.dumps(items, ensure_ascii=False, indent=2)
        )
    else:
        system = (
            f"You are an expert web writer. Write every FAQ answer in {language_label}. "
            "Each answer directly answers its question as one paragraph of 2-4 sentences "
            f"(max {faq_schema.FAQ_ANSWER_MAX_WORDS} words), no bullets. Use the article as "
            "the source; do not invent numbers, prices, brands or sources. Keep the "
            "question as given. Reply with ONLY a JSON object: "
            '{"1": {"question": "...", "reponse": "..."}, "2": {...}} using the numbers received.'
        )
        user = (
            f"---ARTICLE (without FAQ)---\n{context}\n---END ARTICLE---\n\n"
            "FAQ entries to write or fix:\n" + json.dumps(items, ensure_ascii=False, indent=2)
        )
    payload = _llm_json(
        system,
        user,
        label="Régénération des réponses de FAQ",
        max_tokens=int(getattr(config, "FAQ_REPAIR_MAX_TOKENS", 1800) or 1800),
        temperature=0.3,
    )
    if not isinstance(payload, dict):
        raise RuntimeError("FAQ regeneration reply must be a JSON object")
    out: dict[int, tuple[str, str]] = {}
    for key, value in payload.items():
        try:
            idx = int(key) - 1
        except (TypeError, ValueError):
            continue
        if idx not in bad or not isinstance(value, dict):
            continue
        answer = str(value.get("reponse") or value.get("answer") or "").strip()
        question = paa_faq.clean_faq_question(str(value.get("question") or "")) or questions[idx]
        if answer:
            out[idx] = (question, faq_schema.trim_faq_answer(answer))
    return out


def ensure_faq_quality(
    article: str,
    *,
    allowed: list[str],
    lang: str = "",
    allow_llm: bool = True,
    glossary=None,
) -> tuple[str, list[GateIssue], list[str]]:
    """Make every FAQ answer present, in the article language, and on-topic.

    Failing answers are regenerated up to ``QUALITY_RETRY_ATTEMPTS`` times
    (answers only — never the article). Returns
    ``(article, blocking issues still open, final question list)``. No default text
    is ever inserted.
    """
    from . import config

    questions = _expected_faq_questions(article, allowed)
    if not questions or not (article or "").strip():
        return article, [], list(allowed or [])
    faq_lang = _detect_faq_language(article, lang_hint=lang, questions=questions)
    glossary = glossary or french_language.Glossary()
    judge = (
        allow_llm
        and faq_lang == "fr"
        and config.FRENCH_QA_ENABLED
        and config.FRENCH_FAQ_LLM_CHECK
    )
    sections = faq_schema.extract_faq_sections(article)
    heading = (
        sections[0][0] if sections else editorial_input.faq_heading_for_language(faq_lang)
    )
    answers = _existing_answers(article, questions, faq_lang)
    if faq_lang == "fr":
        answers = [
            french_language.apply_glossary_replacements(a, glossary) if a else a
            for a in answers
        ]
        pairs = [(q, a) for q, a in zip(questions, answers) if a]
        if pairs:
            article = faq_schema.insert_faq_block(article, pairs, heading=heading)
    attempts = config.QUALITY_RETRY_ATTEMPTS
    bad: dict[int, str] = {}

    for attempt in range(attempts + 1):
        bad = {}
        for i, (q, a) in enumerate(zip(questions, answers)):
            problem = _faq_answer_problem(q, a, faq_lang, glossary)
            if problem:
                bad[i] = problem
        if judge and bad:
            confirm_idx = [i for i, reason in bad.items() if _faq_fail_needs_llm(reason)]
            if confirm_idx:
                confirmed = _judge_faq_answers(
                    questions,
                    answers,
                    confirm_idx,
                    faq_lang=faq_lang,
                    glossary=glossary,
                )
                for i in confirm_idx:
                    if i in confirmed:
                        bad[i] = confirmed[i]
                    else:
                        bad.pop(i, None)
        if not bad or not allow_llm or attempt == attempts:
            break
        logger.warning(
            "FAQ quality: regenerating %s answer(s) (attempt %s/%s): %s",
            len(bad),
            attempt + 1,
            attempts,
            "; ".join(f"Q{i + 1}: {r}" for i, r in sorted(bad.items())),
        )
        fixed = _regenerate_faq_answers(
            article, questions, answers, bad, faq_lang=faq_lang, glossary=glossary
        )
        for i, (new_q, new_a) in fixed.items():
            questions[i] = new_q
            answers[i] = new_a
        # An answer that failed must not survive just because it exists.
        for i in bad:
            if i not in fixed:
                answers[i] = ""
        # Questions without a usable answer are left out until they are regenerated.
        pairs = [(q, a) for q, a in zip(questions, answers) if a]
        if pairs:
            article = faq_schema.insert_faq_block(article, pairs, heading=heading)

    issues = [
        GateIssue(
            "faq_answer_invalid",
            f'FAQ answer for "{questions[i][:70]}" is not usable after {attempts} '
            f"regeneration attempt(s): {reason}",
        )
        for i, reason in sorted(bad.items())
    ]
    if not bad:
        pairs = [(q, a) for q, a in zip(questions, answers) if a]
        if pairs:
            article = faq_schema.insert_faq_block(article, pairs, heading=heading)
    return article, issues, questions


def check_form_internal_links(
    article: str, links: list[dict[str, str]] | None
) -> list[GateIssue]:
    """Require article-form Internal Links (URLs/paths) to appear as markdown links."""
    missing = editorial_input.missing_form_internal_links(article, links)
    if not missing:
        return []
    required = [item for item in (links or []) if (item.get("href") or "").strip()]
    # Cap so a long paste does not become an impossible gate.
    need = min(len(required), 4)
    placed = len(required) - len(missing)
    if placed >= need:
        return []
    listed = "; ".join(
        f"{item.get('title') or 'page'} → {item.get('href')}" for item in missing[:4]
    )
    return [
        GateIssue(
            "form_internal_link",
            "Article is missing editor-provided internal links from the article form. "
            f"Weave these mid-sentence with 2–3 word anchors: {listed}",
        )
    ]


def check_french_language(
    article: str, *, lang: str | None = None, glossary=None
) -> list[GateIssue]:
    """English words, banned words, placeholders and spelling errors in a French article."""
    from . import config

    if (lang or "").lower() != "fr" or not config.FRENCH_QA_ENABLED:
        return []
    issues = french_language.scan_french(
        article,
        glossary=glossary,
        spelling=config.FRENCH_SPELLCHECK_ENABLED,
    )
    return [GateIssue(i.code, i.message()) for i in french_language.blocking_issues(issues)[:25]]


def check_image_alt(article: str) -> list[GateIssue]:
    """Every image has a meaningful alt text (3+ words) without any hyphen."""
    return [
        GateIssue(
            "image_alt",
            f'Alt text of an image is not usable ({p.reason}): "{p.alt[:80]}". '
            "Write one descriptive phrase of 8 to 15 words, without hyphen or dash.",
        )
        for p in image_alt.find_alt_problems(article)
    ]


def check_french_sentence_style(article: str, *, lang: str | None = None) -> list[GateIssue]:
    """French readability: ≥30% of sentences carry a transition word, and no three
    sentences in a row start with the same word."""
    if (lang or "").lower() != "fr":
        return []
    from . import writing_format_lint as lint

    report = lint.LintReport(stage="draft")
    lint._lint_transition_words(article, report, lang="fr")
    lint._lint_repeated_starts(article, report, lang="fr")
    issues: list[GateIssue] = []
    for v in report.violations:
        code = "transition_words" if v.code == "TRANSITION_WORDS" else "repeated_sentence_start"
        issues.append(GateIssue(code, v.message if not v.excerpt else f"{v.message} ({v.excerpt})"))
    return issues


def evaluate_article_gates(
    article_md: str,
    *,
    primary_keyword: str = "",
    word_target: int | None = None,
    word_count_spec: editorial_input.WordCountSpec | None = None,
    research_audit: str = "",
    case_study_research: str = "",
    paa_faq_research: str = "",
    require_faq: bool = True,
    form_internal_links: list[dict[str, str]] | None = None,
    stage: str = "draft",
    lang: str | None = None,
    glossary=None,
    faq_question_bank: list[str] | None = None,
    layout_benchmark: str = "",
    keyword_mode: str | None = None,
) -> GateReport:
    article = _article_body(article_md, stage=stage)
    report = GateReport(primary_keyword=(primary_keyword or "").strip())
    if word_count_spec is not None:
        report.word_count_low = word_count_spec.low
        report.word_count_high = word_count_spec.high
    elif word_target:
        lo, hi = editorial_input.word_count_bounds(word_target)
        report.word_count_low = lo
        report.word_count_high = hi

    if not article.strip():
        report.issues.append(GateIssue("empty", "Article body is empty."))
        return report

    lede_issue = check_lede(article, lang=lang)
    if lede_issue:
        report.issues.append(lede_issue)
        report.lede_words = len(_word_tokens(extract_lede_text(article))) or None
    else:
        report.lede_words = len(_word_tokens(extract_lede_text(article)))

    bullets_issue = check_takeaways_bullets(article)
    if bullets_issue:
        report.issues.append(bullets_issue)

    report.issues.extend(check_french_structural_headings(article, lang=lang))

    # Block duplicate takeaways / Summary headings anywhere after the opening Key takeaways block.
    takeaway_issue = check_no_late_takeaways(article)
    if takeaway_issue:
        report.issues.append(takeaway_issue)

    wc_issue, words = check_word_count(article, word_target, spec=word_count_spec)
    report.body_words = words
    if wc_issue:
        report.issues.append(wc_issue)

    report.issues.extend(
        check_primary_keyword_issues(
            article,
            report.primary_keyword,
            mode=keyword_mode,
            layout_benchmark=layout_benchmark or None,
        )
    )

    report.issues.extend(check_cited_numbers(article))

    flagged = parse_audit_flagged_claims(research_audit)
    report.issues.extend(check_flagged_claims(article, flagged))

    if research_audit or case_study_research:
        report.issues.extend(
            check_case_study_urls(article, research_audit, case_study_research)
        )

    approved_faq = parse_audit_approved_faq(research_audit)
    paa_bank = paa_faq.extract_recommended_faq_questions(paa_faq_research)
    if faq_question_bank:
        # Questions may have been translated into the article language.
        approved_faq, paa_bank = list(faq_question_bank), []
    faq_issues = check_faq(
        article,
        require_faq=require_faq,
        approved_faq=approved_faq,
        paa_bank=paa_bank,
    )
    report.issues.extend(faq_issues)
    report.faq_count = len(faq_schema.extract_faq_pairs(article))
    report.issues.extend(check_form_internal_links(article, form_internal_links))
    report.issues.extend(check_french_language(article, lang=lang, glossary=glossary))
    report.issues.extend(check_french_sentence_style(article, lang=lang))
    report.issues.extend(check_image_alt(article))
    return report


def check_cta_quality_gates(
    article: str,
    *,
    client_id: str = "",
    cta_href: str | None = None,
) -> list[GateIssue]:
    """CTA count/position/href/generic findings (blocking when marked)."""
    from . import cta_policy
    from .context_extractor import resolve_cta_href

    href = cta_href
    if not href and client_id:
        try:
            href = resolve_cta_href(client_id)
        except Exception:
            href = None
    issues: list[GateIssue] = []
    for finding in cta_policy.check_cta_quality(
        article, cta_href=href, client_id=client_id
    ):
        issues.append(
            GateIssue(
                finding["code"],
                finding["message"],
                blocking=bool(finding.get("blocking")),
            )
        )
    note = cta_policy.lead_gen_fallback_note(client_id=client_id)
    if note:
        issues.append(
            GateIssue("lead_gen_empty", note, blocking=False)
        )
    return issues


def _repair_failing_parts(
    article: str,
    report: GateReport,
    *,
    lang: str = "en",
    glossary=None,
    flagged: list[str] | None = None,
    fail_urls: list[str] | None = None,
    word_target: int | None = None,
    word_count_spec: editorial_input.WordCountSpec | None = None,
    outline: str = "",
    allow_llm: bool = True,
    repair_log: list[str] | None = None,
) -> str:
    """Fix only the failing parts. Never regenerates the full article."""
    from . import writing_format_lint as lint
    from . import word_count_enforce

    text = article or ""
    log = repair_log if repair_log is not None else []
    codes = {i.code for i in report.blocking_issues()}
    if "uncited_number" in codes:
        text = generalize_uncited_numbers(text, lang=lang)
    if fail_urls and codes & {"fail_url", "case_study_url_fail", "case_study_wrong_url"}:
        text = strip_urls_to_anchor(text, fail_urls)
    if flagged and "flagged_claim" in codes:
        text = strip_flagged_claim_sentences(text, flagged)
    if (lang or "").lower() == "fr" and glossary is not None:
        text = french_language.apply_glossary_replacements(text, glossary)
    if codes & {"transition_words", "repeated_sentence_start"}:
        text, _ = lint.apply_deterministic_fixes(text, lang=lang)
    if "lede_length" in codes:
        text, note = repair_lede_takeaways(text, lang=lang, allow_llm=allow_llm)
        if note:
            log.append(note)
    target = word_count_spec.target if word_count_spec else word_target
    if target and "word_count" in codes:
        if word_count_spec is not None:
            low, high = word_count_spec.bounds()
        else:
            low, high = editorial_input.word_count_bounds(int(target))
        current = editorial_input.count_article_words(text)
        if current > high:
            before = current
            text = word_count_enforce.trim_article_by_sections(
                text,
                int(target),
                step_label="Hard gate longest-section trim",
                outline=outline or "",
                max_passes=None,
                low=low,
                high=high,
                spec=word_count_spec,
                prefer_drop_redundant=True,
                repair_log=log,
            )
            after = editorial_input.count_article_words(text)
            if not any(n.startswith("word_count") for n in log):
                log.append(
                    f"word_count trim: {before:,} → {after:,} "
                    f"(bounds {low:,}-{high:,})"
                )
        elif current < low:
            thin = word_count_enforce.outline_thin_sections(text, outline or "")
            if thin:
                note = (
                    f"word_count short: {current:,} < {low:,}; "
                    f"outline sections lacking planned content: {'; '.join(thin)}"
                )
            else:
                note = (
                    f"word_count short: {current:,} < {low:,}; "
                    "no outline section budgets available to name gaps "
                    "(will not invent facts to pad)"
                )
            log.append(note)
            logger.info("%s", note)
    return text


def _replace_stage_body(current: str, new_body: str, *, stage: str) -> str:
    """Put an edited article body back inside draft/final markers when present."""
    body = (new_body or "").strip()
    if not body:
        return current
    if stage == "final" and (
        faq_schema.FINAL_OUTPUT_START in current
        or faq_schema.FINAL_ARTICLE_START in current
    ):
        return faq_schema.replace_final_article_body(current, body)
    if stage == "draft" and "---DRAFT START---" in current.upper():
        return re.sub(
            r"(---DRAFT START---\s*).*?(\s*---DRAFT END---)",
            r"\1" + body + r"\2",
            current,
            count=1,
            flags=re.IGNORECASE | re.DOTALL,
        )
    return body


def enforce_article_gates(
    article_md: str,
    *,
    client_id: str,
    run_id: str,
    stage: str = "draft",
    allow_llm_repair: bool = True,
    raise_on_fail: bool = True,
) -> str:
    """Evaluate hard gates and apply local repairs; flag leftovers for review.

    Mechanical fixes (glossary, numbers, URLs, transitions) run in code. FAQ
    answers and one overweight section may get a targeted LLM pass (capped by
    MAX_REPAIR_PASSES_PER_GATE / MAX_REPAIR_CALLS_PER_RUN). The full article is
    never rewritten. Remaining issues are flagged unless STRICT is on.
    """
    from . import artifacts
    from . import config
    from . import cost_tracking

    if not getattr(config, "HARD_GATES_ENABLED", True):
        return article_md

    # Prefer deterministic fixes; disable LLM repairs when the run budget is spent.
    if allow_llm_repair and cost_tracking.repairs_remaining(client_id, run_id) <= 0:
        allow_llm_repair = False
        cost_tracking.note_budget_skip(
            client_id,
            run_id,
            what="hard_gates LLM repairs skipped (MAX_REPAIR_CALLS_PER_RUN)",
        )
    if allow_llm_repair and not cost_tracking.cost_remaining_ok(client_id, run_id):
        allow_llm_repair = False
        cost_tracking.note_budget_skip(
            client_id,
            run_id,
            what="hard_gates LLM repairs skipped (MAX_COST_PER_ARTICLE)",
        )

    manifest = artifacts.read_run_manifest(client_id, run_id) or {}
    manual = manifest.get("manual_inputs")
    if not isinstance(manual, dict):
        manual = {}
    word_count_spec = editorial_input.word_count_spec_from_manifest(manifest)
    word_target = word_count_spec.target if word_count_spec else None
    require_faq = editorial_input.should_include_faq(manual)

    def _load(step: str) -> str:
        try:
            return artifacts.load_artifact(client_id, run_id, step)
        except FileNotFoundError:
            return ""

    brief = _load("assignment_brief")
    topic_card = _load("topic_card")
    outline = _load("outline")
    # The article-form seed is the main keyword. Topic-card rewrites must not replace it.
    primary = (
        (manual.get("Seed Keyword") or manual.get("seed_keyword") or "").strip()
        or parse_primary_keyword(topic_card, brief)
        or (manual.get("PRIMARY KEYWORD") or "").strip()
    )

    research_audit = _load("research_audit")
    case_study = _load("case_study_research")
    paa = _load("paa_faq_research")
    layout_benchmark_parts: list[str] = []
    try:
        from . import layout_research as layout_mod

        bench_json = layout_mod.load_layout_benchmark(client_id=client_id, run_id=run_id)
        if bench_json:
            layout_benchmark_parts.append(layout_mod.layout_benchmark_as_text(bench_json))
    except Exception:
        pass
    layout_benchmark_parts.extend(
        part
        for part in (
            _load("layout_research"),
            _load("research"),
            _load("serp_research"),
        )
        if (part or "").strip()
    )
    layout_benchmark = "\n\n".join(layout_benchmark_parts)
    form_internal_links = editorial_input.parse_form_internal_links(manual)
    allowed_faq = parse_audit_approved_faq(research_audit) or paa_faq.extract_recommended_faq_questions(
        paa
    )
    had_bank = bool(allowed_faq)
    faq_lang = editorial_input.article_language_from_manual(manual)
    if faq_lang == "en":
        paa_lang = paa_faq.extract_faq_language(paa)
        if paa_lang:
            faq_lang = paa_lang
    glossary = french_language.load_glossary(client_id) if faq_lang == "fr" else None

    faq_issues: list[GateIssue] = []

    flagged_claims = parse_audit_flagged_claims(research_audit)
    fail_urls = parse_pipeline_fail_urls(research_audit, case_study)

    def _correct(body: str) -> str:
        text = image_alt.normalize_image_alts(body)
        text = localize_structural_headings(text, lang=faq_lang)
        text = ensure_takeaways_as_bullets(text)
        if require_faq and allowed_faq:
            text = align_faq_to_allowed(text, allowed_faq, lang=faq_lang)
        text = ensure_primary_keyword_in_first_100(
            text, primary, lang=faq_lang, mode=keyword_rule_mode()
        )
        if faq_lang == "fr" and glossary is not None:
            text = french_language.apply_glossary_replacements(text, glossary)
        text = generalize_uncited_numbers(text, lang=faq_lang)
        if fail_urls:
            text = strip_urls_to_anchor(text, fail_urls)
        if flagged_claims:
            text = strip_flagged_claim_sentences(text, flagged_claims)
        from . import writing_format_lint as lint

        text, _ = lint.apply_deterministic_fixes(text, lang=faq_lang)
        return text

    def _faq_quality(body: str) -> str:
        """Regenerate FAQ answers that are missing, off-language or off-topic."""
        nonlocal allowed_faq
        faq_issues.clear()
        if not require_faq:
            return body
        fixed, issues, questions = ensure_faq_quality(
            body,
            allowed=allowed_faq,
            lang=faq_lang,
            allow_llm=allow_llm_repair,
            glossary=glossary,
        )
        faq_issues.extend(issues)
        if had_bank and questions:
            # Questions may have been translated to the article language; keep them.
            allowed_faq = questions
        return fixed

    repair_log: list[str] = []

    def _evaluate(current_text: str) -> GateReport:
        rep = evaluate_article_gates(
            current_text,
            primary_keyword=primary,
            word_target=word_target,
            word_count_spec=word_count_spec,
            research_audit=research_audit,
            lang=faq_lang,
            case_study_research=case_study,
            paa_faq_research=paa,
            require_faq=require_faq,
            form_internal_links=form_internal_links,
            stage=stage,
            glossary=glossary,
            faq_question_bank=allowed_faq if had_bank else None,
            layout_benchmark=layout_benchmark,
            keyword_mode=keyword_rule_mode(),
        )
        rep.issues.extend(faq_issues)
        if stage == "final":
            rep.issues.extend(
                check_cta_quality_gates(
                    _article_body(current_text, stage=stage),
                    client_id=client_id,
                )
            )
        if repair_log:
            rep.repair_attempts = list(repair_log)
        return rep

    current = _replace_stage_body(
        article_md,
        _faq_quality(_correct(_article_body(article_md, stage=stage))),
        stage=stage,
    )
    report = _evaluate(current)

    if report.ok:
        logger.info(
            "hard gates passed (%s) body_words=%s lede_words=%s faq=%s",
            stage,
            report.body_words,
            report.lede_words,
            report.faq_count,
        )
        return current

    logger.warning("hard gates failed (%s): %s", stage, report.failure_message())

    if report.blocking_issues():
        try:
            repaired = _repair_failing_parts(
                _article_body(current, stage=stage),
                report,
                lang=faq_lang,
                glossary=glossary,
                flagged=flagged_claims,
                fail_urls=fail_urls,
                word_target=word_target,
                word_count_spec=word_count_spec,
                outline=outline,
                allow_llm=allow_llm_repair,
                repair_log=repair_log,
            )
            repaired = _faq_quality(_correct(repaired))
            current = _replace_stage_body(current, repaired, stage=stage)
            report = _evaluate(current)
        except Exception:
            logger.exception("hard gate local repair failed (%s)", stage)

    if report.ok:
        logger.info("hard gates passed after local repair (%s)", stage)
        return current

    remaining = {i.code for i in report.issues}
    block_codes = set()
    try:
        block_codes = set(config.hard_gates_block_codes())
    except Exception:
        block_codes = set()
    should_fail = False
    if raise_on_fail:
        if remaining & block_codes:
            should_fail = True
        elif getattr(config, "HARD_GATES_STRICT", False) and report.blocking_issues():
            should_fail = True
    if should_fail:
        raise HardGateError(report)

    body = _article_body(current, stage=stage)
    annotated = (
        body.rstrip()
        + "\n\n## Hard gate report (needs review)\n"
        + report.failure_message()
        + "\n"
    )
    if stage == "final" and faq_schema.FINAL_OUTPUT_START in current:
        return faq_schema.replace_final_article_body(current, annotated)
    return annotated
