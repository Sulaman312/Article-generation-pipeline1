# Article Generation Pipeline

Standalone **long-form article** service. Deploy and push to GitHub independently from the post pipeline.

## Ports

| Service | URL |
|---------|-----|
| API | http://localhost:8000 |
| UI | http://localhost:3000 |

## Setup

```powershell
pip install -r requirements.txt
cd atlas-ui
npm install
cd ..
copy .env.example .env
# Add ANTHROPIC_API_KEY, PERPLEXITY_API_KEY
```

## Run

```powershell
.\start.ps1
```

### If Cursor freezes or crashes

1. **Open one project folder only** — e.g. `article-generation-pipeline`, not all of `Downloads`.
2. **Close other copies** so file watchers are not duplicated.
3. **Restart Cursor** after pulling updates (`.cursorignore` excludes `node_modules/` and `clients/`).
4. Start backend and UI separately if needed:

```powershell
# Terminal 1
$env:API_PORT=8000; python main.py

# Terminal 2
cd atlas-ui
npm start
```

Pipeline step jobs run **in-process** (single Gunicorn worker). Cancel signals abort Claude streaming and interrupt waiting on Perplexity; active in-memory jobs are lost on restart.

## Content to CMS (Webflow draft)

The last pipeline step, **Content to CMS**, sends the finished `final_output` article to Webflow as a **Draft**. It never publishes, and it runs only when a user clicks Run on that step (the automatic full-pipeline run skips it).

**Per workspace (recommended for multiple clients):** open **Edit workspace** → **CMS provider**. Choose **None** when the client has no CMS, or **Webflow** and fill in token, collection ID, body field slug, and live URL base. Settings are stored in that workspace’s `workspace.json` under `cms` and do not affect other workspaces.

**Optional `.env` defaults** (used only when a workspace field is unset):

```
WEBFLOW_TOKEN=            # Webflow API token with cms:read and cms:write
WEBFLOW_COLLECTION_ID=    # Blog Posts collection ID
WEBFLOW_FIELD_BODY=content---1              # rich text field slug (see webflow_fields.json)
WEBFLOW_FIELD_RUN_ID=                       # leave empty if the collection has no run-id field
WEBFLOW_LIVE_URL_BASE=https://www.yoursite.com/blog
```

Install the new dependency (`pip install -r requirements.txt`) and restart the backend. Running the step again updates the same Webflow draft instead of creating a duplicate. Field slugs (not labels) come from the Webflow collection settings.

## French articles (no English words)

When the article language is French (Language field on the article form, or detected from the topic), every Claude step gets a French rule block (`Tout en français, aucun mot anglais, y compris titres, FAQ, tableaux et méta.`), the banned-word list and the brand glossary.

- **Glossary:** add a workspace context file `french_glossary.md` (Edit workspace → context files) with sections `Termes de la marque`, `Mots interdits` (`bowl -> bol`) and `Mots autorisés`. Built-in defaults cover `bowl`, `wrap`, `snack`, `pack` and the `formule Découverte / Énergie / Gagnant` names. Banned words in the file are added to the defaults; brand terms in the file replace the default names (so another brand can use its own).
- **No default text:** failed steps are retried (`QUALITY_RETRY_ATTEMPTS`) and then stop with an error. Fallback sentences such as « It depends on the task » are gone.
- **FAQ:** each answer is checked to be French and to answer its question, and is regenerated otherwise.
- **Before publishing:** Content to CMS scans the article, title and meta for English words, banned words, placeholders and spelling errors, and blocks the send with a report. Needs `pyspellchecker` for the spelling part.
- Settings: `FRENCH_QA_ENABLED`, `FRENCH_SPELLCHECK`, `FRENCH_FAQ_LLM_CHECK` (see `.env.example`).

## Visual plan (tables / diagrams / screenshots)

Each outline H2 includes a **VISUAL** line (`type=table|diagram|screenshot|chart|none`,
brief, alt, optional slug). Image count follows the SERP/layout **images-per-page
median** when available (else about 2–3). The draft writes markdown tables itself
and places editor placeholders as `![descriptive alt](IMAGE: slug)` — never
fetches or generates copyrighted images. `lead_gen_check` advisories flag missing
or poor alt text and image counts far below the benchmark.

## Keyword rule mode (strict vs natural)

`KEYWORD_RULE_MODE` controls the primary-keyword hard gate (default **`strict`** —
identical to prior behaviour: exact phrase once in the first 100 body words, no
further exact body repeats).

Set `KEYWORD_RULE_MODE=natural` to allow capped natural repetition after the
opening placement, while still blocking stuffing (density per 1000 words and
consecutive repeats in the same paragraph). Ceiling comes from layout/SERP
benchmark text when present, else a length-based default
(`KEYWORD_NATURAL_CEILING_MIN` / `MAX`, `KEYWORD_NATURAL_MAX_PER_1000`).

**A/B before switching:** keep production on `strict`. On 2–3 live articles, run
a second draft (or refresh) with `natural`, publish the natural variant only on
those URLs, and compare Search Console impressions / CTR / average position for
the primary query over 2–4 weeks. Switch the workspace default only if natural
wins without looking stuffed.

## Refresh published articles (paste-only)

Use **Refresh published** on the New article form (`pipeline_id=refresh`). No
Google or Search Console API — paste the live markdown, primary keyword, intent,
optional GSC query export (CSV/TSV), and optional refresh reason. An optional URL
is reference-only; fetch uses the SSRF-safe helper in `backend/layout_research.py`
and failures are non-fatal. Normal **article** runs also run `layout_research` after
SERP (best-effort): competitor URLs from the SERP digest are fetched with the same
SSRF-safe helper (`LAYOUT_RESEARCH_ENABLED`, `LAYOUT_RESEARCH_MAX_PAGES`,
`LAYOUT_FETCH_TIMEOUT`). Outputs: `layout_research.md` plus `layout_benchmark.json`
(median words/H2/images/CTAs, table/FAQ share). The research step receives a
**MEASURED COMPETITOR LAYOUT** block; brief/outline get **LAYOUT BENCHMARKS**.

Reduced chain: SERP → layout → research delta → refresh brief (JSON edits) →
code-applied patches → fact-check (changed passages only) → final output /
lead-gen. Unlisted regions stay byte-identical. If nothing worth changing,
`no_modification` leaves the article and `dateModified` hash unchanged. Outputs
include the updated article, `refresh_change_log.md`, and `refresh_diff.patch`.

## Trust signals & structured data (opt-in)

Per workspace (**Edit workspace → Trust & structured data**). Default **off** so
existing workspaces stay unchanged.

When enabled, Content to CMS:

- Injects visible **Published**, **Last updated**, and **Reviewed by** lines
- Emits BlogPosting JSON-LD (`@graph` with Person / Organization when set)
- Adds FAQPage **only** when a real FAQ section exists; Q&A text is copied from
  the visible FAQ (never invented)
- Maps author / reviewer / organisation / optional JSON-LD field slugs when set
  (default author field slug `authour` matches `webflow_fields.json`)
- Updates `dateModified` only when the article content hash changes
  (`trust_meta.json` per run)

## Keyword registry (anti-cannibalisation)

Each workspace keeps `keyword_registry.json` of finished articles (keyword,
intent, title, slug/url, status). At **topic_card** (before research) the
pipeline compares the new primary keyword + intent:

| Match | Same intent | Action |
|-------|-------------|--------|
| Near-duplicate (Jaccard ≥ `KEYWORD_DUPLICATE_JACCARD`) | Yes | **Block** unless form **Allow Duplicate Keyword=Yes** |
| Near-duplicate | No | Allow + topic-card link plan note |
| Similar (≥ `KEYWORD_SIMILAR_JACCARD`) | — | Warn / suggest merge |

Articles are registered on **final_output** and updated when **Content to CMS**
succeeds. `MAX_NEW_ARTICLES_PER_WEEK` (default `0` = off) warns when the weekly
pace is exceeded. The brief/outline/draft receive an **INTERNAL LINK CANDIDATES**
shared document of real registry pages (never invent URLs).

API: `GET /clients/<id>/keyword-registry`. UI panel on the New article page.

## Original assets (anti-commodity proof)

Optional but strongly preferred: paste **Original Assets** on the article form
(case results, SME quotes, internal benchmarks, screenshot descriptions,
certifications). Also maintain workspace **`proof_library.md`** (Edit workspace
→ context files) with case studies + numbers/links, certifications, product
facts, pricing/timeline facts, and a **Do not claim** list.

Research audit lists approved original proof. The assignment brief adds
`ORIGINAL VALUE: …` next to CTA placement (or `NONE PROVIDED` when empty).
Draft prompts require verbatim numbers and forbid invented case studies /
stats / quotes / customer names / certifications.

`lead_gen_check` emits a **warn** finding `no_original_value` when assets are
missing or their distinctive numbers/names never appear in the article. The
run still completes; advisories are written to `lead_gen_check.json` (and mirrored
to `lead_gen_check.quality.json` when findings exist for the UI). When
`layout_benchmark.json` is present, lead-gen and visual checks also use those
medians.

## Search-intent playbooks

Each article run has a required **Intent** field that selects a playbook without
forking the pipeline:

| Intent | Structure focus | CTA plan (default: 1 CTA before FAQ) |
|--------|-----------------|----------------------------------|
| `informational` (default) | Definition, how it works, examples, FAQ | Soft: checklist/template · Direct: newsletter or demo |
| `commercial` | Comparison table, selection criteria, use cases, FAQ | Soft: comparison sheet / sample · Direct: demo |
| `solution_page` | Problem, solution, how it works, proof, pricing/timeline, FAQ | Soft: sample / ROI estimate · Direct: demo or quote |

The playbook is injected as a delimited `PLAYBOOK (intent=…)` block into
topic card, research, assignment brief, outline and draft prompts (stable text
first for prompt-cache friendliness). If the SERP clearly conflicts with the
chosen intent, the brief flags it in **EDITOR NOTES** and does **not** silently
change the intent.

Advisory `lead_gen_check` findings are written to `lead_gen_check.json` at
`final_output` (UI also reads `lead_gen_check.quality.json`) and never block the
run. Default **`CTA_COUNT=1`**: exactly one CTA at the end of the body,
immediately before the FAQ (none in the opening, mid-article, or after FAQ).
Set `CTA_COUNT=2` to restore soft (mid) + direct (end).

When the CTA slot is missing, `ensure_min_ctas` fills copy from brief CTA
PLACEMENT → playbook → `lead_gen.md` → `cta_guidelines.md` → hardcoded
fallbacks (EN/FR), adds UTM params, and places a sourced proof sentence before
the CTA when research/proof library has one. Empty or placeholder hrefs fail;
link-check failures are WARN at final_output and BLOCK at Content to CMS
(unless `CMS_ALLOW_BROKEN_CTA_HREF=1`; network errors stay WARN). Generic button
labels emit a WARN (`CTA_QUALITY_STRICT=1` to block).

Settings: `PLAYBOOKS_ENABLED`, `DEFAULT_ARTICLE_INTENT`, `LEAD_GEN_CHECK_ENABLED`,
`CTA_COUNT`, `CTA_UTM_ENABLED`, `CTA_LINK_CHECK_ENABLED`, `CTA_QUALITY_STRICT`,
`LAYOUT_RESEARCH_ENABLED` (see `.env.example`).

## Cost tracking & budgets

Each run writes `cost.json` under the run folder (also shown as a one-line total
on the run page; click for per-step breakdown). Prices live only in
`config.MODEL_PRICES_USD_PER_MTOK`.

| Setting | Default | Role |
|---|---|---|
| `MAX_COST_PER_ARTICLE` | `0` (off) | Stop further paid calls when estimated USD is reached; keep best draft; report skips |
| `MAX_REPAIR_CALLS_PER_RUN` | `8` | Cap LLM repairs (section/FAQ/lede); deterministic fixes still run |
| `MAX_REPAIR_PASSES_PER_GATE` | `2` | Cap LLM passes per gate code |
| `STEP_MODELS` | empty | JSON map of step → model for A/B (keep draft strong) |
| `REUSE_RESEARCH_DAYS` | `7` | Cache SERP/layout by keyword/country/language; invalidate in Edit workspace |
| `SKIP_UNCHANGED_STEPS` | `1` | Rerun skips steps whose input hash is unchanged |

Dry-run: **Estimate cost** on the run page (`POST …/estimate-cost`). Optional
features (`EDITOR_REVIEW_ENABLED`, etc.) stay off and show estimated cost in
workspace settings.

## Prompt caching (Phase 2)

Claude steps share a stable cacheable prefix:

1. **System** — client context only (brand voice, banned words, format guidelines, personas, company, clusters)
2. **User (cached)** — shared run docs in fixed order: topic card → SERP analysis → ATP → PAA → audit → brief
3. **User (uncached)** — step prompt (`01_`…`08_`, audit, supporting) + step-unique input

OpenRouter requests send a per-run `session_id` for sticky provider routing. Logs include `prompt_cache read=… write=… hit_rate=…`.

**Verify on one article:** run a full pipeline, then in the OpenRouter dashboard confirm cache hit rate moves off 0% and cost/article drops. If hits stay at 0%, keep model/provider routing stable and ensure the cached prefix is above the model minimum (~1024 tokens for Sonnet 4.6). Env knobs: `PROMPT_CACHE_ENABLED`, `PROMPT_CACHE_TTL` (default `1h`).

## Push to GitHub

```powershell
cd C:\Users\T L S\Downloads\article-generation-pipeline
git init
git add .
git commit -m "Initial commit: article generation pipeline"
gh repo create YOUR_ORG/article-generation-pipeline --private --source=. --push
```

Or create the repo on GitHub first, then:

```powershell
git remote add origin https://github.com/YOUR_ORG/article-generation-pipeline.git
git branch -M main
git push -u origin main
```

## What's included

- Article pipeline only (`backend/pipeline.py`)
- Topic card → research → draft → final output
- Own `clients/` workspace data
- No social / image pipeline code

## Sister repo

`post-generation-pipeline` — social media posts (ports 8001 / 3001).

## French quality checks and diagnostics

French runs now select templates from `backend/prompts/fr/` and common rules from
`backend/prompts/french_common.md`. Shared model-facing labels live in
`backend/prompts/french_labels.json`. English runs retain their existing templates.
Fixed field names, JSON keys, enums and delimiters remain a separate machine protocol
for compatibility with the existing parsers; their prose values are French.

The scanner protects citation names, workspace allowlisted phrases, URLs, Markdown
and HTML link anchors, quoted titles, fenced code and inline backticks. Acronym and
proper-name exemptions preserve case. Isolated ambiguous English tokens produce
warnings; English phrases/headings, explicit banned terms, placeholders and spelling
errors remain blocking. The default replacements now include `hero`, `bullet` and
`from`. Workspace glossaries can override their replacements.

Before the first step, a free preflight scans effective French templates, manual
inputs and workspace context. Findings are logged and shown with the topic-card
output. Source material may legitimately be English, so preflight findings are
advisory. No model call is made by preflight.

French generation and research outputs are checked before downstream use. Repairs
use exact snippets and preserve protected text and numbers. `QUALITY_RETRY_ATTEMPTS`
controls repairs per check (default 1), with a maximum of two paid French repairs
across one step execution. Checks never restart earlier completed steps. After the
budget is exhausted, the run stops and the sidebar can re-run the failed step.

Rejected output and all blocking findings are retained in `<step>.quality.json`,
separate from successful Markdown artifacts. The failed-step view highlights the
reported terms. `GET /clients/<client>/runs/<run>/quality/<step>` returns these
read-only diagnostics through the existing authenticated API. A successful re-run
clears stale rejection diagnostics. Diagnostics use the same storage lifecycle as
other run files and can include source content.

Research templates request a French `SOURCE DISPLAY` field. At the drafting input
boundary, reference-only `JOURNAL NAME`, `SOURCE TITLE` and `ORIGINAL TITLE` fields
use that display text, or the neutral « la publication citée ». Original research
is retained for reference, without inferring an unsupported publisher relationship.

Validation covers protected terms, word boundaries, exact repairs, repair budgets,
retained failures, preflight order, template selection and safe UI highlighting.
These are deterministic/mocked tests; evaluate one real French article before a
large production run to assess the revised prompt wording and source quality.

## Structured fact-checking and quotation scope

The fact-check model now returns JSON validated with JSON Schema. The application
renders the existing readable report and corrections blocks, preserving the UI and
CMS artifact format. Locations use the indexed section, global paragraph number,
sentence number and a 5–6 word verbatim anchor. Claims are exact contiguous spans of
at most 12 words, resolved inside that sentence so duplicate text elsewhere is safe.
Overlapping, missing, abbreviated or malformed claims are rejected before editing.

The French/placeholder gate applies to replacement `fix` text and the resulting
article. It does not run on the internal report, quoted `claim` evidence or source
abstracts. Only report commentary has bracketed omissions normalized to semicolons;
evidence and replacement text are never blindly cleaned. Real article/fix placeholders
still block. One initial generation can receive at most two structured repairs with
all errors supplied; research and source retrieval are not repeated during repairs.
The structured output budget is 6,000 tokens to avoid cutting off a full report.

Before fact-checking, free draft checks flag dangling name initials, possible missing
subjects and numeric/source mismatches. Total-versus-per-group counts are flagged
when the source explicitly describes a total. These are editorial signals, not
proof of a wrong fact, and are shown above Draft output and passed to the model.
Actual unresolved placeholders stop before the paid web fact-check. FAQ sentence
splitting preserves initials such as Herbert M. Shelton; word limits no longer cut
through the last sentence. Two complete overlong sentences are preserved for review.

The fact checker receives the research summary, audit, case-study research and source
pack. Up to five PubMed IDs cited in the draft/research are retrieved from NCBI's
fixed EFetch endpoint; successful abstracts are cached per run. Missing or inaccessible
abstracts are explicitly marked unavailable. No arbitrary web URLs are automatically
fetched or considered primary evidence merely because they respond.

For other primary references, add a workspace context file `primary_sources.md` with
blocks in this form:

```text
SOURCE URL: https://official.example/reference
The actual source passage, pasted verbatim by the editor.
```

Numeric replacements must cite an exact passage in the supplied source pack, including
all replacement numbers; otherwise the model must flag them for human review. This
prevents unsupported automatic edits, and does not establish that every remaining
claim is verified. Flagged claims remain visible in the report for human review.

`fact_check_sources.json`, `draft_preflight.json` and `fact_check_report.json` retain
source retrieval, early findings and the validated structured report inside the run.
One actual failing output was provided for regression testing. The two additional
fixtures are explicitly labelled synthetic ASCII/Unicode quotation variants.
