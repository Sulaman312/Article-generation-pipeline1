/** Count words, characters, paragraphs, and estimated reading time for plain / markdown text. */

const FAQ_HEADING =
  /^##\s+.*\b(faq|frequently\s+asked\s+questions|questions?\s+fr[ée]quentes?|foire\s+aux\s+questions|preguntas?\s+frecuentes?|domande?\s+frequenti|h[aä]ufige?\s+fragen)\b/i;

/** Tooltip / hint: what the shared counter includes. */
export const WORD_COUNT_SCOPE =
  "Body prose only — FAQ section, JSON-LD, and HTML/CSS shells excluded";

/** Body prose only — excludes FAQ block and JSON-LD (matches backend word-count rules). */
export function markdownForWordCount(text) {
  let raw = text ?? "";
  raw = raw.replace(
    /---FAQ SCHEMA \(JSON-LD\) START---[\s\S]*?---FAQ SCHEMA \(JSON-LD\) END---/gi,
    " "
  );
  raw = raw.replace(
    /<script\s+type=["']application\/ld\+json["'][^>]*>[\s\S]*?<\/script>/gi,
    " "
  );
  const lines = raw.split("\n");
  const out = [];
  let inFaq = false;
  for (const line of lines) {
    const stripped = line.trim();
    if (FAQ_HEADING.test(stripped)) {
      inFaq = true;
      continue;
    }
    if (inFaq && stripped.startsWith("## ") && !FAQ_HEADING.test(stripped)) {
      inFaq = false;
    }
    if (!inFaq) out.push(line);
  }
  return out.join("\n");
}

/** Strip HTML/CSS shells so they do not inflate the count (mirrors backend html_leak). */
export function stripHtmlForWordCount(text) {
  let raw = text ?? "";
  if (!raw.includes("<")) return raw;
  raw = raw.replace(/<!doctype\b[^>]*>[\s\S]*?<\/html\s*>/gi, " ");
  raw = raw.replace(/<style\b[^>]*>[\s\S]*?<\/style\s*>/gi, " ");
  raw = raw.replace(/<script\b(?![^>]*ld\+json)[^>]*>[\s\S]*?<\/script\s*>/gi, " ");
  raw = raw.replace(/<\/?[a-zA-Z][^>]*>/g, " ");
  return raw;
}

export const WORD_COUNT_TOLERANCE = 100;

export function wordCountBounds(target) {
  const n = Math.max(100, Number(target) || 0);
  const margin = WORD_COUNT_TOLERANCE;
  return [Math.max(100, n - margin), n + margin];
}

/**
 * Shared article body word counter (panel, toolbar, and gate-aligned).
 * Counts body prose only — FAQ / JSON-LD / HTML shells excluded.
 */
export function countArticleWords(text) {
  let cleaned = markdownForWordCount(text ?? "");
  cleaned = stripHtmlForWordCount(cleaned);
  cleaned = cleaned.replace(/^#{1,6}\s+/gm, "");
  cleaned = cleaned.replace(/```[\s\S]*?```/g, " ");
  const trimmed = cleaned.trim();
  if (!trimmed) return 0;
  return trimmed.match(/\b[\w''’-]+\b/gu)?.length ?? 0;
}

export function computeTextStats(text) {
  const words = countArticleWords(text);
  const raw = stripHtmlForWordCount(markdownForWordCount(text ?? ""));
  const trimmed = raw.trim();
  const chars = raw.length;
  const paras = trimmed
    ? raw.split(/\n\s*\n/).filter((p) => p.trim().length > 0).length
    : 0;
  const lines = trimmed ? raw.split("\n").length : 0;
  const paragraphCount = paras > 0 ? paras : trimmed ? 1 : 0;
  const wpm = 225;
  const readingMinutes = words > 0 ? Math.max(1, Math.round(words / wpm)) : 0;
  return {
    words,
    chars,
    paragraphs: paragraphCount,
    lines,
    readingMinutes,
    scope: WORD_COUNT_SCOPE,
  };
}
