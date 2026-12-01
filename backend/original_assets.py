"""Per-run original assets + workspace proof library (anti-commodity content).

Never invent case studies, stats, quotes, customer names or certifications.
When proof is missing, say so.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

PROOF_LIBRARY_FILENAME = "proof_library.md"
PROOF_LIBRARY_LABEL = "Proof library (client-only assets)"

PROOF_LIBRARY_PLACEHOLDER = """# Proof library

Client-only facts the article pipeline may use. Do **not** invent anything
that is not listed here or in the per-article Original Assets field.

## Case studies (with links and numbers)
- Client / project:
- Outcome (exact numbers only):
- Source URL or internal note:
- OK to name publicly? (yes/no):

## Certifications & credentials
- …

## Product facts
- …

## Pricing / timeline facts
- …

## SME quotes (verbatim)
- "…" — Name, Role

## Do not claim
- …
"""

_STOP_PROPER = frozenset(
    {
        "The",
        "This",
        "That",
        "These",
        "Those",
        "When",
        "Where",
        "What",
        "Which",
        "While",
        "With",
        "From",
        "Into",
        "After",
        "Before",
        "About",
        "Above",
        "Under",
        "Over",
        "None",
        "Provided",
        "Original",
        "Assets",
        "Proof",
        "Library",
        "Case",
        "Study",
        "Studies",
        "Client",
        "Company",
        "Product",
        "Pricing",
        "Timeline",
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    }
)

_NUMBER_RE = re.compile(
    r"(?<![A-Za-z])(\d{1,3}(?:,\d{3})+|\d+)(?:[.,]\d+)?%?"
)
_PROPER_RE = re.compile(
    r"\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+){0,3})\b"
)
_PLACEHOLDER_ONLY_RE = re.compile(
    r"(?is)^\s*#\s*Proof library\b.*Do \*\*not\*\* invent.*## Do not claim\s*[-–—]?\s*…?\s*$"
)


def original_assets_from_manual(manual: Mapping[str, Any] | None) -> str:
    if not isinstance(manual, dict):
        return ""
    return (
        manual.get("Original Assets")
        or manual.get("original_assets")
        or ""
    ).strip()


def load_proof_library(client_id: str) -> str:
    from . import artifacts
    from . import config

    path = config.CLIENTS_DIR / client_id / "context" / PROOF_LIBRARY_FILENAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    return (text or "").strip()


def is_empty_or_placeholder(text: str | None) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    if raw == PROOF_LIBRARY_PLACEHOLDER.strip():
        return True
    # Real assets almost always include a number or a proper noun.
    if extract_distinctive_tokens(raw):
        return False
    # Treat near-empty templates (only headings / ellipses) as empty.
    substance = re.sub(r"(?m)^#+.*$", " ", raw)
    substance = re.sub(r"(?i)\b(case studies|certifications|product facts|"
                       r"pricing|timeline|sme quotes|do not claim|client|"
                       r"project|outcome|source url|internal note)\b", " ", substance)
    substance = re.sub(r"[.…\-\*\s:_]", "", substance)
    if len(substance) < 12:
        return True
    return False


def combined_assets_text(
    *,
    manual: Mapping[str, Any] | None = None,
    proof_library: str | None = None,
    client_id: str | None = None,
) -> str:
    """Merge per-article original assets with workspace proof library."""
    parts: list[str] = []
    per_run = original_assets_from_manual(manual)
    if per_run and not is_empty_or_placeholder(per_run):
        parts.append(per_run)
    library = proof_library
    if library is None and client_id:
        library = load_proof_library(client_id)
    if library and not is_empty_or_placeholder(library):
        parts.append(library.strip())
    return "\n\n".join(parts).strip()


def has_usable_assets(
    *,
    manual: Mapping[str, Any] | None = None,
    proof_library: str | None = None,
    client_id: str | None = None,
) -> bool:
    return bool(
        combined_assets_text(
            manual=manual, proof_library=proof_library, client_id=client_id
        )
    )


def extract_distinctive_tokens(asset_text: str) -> list[str]:
    """Numbers and proper-noun phrases that should reappear if assets were used."""
    text = asset_text or ""
    seen: set[str] = set()
    out: list[str] = []
    for match in _NUMBER_RE.finditer(text):
        token = match.group(0)
        key = token.lower()
        if key not in seen:
            seen.add(key)
            out.append(token)
    for match in _PROPER_RE.finditer(text):
        token = match.group(1).strip()
        first = token.split()[0] if token else ""
        if first in _STOP_PROPER:
            continue
        if len(token) < 3:
            continue
        key = token.lower()
        if key not in seen:
            seen.add(key)
            out.append(token)
    return out


def assets_reflected_in_body(asset_text: str, body: str, *, min_hits: int = 2) -> bool:
    """True when distinctive asset numbers/names appear in the article body."""
    tokens = extract_distinctive_tokens(asset_text)
    if not tokens:
        # Fall back: require a 6+ char word from assets to appear.
        words = [
            w
            for w in re.findall(r"[A-Za-zÀ-ÿ]{6,}", asset_text or "")
            if w.lower() not in {"client", "project", "outcome", "source", "publicly"}
        ]
        if not words:
            return False
        body_l = (body or "").lower()
        return any(w.lower() in body_l for w in words[:8])
    body_l = (body or "").lower()
    hits = sum(1 for t in tokens if t.lower() in body_l)
    need = min(max(1, min_hits), len(tokens))
    return hits >= need


def format_original_assets_block(
    *,
    manual: Mapping[str, Any] | None = None,
    proof_library: str | None = None,
    client_id: str | None = None,
) -> str:
    """Prompt block for research audit / brief / draft (uncached unique suffix)."""
    combined = combined_assets_text(
        manual=manual, proof_library=proof_library, client_id=client_id
    )
    lines = [
        "=== ORIGINAL ASSETS (client-only — use verbatim; never invent) ===",
        "Use only facts, numbers, quotes, customer names and certifications listed here",
        "or in the workspace proof_library.md. Do not change numbers. If an asset is",
        "missing for a section, write an honest limitation (what to measure / unknown)",
        "instead of inventing a case study, statistic, quote or certification.",
        "",
    ]
    if not combined:
        lines.append("STATUS: NONE PROVIDED")
        lines.append(
            "No per-article Original Assets and no usable proof_library.md content."
        )
        lines.append(
            "Brief must set ORIGINAL VALUE: NONE PROVIDED and flag the gap for the editor."
        )
    else:
        lines.append("STATUS: PROVIDED")
        lines.append("---ASSET TEXT---")
        lines.append(combined)
        lines.append("---END ASSET TEXT---")
    lines.append("=== END ORIGINAL ASSETS ===")
    return "\n".join(lines).strip() + "\n"


def format_original_assets_block_for_run(client_id: str, run_id: str) -> str:
    from . import artifacts

    manifest = artifacts.read_run_manifest(client_id, run_id) or {}
    manual = manifest.get("manual_inputs")
    return format_original_assets_block(
        manual=manual if isinstance(manual, dict) else None,
        client_id=client_id,
    )


def editorial_notice_for_manual(manual: Mapping[str, Any] | None) -> str:
    """Strong form reminder injected into early steps when assets are empty."""
    if has_usable_assets(manual=manual):
        return (
            "\n\n=== ORIGINAL ASSETS (from article form) ===\n"
            "Per-article original assets were provided. Prefer them for proof sections; "
            "keep numbers verbatim; never invent extra case studies or stats.\n"
        )
    return (
        "\n\n=== ORIGINAL ASSETS (MISSING — STRONGLY PREFERRED) ===\n"
        "No per-article Original Assets were provided. Check workspace proof_library.md. "
        "If neither has usable client-only proof, the brief must say "
        "ORIGINAL VALUE: NONE PROVIDED and the final lead-gen report will warn. "
        "Do not invent case studies, statistics, quotes, customer names or certifications.\n"
    )


__all__ = [
    "PROOF_LIBRARY_FILENAME",
    "PROOF_LIBRARY_LABEL",
    "PROOF_LIBRARY_PLACEHOLDER",
    "assets_reflected_in_body",
    "combined_assets_text",
    "editorial_notice_for_manual",
    "extract_distinctive_tokens",
    "format_original_assets_block",
    "format_original_assets_block_for_run",
    "has_usable_assets",
    "is_empty_or_placeholder",
    "load_proof_library",
    "original_assets_from_manual",
]
