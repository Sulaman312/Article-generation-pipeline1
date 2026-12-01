/** Manual article fields (aligned with backend/editorial_input.py). */

export const INTENT_OPTIONS = [
  {
    value: "informational",
    label: "Informational",
    hint: "Definition, how it works, examples, FAQ.",
  },
  {
    value: "commercial",
    label: "Commercial investigation",
    hint: "Comparison table, selection criteria, use cases, FAQ.",
  },
  {
    value: "solution_page",
    label: "Solution page",
    hint: "Problem, solution, proof, pricing/timeline, FAQ.",
  },
];

export const DEFAULT_INTENT = "informational";

export const EDITORIAL_FIELD_SPECS = [
  {
    key: "topic",
    label: "Topic",
    required: true,
    wide: true,
    hint: "Main subject or working title for this article run.",
  },
  {
    key: "seed_keyword",
    label: "Seed Keyword",
    hint: "Primary keyword to target in search and the topic card.",
  },
  {
    key: "secondary_keywords",
    label: "Secondary Keywords",
    wide: true,
    hint: "Supporting phrases or long-tail terms, comma-separated.",
  },
  {
    key: "intent",
    label: "Intent",
    required: true,
    type: "select",
    options: INTENT_OPTIONS,
    hint: "Playbook for structure and CTAs. One pipeline; intent changes the plan.",
  },
  {
    key: "target_persona",
    label: "Target Persona",
    hint: "Who you are writing for — role, industry, or segment.",
  },
  {
    key: "word_count",
    label: "Word Count",
    hint: "Target length, e.g. 1500 or 2000–2500 words.",
  },
  {
    key: "angle_hook",
    label: "Angle / Hook",
    wide: true,
    hint: "The unique angle or hook that sets this piece apart.",
  },
  {
    key: "internal_links",
    label: "Internal Links",
    wide: true,
    hint: "Site pages to weave into the article (one per line). Use full URLs or paths, e.g. https://example.com/pricing or /patient-intake-guide.",
  },
  {
    key: "include_faq",
    label: "Include FAQ",
    hint: "Yes = H2 FAQ with 5–7 Q&As (recommended for SEO / featured snippets). Set No only if you must skip.",
  },
  {
    key: "include_external_links",
    label: "Include External Links",
    hint: "Yes = 3–5 outbound links to authoritative sources (gov, research, industry) for trust. Uses URLs from SERP research.",
  },
  {
    key: "keyword_data",
    label: "Keyword Data",
    wide: true,
    hint: "Paste AnswerThePublic / Semrush / keyword CSV or export. Used to reconcile ATP + PAA volume (not guessed).",
  },
  {
    key: "original_assets",
    label: "Original Assets",
    wide: true,
    stronglyPrompted: true,
    hint: "Client-only proof: case results, SME quotes, internal benchmarks, screenshot descriptions, certifications. Numbers must stay exact. Strongly preferred — empty runs get a lead-gen warning.",
  },
  {
    key: "allow_duplicate_keyword",
    label: "Allow Duplicate Keyword",
    type: "select",
    options: [
      { value: "No", label: "No (block near-duplicates with same intent)" },
      { value: "Yes", label: "Yes (override — proceed anyway)" },
    ],
    hint: "Override the keyword-registry cannibalisation block when you intentionally republish a near-duplicate.",
  },
  {
    key: "notes",
    label: "Notes",
    wide: true,
    hint: "Pipeline constraints such as language, tone, title rules, CTA, links, images, or keyword usage.",
  },
];

export const REFRESH_FIELD_SPECS = [
  {
    key: "existing_article",
    label: "Existing Article",
    required: true,
    wide: true,
    hint: "Paste the current published article as markdown. Required for refresh.",
  },
  {
    key: "existing_article_url",
    label: "Existing Article URL",
    hint: "Optional reference URL only. Fetch is SSRF-safe and non-fatal if it fails.",
  },
  {
    key: "primary_keyword",
    label: "Primary Keyword",
    required: true,
    hint: "Primary keyword to re-measure in SERP research.",
  },
  {
    key: "intent",
    label: "Intent",
    required: true,
    type: "select",
    options: INTENT_OPTIONS,
    hint: "Playbook for structure and CTAs during the refresh.",
  },
  {
    key: "top_queries",
    label: "Top Queries",
    wide: true,
    hint: "Optional. Paste Search Console queries (CSV or tab-separated: query, clicks, impressions, position). Empty is fine.",
  },
  {
    key: "refresh_reason",
    label: "Refresh Reason",
    wide: true,
    hint: 'Optional. e.g. "stuck on page two", "traffic dropped", "facts outdated".',
  },
  {
    key: "original_assets",
    label: "Original Assets",
    wide: true,
    hint: "Optional proof for any new claims (case results, SME quotes). Never invent stats.",
  },
  {
    key: "notes",
    label: "Notes",
    wide: true,
    hint: "Optional constraints (language, tone, CTA wording).",
  },
];

export const EMPTY_EDITORIAL_FIELDS = () =>
  Object.fromEntries(
    EDITORIAL_FIELD_SPECS.map((f) => [
      f.key,
      f.key === "include_faq" || f.key === "include_external_links"
        ? "Yes"
        : f.key === "allow_duplicate_keyword"
          ? "No"
          : f.key === "intent"
            ? DEFAULT_INTENT
            : "",
    ])
  );

export const EMPTY_REFRESH_FIELDS = () =>
  Object.fromEntries(
    REFRESH_FIELD_SPECS.map((f) => [
      f.key,
      f.key === "intent" ? DEFAULT_INTENT : "",
    ])
  );

export function buildManualInputsPayload(fields, semrushNotes = "") {
  const manual_inputs = {};
  for (const spec of EDITORIAL_FIELD_SPECS) {
    const v = (fields[spec.key] || "").trim();
    if (v) manual_inputs[spec.key] = v;
  }
  // Intent is required for playbooks — always send the default if blank.
  if (!manual_inputs.intent) {
    manual_inputs.intent = DEFAULT_INTENT;
  }
  const semrush = (semrushNotes || fields.semrush_notes || "").trim();
  return { manual_inputs, semrush_notes: semrush };
}

export function buildRefreshManualInputsPayload(fields) {
  const manual_inputs = {};
  for (const spec of REFRESH_FIELD_SPECS) {
    const v = (fields[spec.key] || "").trim();
    if (v) manual_inputs[spec.key] = v;
  }
  if (!manual_inputs.intent) {
    manual_inputs.intent = DEFAULT_INTENT;
  }
  // Topic / seed_keyword aliases for display + registry helpers.
  if (manual_inputs.primary_keyword) {
    manual_inputs.seed_keyword = manual_inputs.primary_keyword;
    if (!manual_inputs.topic) {
      manual_inputs.topic = `Refresh: ${manual_inputs.primary_keyword}`;
    }
  }
  return { manual_inputs, pipeline_id: "refresh" };
}

export function hasRequiredTopic(fields) {
  return Boolean((fields.topic || "").trim());
}

export function hasRequiredRefreshFields(fields) {
  return Boolean(
    (fields.existing_article || "").trim() &&
      (fields.primary_keyword || "").trim()
  );
}

/**
 * Turn run.manual_inputs into KeyValueStructured rows (snake_case or label keys).
 */
export function manualInputsToDisplayFields(manualInputs) {
  if (!manualInputs || typeof manualInputs !== "object") return [];

  const used = new Set();
  const rows = [];

  for (const spec of EDITORIAL_FIELD_SPECS) {
    const raw =
      manualInputs[spec.key] ??
      manualInputs[spec.label] ??
      (spec.key === "intent"
        ? manualInputs.search_intent ?? manualInputs["Search Intent"]
        : "") ??
      "";
    const value = String(raw || "").trim();
    if (!value) continue;
    used.add(spec.key);
    used.add(spec.label);
    if (spec.key === "intent") {
      used.add("search_intent");
      used.add("Search Intent");
    }
    rows.push({
      key: spec.key,
      label: spec.label,
      value,
    });
  }

  // Preserve any extra keys (e.g. legacy fields) in stable order
  for (const [key, raw] of Object.entries(manualInputs)) {
    if (used.has(key)) continue;
    if (key === "semrush_notes") continue;
    const value = String(raw || "").trim();
    if (!value) continue;
    rows.push({
      key,
      label: key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      value,
    });
  }

  return rows;
}
