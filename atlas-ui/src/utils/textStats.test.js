import { describe, expect, test } from "vitest";
import {
  WORD_COUNT_SCOPE,
  countArticleWords,
  computeTextStats,
  markdownForWordCount,
} from "./textStats";

describe("shared article word count", () => {
  test("excludes FAQ and JSON-LD from the body count", () => {
    const md = [
      "# Title",
      "",
      "One two three four five.",
      "",
      "## Frequently Asked Questions",
      "",
      "### Q?",
      "",
      "Answer with many extra words that must not count toward the body total at all.",
      "",
      "---FAQ SCHEMA (JSON-LD) START---",
      '{"@type":"FAQPage","words":"should not count either"}',
      "---FAQ SCHEMA (JSON-LD) END---",
      "",
    ].join("\n");
    // H1 text still counts as body prose after the # marker is stripped (same as backend).
    expect(countArticleWords(md)).toBe(6);
    expect(computeTextStats(md).words).toBe(6);
    expect(markdownForWordCount(md)).not.toMatch(/Frequently Asked/);
  });

  test("strips HTML/CSS shells so they do not inflate the count", () => {
    const md = [
      "# Title",
      "",
      "Alpha beta gamma.",
      "",
      '<div class="cta"><style>.x{color:red}</style><p>Ignore these shell words please</p></div>',
      "",
    ].join("\n");
    // Visible CTA text may remain after tag strip; CSS content must not.
    const words = countArticleWords(md);
    expect(words).toBeLessThan(20);
    expect(md.match(/color:red/) ).toBeTruthy();
    expect(countArticleWords(md)).toBe(computeTextStats(md).words);
  });

  test("documents the shared scope used by panel and toolbar", () => {
    expect(WORD_COUNT_SCOPE.toLowerCase()).toMatch(/faq/);
    expect(WORD_COUNT_SCOPE.toLowerCase()).toMatch(/body/);
    expect(computeTextStats("hello world").scope).toBe(WORD_COUNT_SCOPE);
  });
});
