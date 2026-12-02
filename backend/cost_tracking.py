"""Per-run LLM/Perplexity cost accounting, budgets, and dry-run estimates.

All dollar amounts come from ``config.MODEL_PRICES_USD_PER_MTOK`` — never hardcode
prices outside that table.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import config

logger = logging.getLogger(__name__)

COST_FILENAME = "cost.json"
STEP_INPUT_HASHES_FILENAME = "step_input_hashes.json"

_active_client: ContextVar[str] = ContextVar("cost_client_id", default="")
_active_run: ContextVar[str] = ContextVar("cost_run_id", default="")
_active_step: ContextVar[str] = ContextVar("cost_step_name", default="")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class BudgetReachedError(RuntimeError):
    """Raised when a cost or repair budget prevents further paid work."""

    def __init__(self, message: str, *, skipped: list[str] | None = None):
        super().__init__(message)
        self.skipped = list(skipped or [])


@dataclass
class CallRecord:
    ts: float
    provider: str  # claude | perplexity
    step: str
    model: str
    kind: str  # step | repair | retry | estimate
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    estimated_usd: float = 0.0
    input_chars: int = 0
    notes: str = ""


@dataclass
class StepCost:
    step: str
    calls: int = 0
    retries: int = 0
    repairs: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    perplexity_calls: int = 0
    estimated_usd: float = 0.0
    max_input_chars: int = 0
    oversize: bool = False
    models: list[str] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str = ""


def bind_run(client_id: str, run_id: str, step_name: str = "") -> tuple:
    """Bind cost recording to the current run/step. Returns tokens for reset."""
    t1 = _active_client.set(client_id or "")
    t2 = _active_run.set(run_id or "")
    t3 = _active_step.set(step_name or "")
    return t1, t2, t3


def reset_bind(tokens: tuple) -> None:
    t1, t2, t3 = tokens
    _active_step.reset(t3)
    _active_run.reset(t2)
    _active_client.reset(t1)


def _lock_for(client_id: str, run_id: str) -> threading.Lock:
    key = f"{client_id}/{run_id}"
    with _locks_guard:
        if key not in _locks:
            _locks[key] = threading.Lock()
        return _locks[key]


def _run_dir(client_id: str, run_id: str) -> Path:
    return Path(config.CLIENTS_DIR) / client_id / "runs" / run_id


def cost_path(client_id: str, run_id: str) -> Path:
    return _run_dir(client_id, run_id) / COST_FILENAME


def empty_cost_doc(*, client_id: str = "", run_id: str = "") -> dict[str, Any]:
    return {
        "version": 1,
        "client_id": client_id,
        "run_id": run_id,
        "updated_at": time.time(),
        "totals": {
            "estimated_usd": 0.0,
            "calls": 0,
            "retries": 0,
            "repairs": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "cache_write_tokens": 0,
            "perplexity_calls": 0,
            "cache_hit_rate_pct": None,
        },
        "budget": {
            "max_cost_usd": _max_cost_or_none(),
            "max_repair_calls": int(
                getattr(config, "MAX_REPAIR_CALLS_PER_RUN", 8) or 8
            ),
            "repairs_used": 0,
            "budget_reached": False,
            "skipped": [],
        },
        "steps": {},
        "calls": [],
    }


def _max_cost_or_none() -> float | None:
    raw = getattr(config, "MAX_COST_PER_ARTICLE", None)
    if raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return None if val <= 0 else val


def load_cost(client_id: str, run_id: str) -> dict[str, Any]:
    path = cost_path(client_id, run_id)
    if not path.is_file():
        return empty_cost_doc(client_id=client_id, run_id=run_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.exception("failed to read cost.json for %s/%s", client_id, run_id)
        return empty_cost_doc(client_id=client_id, run_id=run_id)
    if not isinstance(data, dict):
        return empty_cost_doc(client_id=client_id, run_id=run_id)
    data.setdefault("totals", empty_cost_doc()["totals"])
    data.setdefault("budget", empty_cost_doc()["budget"])
    data.setdefault("steps", {})
    data.setdefault("calls", [])
    return data


def save_cost(client_id: str, run_id: str, doc: dict[str, Any]) -> None:
    path = cost_path(client_id, run_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = dict(doc)
        doc["updated_at"] = time.time()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        tmp.replace(path)
    except OSError:
        logger.exception("failed to write cost.json for %s/%s", client_id, run_id)


def _normalize_model_key(model: str) -> str:
    m = (model or "").strip().lower()
    if "/" in m:
        m = m.split("/", 1)[-1]
    m = m.replace(".", "-")
    # claude-sonnet-4-6 / claude-sonnet-4.6 → claude-sonnet-4-6
    return m


def price_row_for_model(model: str) -> dict[str, float]:
    """Return {input, output, cached_input} USD per 1M tokens from the config table."""
    table = getattr(config, "MODEL_PRICES_USD_PER_MTOK", {}) or {}
    key = _normalize_model_key(model)
    if key in table:
        return dict(table[key])
    # Fuzzy: match longest prefix.
    best = None
    for name, row in table.items():
        if key.startswith(name) or name.startswith(key):
            if best is None or len(name) > len(best[0]):
                best = (name, row)
    if best:
        return dict(best[1])
    default = table.get("default") or {
        "input": 3.0,
        "output": 15.0,
        "cached_input": 0.30,
    }
    return dict(default)


def estimate_usd(
    *,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
) -> float:
    row = price_row_for_model(model)
    inp = max(0, int(input_tokens or 0))
    out = max(0, int(output_tokens or 0))
    cached = max(0, int(cached_input_tokens or 0))
    # Cached tokens are a subset of input on Anthropic; bill uncached remainder at input.
    uncached = max(0, inp - cached)
    usd = (
        (uncached / 1_000_000.0) * float(row.get("input", 0))
        + (cached / 1_000_000.0) * float(row.get("cached_input", row.get("input", 0)))
        + (out / 1_000_000.0) * float(row.get("output", 0))
    )
    return round(usd, 6)


def one_line_total(doc: dict[str, Any] | None) -> str:
    if not doc:
        return "Cost: —"
    totals = doc.get("totals") or {}
    usd = float(totals.get("estimated_usd") or 0)
    calls = int(totals.get("calls") or 0)
    hit = totals.get("cache_hit_rate_pct")
    hit_s = f", cache hit {hit}%" if hit is not None else ""
    budget = doc.get("budget") or {}
    flag = " · budget reached" if budget.get("budget_reached") else ""
    return f"Cost: ${usd:.4f} ({calls} calls{hit_s}){flag}"


def _recompute_totals(doc: dict[str, Any]) -> None:
    totals = {
        "estimated_usd": 0.0,
        "calls": 0,
        "retries": 0,
        "repairs": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "perplexity_calls": 0,
        "cache_hit_rate_pct": None,
    }
    for step in (doc.get("steps") or {}).values():
        totals["estimated_usd"] += float(step.get("estimated_usd") or 0)
        totals["calls"] += int(step.get("calls") or 0)
        totals["retries"] += int(step.get("retries") or 0)
        totals["repairs"] += int(step.get("repairs") or 0)
        totals["input_tokens"] += int(step.get("input_tokens") or 0)
        totals["output_tokens"] += int(step.get("output_tokens") or 0)
        totals["cached_input_tokens"] += int(step.get("cached_input_tokens") or 0)
        totals["cache_write_tokens"] += int(step.get("cache_write_tokens") or 0)
        totals["perplexity_calls"] += int(step.get("perplexity_calls") or 0)
    totals["estimated_usd"] = round(totals["estimated_usd"], 6)
    inp = totals["input_tokens"]
    cached = totals["cached_input_tokens"]
    if inp > 0:
        totals["cache_hit_rate_pct"] = round(100.0 * cached / inp, 1)
    doc["totals"] = totals
    budget = doc.setdefault("budget", {})
    budget["repairs_used"] = totals["repairs"]
    budget["max_cost_usd"] = _max_cost_or_none()
    budget["max_repair_calls"] = int(
        getattr(config, "MAX_REPAIR_CALLS_PER_RUN", 8) or 8
    )


def _step_bucket(doc: dict[str, Any], step: str) -> dict[str, Any]:
    steps = doc.setdefault("steps", {})
    if step not in steps:
        steps[step] = asdict(StepCost(step=step))
    return steps[step]


def record_call(
    *,
    client_id: str | None = None,
    run_id: str | None = None,
    step: str | None = None,
    provider: str,
    model: str,
    kind: str = "step",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    cache_write_tokens: int = 0,
    input_chars: int = 0,
    notes: str = "",
) -> dict[str, Any] | None:
    """Append a call to cost.json. Safe no-op when run context is missing."""
    cid = (client_id or _active_client.get() or "").strip()
    rid = (run_id or _active_run.get() or "").strip()
    step_name = (step or _active_step.get() or "unknown").strip() or "unknown"
    if not cid or not rid:
        return None

    usd = estimate_usd(
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
    )
    record = CallRecord(
        ts=time.time(),
        provider=provider,
        step=step_name,
        model=model,
        kind=kind,
        input_tokens=int(input_tokens or 0),
        output_tokens=int(output_tokens or 0),
        cached_input_tokens=int(cached_input_tokens or 0),
        cache_write_tokens=int(cache_write_tokens or 0),
        estimated_usd=usd,
        input_chars=int(input_chars or 0),
        notes=notes or "",
    )

    with _lock_for(cid, rid):
        doc = load_cost(cid, rid)
        bucket = _step_bucket(doc, step_name)
        bucket["calls"] = int(bucket.get("calls") or 0) + 1
        if kind == "retry":
            bucket["retries"] = int(bucket.get("retries") or 0) + 1
        if kind == "repair":
            bucket["repairs"] = int(bucket.get("repairs") or 0) + 1
        if provider == "perplexity":
            bucket["perplexity_calls"] = int(bucket.get("perplexity_calls") or 0) + 1
        bucket["input_tokens"] = int(bucket.get("input_tokens") or 0) + record.input_tokens
        bucket["output_tokens"] = int(bucket.get("output_tokens") or 0) + record.output_tokens
        bucket["cached_input_tokens"] = (
            int(bucket.get("cached_input_tokens") or 0) + record.cached_input_tokens
        )
        bucket["cache_write_tokens"] = (
            int(bucket.get("cache_write_tokens") or 0) + record.cache_write_tokens
        )
        bucket["estimated_usd"] = round(
            float(bucket.get("estimated_usd") or 0) + usd, 6
        )
        if record.input_chars:
            bucket["max_input_chars"] = max(
                int(bucket.get("max_input_chars") or 0), record.input_chars
            )
            threshold = int(getattr(config, "COST_INPUT_CHARS_WARN", 120_000) or 120_000)
            bucket["oversize"] = int(bucket["max_input_chars"]) >= threshold
        models = list(bucket.get("models") or [])
        if model and model not in models:
            models.append(model)
        bucket["models"] = models

        calls = list(doc.get("calls") or [])
        calls.append(asdict(record))
        # Keep the file bounded.
        doc["calls"] = calls[-500:]
        _recompute_totals(doc)
        save_cost(cid, rid, doc)
        return doc


def mark_step_skipped(
    client_id: str,
    run_id: str,
    step_name: str,
    *,
    reason: str,
) -> None:
    with _lock_for(client_id, run_id):
        doc = load_cost(client_id, run_id)
        bucket = _step_bucket(doc, step_name)
        bucket["skipped"] = True
        bucket["skip_reason"] = reason
        save_cost(client_id, run_id, doc)


def note_budget_skip(
    client_id: str,
    run_id: str,
    *,
    what: str,
) -> dict[str, Any]:
    with _lock_for(client_id, run_id):
        doc = load_cost(client_id, run_id)
        budget = doc.setdefault("budget", {})
        budget["budget_reached"] = True
        skipped = list(budget.get("skipped") or [])
        if what and what not in skipped:
            skipped.append(what)
        budget["skipped"] = skipped
        _recompute_totals(doc)
        save_cost(client_id, run_id, doc)
        return doc


def repairs_remaining(client_id: str = "", run_id: str = "") -> int:
    cid = (client_id or _active_client.get() or "").strip()
    rid = (run_id or _active_run.get() or "").strip()
    max_n = int(getattr(config, "MAX_REPAIR_CALLS_PER_RUN", 8) or 8)
    if not cid or not rid:
        return max_n
    doc = load_cost(cid, rid)
    used = int((doc.get("totals") or {}).get("repairs") or 0)
    return max(0, max_n - used)


def cost_remaining_ok(client_id: str = "", run_id: str = "") -> bool:
    """True when under the optional USD cap (or cap disabled)."""
    cap = _max_cost_or_none()
    if cap is None:
        return True
    cid = (client_id or _active_client.get() or "").strip()
    rid = (run_id or _active_run.get() or "").strip()
    if not cid or not rid:
        return True
    doc = load_cost(cid, rid)
    spent = float((doc.get("totals") or {}).get("estimated_usd") or 0)
    return spent < cap


def assert_can_call(*, kind: str = "step", label: str = "") -> None:
    """Raise BudgetReachedError when USD or repair budgets are exhausted."""
    cid = (_active_client.get() or "").strip()
    rid = (_active_run.get() or "").strip()
    if not cid or not rid:
        return
    if not cost_remaining_ok(cid, rid):
        what = f"paid call skipped ({kind}): {label or _active_step.get()}"
        note_budget_skip(cid, rid, what=what)
        raise BudgetReachedError(
            f"Budget reached: MAX_COST_PER_ARTICLE exceeded; skipped {what}",
            skipped=[what],
        )
    if kind == "repair" and repairs_remaining(cid, rid) <= 0:
        what = f"repair skipped: {label or _active_step.get()}"
        note_budget_skip(cid, rid, what=what)
        raise BudgetReachedError(
            f"Budget reached: MAX_REPAIR_CALLS_PER_RUN exhausted; skipped {what}",
            skipped=[what],
        )


def model_for_step(step_name: str) -> str:
    """Resolve Claude model for a step from STEP_MODELS, else CLAUDE_MODEL."""
    table = getattr(config, "STEP_MODELS", {}) or {}
    override = (table.get(step_name) or "").strip()
    if override:
        return override
    return (getattr(config, "CLAUDE_MODEL", "") or "claude-sonnet-4-6").strip()


# --- Step input hashing (rerun skip) -----------------------------------------

def _hash_blob(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:24]


def compute_step_input_hash(
    client_id: str,
    run_id: str,
    step_name: str,
    *,
    previous_artifact: str = "",
    extra: str = "",
) -> str:
    """Fingerprint of inputs that should force a step recompute when changed."""
    from . import artifacts

    parts = [f"step={step_name}", f"prev={_hash_blob(previous_artifact)}"]
    if extra:
        parts.append(f"extra={_hash_blob(extra)}")
    manifest = artifacts.read_run_manifest(client_id, run_id) or {}
    manual = manifest.get("manual_inputs") or {}
    if isinstance(manual, dict):
        parts.append(f"manual={_hash_blob(json.dumps(manual, sort_keys=True, default=str))}")
    # Upstream artifacts that typically feed this step.
    upstream = {
        "topic_card": [],
        "serp_research": ["topic_card"],
        "layout_research": ["serp_research", "topic_card"],
        "research": ["topic_card", "serp_research", "layout_research"],
        "source_research": ["topic_card", "research"],
        "research_audit": [
            "topic_card",
            "research",
            "atp_topic_research",
            "paa_faq_research",
            "case_study_research",
        ],
        "assignment_brief": ["topic_card", "research", "research_audit"],
        "outline": ["assignment_brief"],
        "draft": ["outline", "assignment_brief", "research_audit"],
        "fact_check": ["draft"],
        "meta_seo": ["draft", "assignment_brief"],
        "final_output": ["fact_check", "draft"],
    }.get(step_name, [])
    for name in upstream:
        try:
            body = artifacts.load_artifact(client_id, run_id, name)
        except FileNotFoundError:
            body = ""
        parts.append(f"{name}={_hash_blob(body)}")
    # Model + key settings that change outputs.
    parts.append(f"model={model_for_step(step_name)}")
    parts.append(f"cta_count={getattr(config, 'CTA_COUNT', 1)}")
    return _hash_blob("|".join(parts))


def load_step_hashes(client_id: str, run_id: str) -> dict[str, str]:
    path = _run_dir(client_id, run_id) / STEP_INPUT_HASHES_FILENAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_step_hash(client_id: str, run_id: str, step_name: str, digest: str) -> None:
    path = _run_dir(client_id, run_id) / STEP_INPUT_HASHES_FILENAME
    with _lock_for(client_id, run_id):
        data = load_step_hashes(client_id, run_id)
        data[step_name] = digest
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            logger.exception("could not save step input hash")


def should_skip_unchanged_step(
    client_id: str,
    run_id: str,
    step_name: str,
    *,
    previous_artifact: str = "",
    force: bool = False,
) -> tuple[bool, str]:
    """Return (skip, reason) when inputs match the last successful run of this step."""
    if force or not getattr(config, "SKIP_UNCHANGED_STEPS", True):
        return False, ""
    from . import artifacts

    try:
        artifacts.load_artifact(client_id, run_id, step_name)
    except FileNotFoundError:
        return False, ""
    digest = compute_step_input_hash(
        client_id, run_id, step_name, previous_artifact=previous_artifact
    )
    prior = load_step_hashes(client_id, run_id).get(step_name)
    if prior and prior == digest:
        return True, f"inputs unchanged (hash {digest})"
    return False, ""


# --- Dry-run estimate -------------------------------------------------------

_STEP_TOKEN_HEURISTICS: dict[str, tuple[int, int]] = {
    # (est input tokens, est output tokens) for a typical article run
    "topic_card": (3500, 900),
    "serp_research": (0, 0),  # Perplexity
    "layout_research": (0, 0),  # fetches only
    "research": (6000, 1600),
    "source_research": (0, 0),  # several Perplexity
    "research_audit": (7000, 1400),
    "assignment_brief": (6500, 1600),
    "outline": (5500, 1400),
    "draft": (8000, 3500),
    "fact_check": (9000, 2500),
    "meta_seo": (4500, 700),
    "final_output": (2000, 400),  # mostly code + small repairs
}

_PPLX_PER_CALL_USD = None  # resolved from price table


def _perplexity_call_usd() -> float:
    global _PPLX_PER_CALL_USD
    if _PPLX_PER_CALL_USD is not None:
        return _PPLX_PER_CALL_USD
    row = price_row_for_model("sonar")
    # Rough: ~2k in + 1.5k out per Sonar call.
    _PPLX_PER_CALL_USD = estimate_usd(
        model="sonar", input_tokens=2000, output_tokens=1500
    )
    return _PPLX_PER_CALL_USD


def estimate_run_cost(
    *,
    word_count: int = 2000,
    steps: list[str] | None = None,
    include_optional: bool = False,
    language: str = "en",
) -> dict[str, Any]:
    """Approximate USD before a run starts (no API calls)."""
    from . import pipeline_steps

    order = list(steps or getattr(pipeline_steps, "ARTICLE_STEP_ORDER", []) or [])
    order = [s for s in order if s != "content_to_cms"]
    wc = max(800, min(int(word_count or 2000), 6000))
    scale = wc / 2000.0
    lines: list[dict[str, Any]] = []
    total = 0.0
    claude_model = model_for_step("draft")
    pplx = _perplexity_call_usd()

    for step in order:
        model = model_for_step(step)
        if step == "serp_research":
            usd = pplx
            lines.append(
                {
                    "step": step,
                    "model": getattr(config, "PERPLEXITY_MODEL", "sonar"),
                    "estimated_usd": round(usd, 5),
                    "notes": "1 Perplexity call",
                }
            )
            total += usd
            continue
        if step == "source_research":
            usd = pplx * 3
            lines.append(
                {
                    "step": step,
                    "model": getattr(config, "PERPLEXITY_MODEL", "sonar"),
                    "estimated_usd": round(usd, 5),
                    "notes": "~3 Perplexity calls (ATP/PAA/case)",
                }
            )
            total += usd
            continue
        if step == "layout_research":
            lines.append(
                {
                    "step": step,
                    "model": "fetch",
                    "estimated_usd": 0.0,
                    "notes": "HTML fetches only",
                }
            )
            continue
        hin, hout = _STEP_TOKEN_HEURISTICS.get(step, (5000, 1200))
        if step == "draft":
            hout = int(min(5000, max(1800, wc * 1.5)))
            hin = int(8000 * min(1.4, scale))
        elif step in {"fact_check", "assignment_brief", "outline"}:
            hin = int(hin * min(1.3, scale))
            hout = int(hout * min(1.2, scale))
        usd = estimate_usd(
            model=model, input_tokens=hin, output_tokens=hout, cached_input_tokens=int(hin * 0.35)
        )
        lines.append(
            {
                "step": step,
                "model": model,
                "estimated_usd": round(usd, 5),
                "est_input_tokens": hin,
                "est_output_tokens": hout,
            }
        )
        total += usd

    optional: list[dict[str, Any]] = []
    if include_optional or getattr(config, "EDITOR_REVIEW_ENABLED", False):
        opt_usd = estimate_usd(
            model=claude_model, input_tokens=7000, output_tokens=1200, cached_input_tokens=2000
        )
        optional.append(
            {
                "feature": "editor_review",
                "estimated_usd": round(opt_usd, 5),
                "enabled": bool(getattr(config, "EDITOR_REVIEW_ENABLED", False)),
            }
        )
        if include_optional:
            total += opt_usd

    return {
        "word_count": wc,
        "language": language,
        "steps": lines,
        "optional": optional,
        "estimated_usd": round(total, 5),
        "one_line": f"Estimated cost: ${total:.4f} for ~{wc} words ({len(order)} steps)",
        "pricing_note": "Uses MODEL_PRICES_USD_PER_MTOK; actual spend varies with cache hits and repairs.",
    }


def cheaper_step_models_doc() -> dict[str, Any]:
    """Document which steps can safely use a cheaper model (A/B via STEP_MODELS)."""
    strong = (getattr(config, "CLAUDE_MODEL", "") or "claude-sonnet-4-6").strip()
    return {
        "default_model": strong,
        "keep_strong": ["draft", "fact_check", "supporting_posts"],
        "safe_cheaper": [
            {
                "step": "topic_card",
                "why": "Short structured card; format is constrained.",
            },
            {
                "step": "meta_seo",
                "why": "Title/meta/slug only; small output.",
            },
            {
                "step": "research_audit",
                "why": "Structured audit checklist; prefers recall over prose style.",
            },
            {
                "step": "outline",
                "why": "Outline structure; can A/B a lighter model.",
            },
            {
                "step": "assignment_brief",
                "why": "Structured brief fields; optional cheaper model.",
            },
        ],
        "how": "Set STEP_MODELS as JSON, e.g. "
        '{"topic_card":"anthropic/claude-haiku-4.5","meta_seo":"anthropic/claude-haiku-4.5"}. '
        "Leave unset to keep current behaviour.",
        "current": dict(getattr(config, "STEP_MODELS", {}) or {}),
    }


__all__ = [
    "BudgetReachedError",
    "COST_FILENAME",
    "assert_can_call",
    "bind_run",
    "cheaper_step_models_doc",
    "compute_step_input_hash",
    "cost_path",
    "cost_remaining_ok",
    "empty_cost_doc",
    "estimate_run_cost",
    "estimate_usd",
    "load_cost",
    "mark_step_skipped",
    "model_for_step",
    "note_budget_skip",
    "one_line_total",
    "price_row_for_model",
    "record_call",
    "repairs_remaining",
    "reset_bind",
    "save_cost",
    "save_step_hash",
    "should_skip_unchanged_step",
]
