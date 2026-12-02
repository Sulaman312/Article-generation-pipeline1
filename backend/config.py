import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_ROOT = Path(__file__).resolve().parent
REPO_ROOT = _BACKEND_ROOT.parent

# Project `.env` wins over stale shell exports (e.g. MONGODB_DB from another repo).
load_dotenv(REPO_ROOT / ".env", override=True)

_project_env = (os.getenv("APP_PROJECT_ENV_FILE") or "").strip()
if _project_env:
    _project_path = Path(_project_env)
    if not _project_path.is_absolute():
        _project_path = REPO_ROOT / _project_path
    if _project_path.is_file():
        load_dotenv(_project_path, override=True)

# Anthropic Claude — all editorial LLM steps (topic card, research, draft, …)
# For OpenRouter: put the OpenRouter key in ANTHROPIC_API_KEY and set
# ANTHROPIC_BASE_URL=https://openrouter.ai/api plus an OpenRouter model slug.
ANTHROPIC_API_KEY = (os.getenv("ANTHROPIC_API_KEY") or "").strip() or None


def normalize_base_url(raw: str | None) -> str | None:
    """Clean a base URL from env: strip quotes/space, default to https:// if no scheme.

    Hosting dashboards often store ``openrouter.ai/api`` without the scheme, which
    makes httpx fail with "Request URL is missing an 'http://' or 'https://' protocol".
    """
    value = (raw or "").strip().strip("\"'").strip()
    if not value:
        return None
    if "://" not in value:
        value = "https://" + value.lstrip("/")
    return value.rstrip("/")


ANTHROPIC_BASE_URL = normalize_base_url(os.getenv("ANTHROPIC_BASE_URL"))
CLAUDE_MODEL = (os.getenv("CLAUDE_MODEL") or "claude-sonnet-4-6").strip()
MAX_TOKENS = 4000
TEMPERATURE = 0.7

# --- Model pricing (USD per 1M tokens). Edit only here; cost_tracking reads this. ---
# Keys are normalized model ids (no provider prefix). ``cached_input`` is the
# Anthropic prompt-cache read rate when available.
MODEL_PRICES_USD_PER_MTOK: dict[str, dict[str, float]] = {
    "default": {"input": 3.0, "output": 15.0, "cached_input": 0.30},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0, "cached_input": 0.30},
    "claude-sonnet-4-5": {"input": 3.0, "output": 15.0, "cached_input": 0.30},
    "claude-sonnet-4": {"input": 3.0, "output": 15.0, "cached_input": 0.30},
    "claude-haiku-4-5": {"input": 1.0, "output": 5.0, "cached_input": 0.10},
    "claude-opus-4": {"input": 15.0, "output": 75.0, "cached_input": 1.50},
    "sonar": {"input": 1.0, "output": 1.0, "cached_input": 1.0},
    "sonar-pro": {"input": 3.0, "output": 15.0, "cached_input": 3.0},
}

# Optional per-step Claude model overrides (JSON object). Empty = use CLAUDE_MODEL.
# Example: {"topic_card":"anthropic/claude-haiku-4.5","meta_seo":"anthropic/claude-haiku-4.5"}
# Keep draft / fact_check on the strong default unless you intentionally A/B.
def _parse_step_models() -> dict[str, str]:
    import json as _json

    raw = (os.getenv("STEP_MODELS") or "").strip()
    if not raw:
        return {}
    try:
        data = _json.loads(raw)
    except _json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(k).strip(): str(v).strip()
        for k, v in data.items()
        if str(k).strip() and str(v).strip()
    }


STEP_MODELS: dict[str, str] = _parse_step_models()

# Cost / repair budgets. MAX_COST_PER_ARTICLE=0 (or unset) disables the USD cap.
try:
    MAX_COST_PER_ARTICLE = float(os.getenv("MAX_COST_PER_ARTICLE") or "0")
except ValueError:
    MAX_COST_PER_ARTICLE = 0.0
try:
    MAX_REPAIR_CALLS_PER_RUN = max(0, int(os.getenv("MAX_REPAIR_CALLS_PER_RUN") or "8"))
except ValueError:
    MAX_REPAIR_CALLS_PER_RUN = 8
# Max LLM repair passes per gate code (deterministic fixes still run).
try:
    MAX_REPAIR_PASSES_PER_GATE = max(1, int(os.getenv("MAX_REPAIR_PASSES_PER_GATE") or "2"))
except ValueError:
    MAX_REPAIR_PASSES_PER_GATE = 2
# Warn in cost.json when a step's prompt chars exceed this.
try:
    COST_INPUT_CHARS_WARN = max(10_000, int(os.getenv("COST_INPUT_CHARS_WARN") or "120000"))
except ValueError:
    COST_INPUT_CHARS_WARN = 120_000

# Cross-run SERP/layout research reuse (0 = disabled).
try:
    REUSE_RESEARCH_DAYS = max(0, int(os.getenv("REUSE_RESEARCH_DAYS") or "7"))
except ValueError:
    REUSE_RESEARCH_DAYS = 7
# On rerun, skip steps whose input hash matches the last successful write.
SKIP_UNCHANGED_STEPS = (os.getenv("SKIP_UNCHANGED_STEPS") or "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

# Optional model-heavy features (off by default).
EDITOR_REVIEW_ENABLED = (os.getenv("EDITOR_REVIEW_ENABLED") or "0").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
EXTRA_VERIFICATION_ENABLED = (
    os.getenv("EXTRA_VERIFICATION_ENABLED") or "0"
).strip().lower() not in ("0", "false", "no", "off")

# Output ceilings per Claude step. These are caps, not targets — the model
# still stops at EOS. Only draft (and supporting posts) need a long-form budget.
# Brief / outline / audit / meta must not share the draft's ceiling.
# Tuned down where real outputs leave large unused headroom vs prior 6–8K caps.
STEP_MAX_TOKENS: dict[str, int] = {
    "topic_card": 1400,
    "research": 2200,
    "research_audit": 2000,
    "assignment_brief": 2200,
    "outline": 2000,
    "draft": 4500,
    "fact_check": 4500,
    "meta_seo": 1200,
    "supporting_posts": 4500,
    "research_delta": 2200,
    "refresh_brief": 2000,
}
# Targeted repairs return a section, FAQ block, or find/replace list — never the article.
REPAIR_MAX_TOKENS = 1200
SECTION_REPAIR_MAX_TOKENS = 1800
FAQ_REPAIR_MAX_TOKENS = 1500

# Prompt caching (Anthropic via OpenRouter or direct). Phase 2: stable system +
# shared-docs user block with cache_control; session_id pins OpenRouter routing.
PROMPT_CACHE_ENABLED = (os.getenv("PROMPT_CACHE_ENABLED") or "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
# Empty = provider default (5m). Set "1h" for longer interactive article runs.
PROMPT_CACHE_TTL = (os.getenv("PROMPT_CACHE_TTL") or "1h").strip()
try:
    PROMPT_CACHE_MIN_TOKENS = int(os.getenv("PROMPT_CACHE_MIN_TOKENS") or "1024")
except ValueError:
    PROMPT_CACHE_MIN_TOKENS = 1024

MONGODB_URI = (os.getenv("MONGODB_URI") or "").strip() or None
MONGODB_DB = (
    os.getenv("MONGODB_DB") or "article_generation_pipeline"
).strip() or "article_generation_pipeline"

# Login — default admin is seeded into MongoDB `users` on startup (hashed).
AUTH_DEFAULT_USERNAME = (os.getenv("AUTH_DEFAULT_USERNAME") or "admin").strip() or "admin"
AUTH_DEFAULT_PASSWORD = (
    os.getenv("AUTH_DEFAULT_PASSWORD") or "admin123"
).strip() or "admin123"
try:
    AUTH_SESSION_DAYS = int(os.getenv("AUTH_SESSION_DAYS") or "14")
except ValueError:
    AUTH_SESSION_DAYS = 14

_clients_override = (os.getenv("CLIENTS_DATA_DIR") or "").strip()
_mongo_cache_override = (os.getenv("MONGODB_CACHE_DIR") or "").strip()
if MONGODB_URI:
    # Never hydrate over the repository's seed data. Mongo uses an isolated cache.
    CLIENTS_DIR = Path(
        _mongo_cache_override
        or (Path(tempfile.gettempdir()) / f"contentflow-clients-{MONGODB_DB}")
    ).resolve()
elif _clients_override:
    _clients_path = Path(_clients_override)
    if not _clients_path.is_absolute():
        _clients_path = (REPO_ROOT / _clients_path).resolve()
    CLIENTS_DIR = _clients_path
else:
    CLIENTS_DIR = REPO_ROOT / "clients"

# OpenAI / Figma keys are not used by the article-only pipeline (removed).

# Perplexity Sonar (optional — serp / ATP / PAA steps use manual placeholder if unset)
PERPLEXITY_API_KEY = (os.getenv("PERPLEXITY_API_KEY") or "").strip() or None
PERPLEXITY_MODEL = (os.getenv("PERPLEXITY_MODEL") or "sonar").strip() or "sonar"
PERPLEXITY_API_URL = (
    os.getenv("PERPLEXITY_API_URL") or "https://api.perplexity.ai/v1/sonar"
).strip()
try:
    PERPLEXITY_MAX_TOKENS = int(os.getenv("PERPLEXITY_MAX_TOKENS") or "2500")
except ValueError:
    PERPLEXITY_MAX_TOKENS = 2500
try:
    PERPLEXITY_TEMPERATURE = float(os.getenv("PERPLEXITY_TEMPERATURE") or "0.15")
except ValueError:
    PERPLEXITY_TEMPERATURE = 0.15

# Hard quality gates run once on final_output (lede, WC, keyword, audit, FAQ).
# Checks still run; repairs are mechanical or one targeted pass, never a full rewrite.
HARD_GATES_ENABLED = (os.getenv("HARD_GATES_ENABLED") or "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
# 1 = fail the step after one targeted repair. 0 = keep the article and flag
# remaining issues for human review (no rewrite-until-pass).
HARD_GATES_STRICT = (os.getenv("HARD_GATES_STRICT") or "0").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)


def _env_flag(name: str, default: str = "1") -> bool:
    return (os.getenv(name) or default).strip().lower() not in ("0", "false", "no", "off")


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name) or default))
    except ValueError:
        return default


# Max section-trim passes when body prose is over the high bound (hard gates / draft).
WORD_COUNT_TRIM_MAX_PASSES = _env_int("WORD_COUNT_TRIM_MAX_PASSES", 3)


def hard_gates_block_codes() -> set[str]:
    """Issue codes that fail the step after repairs when they remain.

    ``HARD_GATES_BLOCK_CODES`` is a comma list. When unset, defaults to
    ``lede_length,word_count`` only if ``HARD_GATES_STRICT`` is on; otherwise empty
    (keep the article and append a review report).
    """
    raw = os.getenv("HARD_GATES_BLOCK_CODES")
    if raw is not None:
        return {c.strip().lower() for c in raw.split(",") if c.strip()}
    if HARD_GATES_STRICT:
        return {"lede_length", "word_count"}
    return set()


# Exposed for settings UIs / tests (resolved at import; call hard_gates_block_codes() live).
HARD_GATES_BLOCK_CODES = (
    (os.getenv("HARD_GATES_BLOCK_CODES") or "").strip()
    if os.getenv("HARD_GATES_BLOCK_CODES") is not None
    else ("lede_length,word_count" if HARD_GATES_STRICT else "")
)


# Language used when neither the article form nor the topic says otherwise.
DEFAULT_ARTICLE_LANGUAGE = (os.getenv("DEFAULT_ARTICLE_LANGUAGE") or "en").strip().lower() or "en"

# Search-intent playbooks (informational / commercial / solution_page).
# One pipeline; playbook changes structure, research questions and CTA offers.
PLAYBOOKS_ENABLED = _env_flag("PLAYBOOKS_ENABLED")
DEFAULT_ARTICLE_INTENT = (
    (os.getenv("DEFAULT_ARTICLE_INTENT") or "informational").strip().lower()
    or "informational"
)
# Advisory lead-gen checks at final_output (never block a run).
LEAD_GEN_CHECK_ENABLED = _env_flag("LEAD_GEN_CHECK_ENABLED")
# Identical / generic CTA findings: 0 = WARN only, 1 = blocking hard-gate failure.
CTA_QUALITY_STRICT = _env_flag("CTA_QUALITY_STRICT", default="0")

# How many CTA blocks the article must have. Default 1 = single end-of-body CTA
# immediately before the FAQ. Set to 2 to restore soft (mid) + direct (end).
def _cta_count() -> int:
    try:
        n = int(os.getenv("CTA_COUNT") or "1")
    except ValueError:
        n = 1
    return 2 if n >= 2 else 1


CTA_COUNT = _cta_count()
# Append utm_source/medium/campaign on the CTA href (default on).
CTA_UTM_ENABLED = _env_flag("CTA_UTM_ENABLED", default="1")
# Best-effort HEAD/GET on the CTA landing URL (SSRF-safe).
CTA_LINK_CHECK_ENABLED = _env_flag("CTA_LINK_CHECK_ENABLED", default="1")
try:
    CTA_LINK_CHECK_TIMEOUT = float(os.getenv("CTA_LINK_CHECK_TIMEOUT") or "6")
except ValueError:
    CTA_LINK_CHECK_TIMEOUT = 6.0
CTA_LINK_CHECK_TIMEOUT = max(1.0, min(20.0, CTA_LINK_CHECK_TIMEOUT))
# Content to CMS: block when the CTA href is unreachable (HTTP fail). Network
# errors stay WARN. Override with CMS_ALLOW_BROKEN_CTA_HREF=1.
CMS_ALLOW_BROKEN_CTA_HREF = _env_flag("CMS_ALLOW_BROKEN_CTA_HREF", default="0")

# When an INTERNAL: Supporting/cluster marker has no resolvable URL, strip it to
# anchor text in final_output (default on) and report "planned, not linked".
INTERNAL_MARKER_STRIP_UNRESOLVED = _env_flag(
    "INTERNAL_MARKER_STRIP_UNRESOLVED", default="1"
)
# Content to CMS: allow publishing while INTERNAL: markers remain (default off).
CMS_ALLOW_INTERNAL_MARKERS = _env_flag("CMS_ALLOW_INTERNAL_MARKERS", default="0")

# Competitor / refresh layout research (SSRF-safe HTML fetch). Best-effort:
# failures never fail a pipeline run. Default on.
LAYOUT_RESEARCH_ENABLED = _env_flag("LAYOUT_RESEARCH_ENABLED")
LAYOUT_RESEARCH_MAX_PAGES = _env_int("LAYOUT_RESEARCH_MAX_PAGES", 5, minimum=1)
try:
    LAYOUT_FETCH_TIMEOUT = float(os.getenv("LAYOUT_FETCH_TIMEOUT") or "12")
except ValueError:
    LAYOUT_FETCH_TIMEOUT = 12.0
LAYOUT_FETCH_TIMEOUT = max(1.0, min(60.0, LAYOUT_FETCH_TIMEOUT))

# Keyword registry — cannibalisation / scaled-content guard.
KEYWORD_REGISTRY_ENABLED = _env_flag("KEYWORD_REGISTRY_ENABLED")
try:
    KEYWORD_DUPLICATE_JACCARD = float(os.getenv("KEYWORD_DUPLICATE_JACCARD") or "0.85")
except ValueError:
    KEYWORD_DUPLICATE_JACCARD = 0.85
try:
    KEYWORD_SIMILAR_JACCARD = float(os.getenv("KEYWORD_SIMILAR_JACCARD") or "0.55")
except ValueError:
    KEYWORD_SIMILAR_JACCARD = 0.55
# 0 = unlimited (no weekly pace warning).
try:
    MAX_NEW_ARTICLES_PER_WEEK = max(
        0, int(os.getenv("MAX_NEW_ARTICLES_PER_WEEK") or "0")
    )
except ValueError:
    MAX_NEW_ARTICLES_PER_WEEK = 0

# Primary-keyword body gate: "strict" (default — exact phrase once in first 100,
# never again) or "natural" (keep in H1 + first 100, allow capped natural repeats,
# still block stuffing / consecutive repeats).
_KEYWORD_RULE_MODE_RAW = (os.getenv("KEYWORD_RULE_MODE") or "strict").strip().lower()
KEYWORD_RULE_MODE = (
    _KEYWORD_RULE_MODE_RAW if _KEYWORD_RULE_MODE_RAW in ("strict", "natural") else "strict"
)
# Natural-mode stuffing threshold: exact primary matches per 1000 body words.
try:
    KEYWORD_NATURAL_MAX_PER_1000 = float(
        os.getenv("KEYWORD_NATURAL_MAX_PER_1000") or "6"
    )
except ValueError:
    KEYWORD_NATURAL_MAX_PER_1000 = 6.0
# Floor / cap when deriving an absolute exact-match ceiling from length or layout.
try:
    KEYWORD_NATURAL_CEILING_MIN = max(
        2, int(os.getenv("KEYWORD_NATURAL_CEILING_MIN") or "3")
    )
except ValueError:
    KEYWORD_NATURAL_CEILING_MIN = 3
try:
    KEYWORD_NATURAL_CEILING_MAX = max(
        KEYWORD_NATURAL_CEILING_MIN,
        int(os.getenv("KEYWORD_NATURAL_CEILING_MAX") or "8"),
    )
except ValueError:
    KEYWORD_NATURAL_CEILING_MAX = 8

# French quality layer (only runs for French articles).
#   FRENCH_QA_ENABLED       English words / banned words / placeholders / brand terms
#   FRENCH_SPELLCHECK       French spelling check (needs `pyspellchecker`)
#   FRENCH_FAQ_LLM_CHECK    LLM FAQ judge only when cheap langdetect / overlap checks fail
FRENCH_QA_ENABLED = _env_flag("FRENCH_QA_ENABLED")
FRENCH_SPELLCHECK_ENABLED = _env_flag("FRENCH_SPELLCHECK")
FRENCH_FAQ_LLM_CHECK = _env_flag("FRENCH_FAQ_LLM_CHECK")

# Retries instead of fallback text: how many times a failed quality check regenerates.
QUALITY_RETRY_ATTEMPTS = _env_int("QUALITY_RETRY_ATTEMPTS", 1)
# Claude API call attempts (network / provider errors).
CLAUDE_MAX_ATTEMPTS = _env_int("CLAUDE_MAX_ATTEMPTS", 3, minimum=1)

# Supporting cluster posts are not on the main-article path. Batch API is ~50%
# cheaper than sync and stacks with prompt caching. 0 = always call sync.
SUPPORTING_POSTS_USE_BATCH = _env_flag("SUPPORTING_POSTS_USE_BATCH")

STEP_CONTEXT_FILES = {
    "topic_card": ["context.md"],
    "serp_research": [],
    "layout_research": [],
    "research": ["context.md", "personas.md"],
    "source_research": ["context.md", "proof_library.md"],
    # Internal sub-artifacts (written inside source_research / draft; not UI steps).
    "atp_topic_research": [],
    "paa_faq_research": [],
    "case_study_research": [],
    "research_audit": ["context.md", "proof_library.md"],
    "assignment_brief": [
        "context.md",
        "personas.md",
        "proof_library.md",
        "lead_gen.md",
    ],
    "outline": ["context.md", "personas.md"],
    "draft": [
        "context.md",
        "personas.md",
        "brand_voice.md",
        "writing_guidelines.md",
        "proof_library.md",
    ],
    "supporting_posts": [
        "context.md",
        "personas.md",
        "brand_voice.md",
        "writing_guidelines.md",
    ],
    "fact_check": [],
    "final_output": ["cta_guidelines.md", "lead_gen.md", "internal_links.md"],
    "meta_seo": ["context.md"],
    # Read by the French quality layer (not appended to step prompts as a raw file).
    "french_glossary": ["french_glossary.md"],
    # Workspace catalog entry (also listed on steps above).
    "proof_library": ["proof_library.md"],
}

CONTEXT_FILE_LABELS: dict[str, str] = {
    "french_glossary.md": "Glossaire français (termes de marque, mots interdits)",
    "context.md": "Company / product context",
    "personas.md": "Audience personas",
    "brand_voice.md": "Brand voice",
    "writing_guidelines.md": "Writing guidelines",
    "cta_guidelines.md": "CTA guidelines (tone, URL, optional HTML template)",
    "lead_gen.md": "Lead-gen CTA copy (soft + direct triples; optional)",
    "internal_links.md": "Internal linking & clusters",
    "proof_library.md": "Proof library (case studies, certs, product/pricing facts, do-not-claim)",
}


def pipeline_context_filenames_ordered() -> list[str]:
    """Stable union of STEP_CONTEXT_FILES in pipeline step declaration order."""
    out: list[str] = []
    seen: set[str] = set()
    for filenames in STEP_CONTEXT_FILES.values():
        for fn in filenames:
            if fn not in seen:
                seen.add(fn)
                out.append(fn)
    return out


CONTEXT_FILES_CATALOG: list[dict[str, str]] = [
    {"filename": fn, "label": CONTEXT_FILE_LABELS.get(fn, fn)}
    for fn in pipeline_context_filenames_ordered()
]


def ensure_dirs():
    CLIENTS_DIR.mkdir(parents=True, exist_ok=True)


ensure_dirs()
