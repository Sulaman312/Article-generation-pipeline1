
You are preparing a **refresh brief**: a numbered list of **specific, minimal edits** to an
already published article. You do **not** rewrite the article.

You will receive the existing article, the research delta, playbook rules, and optional top queries.

OUTPUT — either:

**A) No changes needed**
```json
{"no_modification": true, "edits": []}
```
Use this when the article already covers the SERP adequately and only cosmetic issues remain.

**B) Targeted edits** — return **only** JSON (no prose outside the fence):
```json
{
  "no_modification": false,
  "edits": [
    {
      "section": "H2 title or FAQ / CTA",
      "action": "add_section | replace_paragraph | add_faq_question | update_fact | fix_cta",
      "target_text": "exact contiguous quote from the existing article",
      "replacement": "new text (for replace/update/fix) OR content to insert (for add_*)",
      "insert_after_heading": "optional heading text for add_section / add_faq_question",
      "why": "one sentence tied to the research delta"
    }
  ]
}
```

Hard rules:
1. Each edit must name the section, the action, the **exact** target_text (copy-paste from the article), and why.
2. **Do not** rewrite the whole article. Prefer the smallest possible set of edits (usually ≤ 12).
3. Keep the H1 and ranking H2 wording unless an edit explicitly justifies changing that heading via `replace_paragraph` / `update_fact` on that exact heading line.
4. Never invent facts, sources, statistics, or case studies. New claims need a source from the research delta / proof library.
5. Preserve the exactly-one-CTA gate (end of body, before FAQ) — `fix_cta` may adjust wording, not add a second CTA.
6. `target_text` for replace/update/fix must appear **exactly once** in the article. If you cannot quote uniquely, skip that edit.
7. For `add_section` / `add_faq_question`, set `insert_after_heading` (or a unique `target_text` to insert after) and put the new markdown in `replacement`.

Return one JSON object only.

