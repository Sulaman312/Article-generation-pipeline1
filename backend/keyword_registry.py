"""Per-workspace keyword registry — anti-cannibalisation / scaled-content guard.

Stores published/created articles per client. Compared at topic_card (before
expensive research). Registers on final_output; updates URL/status after CMS.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from . import artifacts
from . import config
from . import playbooks

logger = logging.getLogger(__name__)

REGISTRY_FILENAME = "keyword_registry.json"
REGISTRY_VERSION = 1

_TOKEN_RE = re.compile(r"[a-z0-9àâäéèêëïîôùûüçœæ]+", re.IGNORECASE)
_STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "for",
        "to",
        "in",
        "on",
        "with",
        "how",
        "what",
        "why",
        "when",
        "your",
        "you",
        "vs",
        "versus",
        "de",
        "la",
        "le",
        "les",
        "un",
        "une",
        "des",
        "et",
        "ou",
        "pour",
        "dans",
    }
)


class KeywordCannibalizationError(RuntimeError):
    """Hard block: near-duplicate keyword + same intent without override."""


@dataclass(frozen=True)
class RegistryHit:
    kind: str  # block | cross_intent | similar | pace_warn
    score: float
    article: dict[str, Any]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "score": round(self.score, 4),
            "article": dict(self.article),
            "message": self.message,
        }


def _registry_path(client_id: str) -> Path:
    return Path(config.CLIENTS_DIR) / client_id / REGISTRY_FILENAME


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _empty_registry() -> dict[str, Any]:
    return {"version": REGISTRY_VERSION, "articles": []}


def load_registry(client_id: str) -> dict[str, Any]:
    path = _registry_path(client_id)
    if not path.is_file():
        return _empty_registry()
    try:
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("keyword_registry: corrupt or unreadable %s", path)
        return _empty_registry()
    if not isinstance(data, dict):
        return _empty_registry()
    articles = data.get("articles")
    if not isinstance(articles, list):
        articles = []
    return {"version": REGISTRY_VERSION, "articles": articles}


def save_registry(client_id: str, payload: dict[str, Any]) -> Path:
    path = _registry_path(client_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "version": REGISTRY_VERSION,
        "articles": list(payload.get("articles") or []),
    }
    artifacts._write_json_atomic(path, body)
    return path


def light_stem(token: str) -> str:
    """Light English plural/tense fold — prefer safe -s over aggressive -es."""
    t = (token or "").lower().strip()
    if len(t) <= 3:
        return t
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith(("ingly", "edly")) and len(t) > 6:
        return t[:-4]
    if t.endswith("ing") and len(t) > 5:
        return t[:-3]
    if t.endswith("ied") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith("ed") and len(t) > 4:
        return t[:-2]
    if t.endswith("ly") and len(t) > 4:
        return t[:-2]
    # Simple plurals: cats→cat, guides→guide (not guid).
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]
    return t


def normalize_tokens(text: str) -> frozenset[str]:
    raw = (text or "").lower()
    tokens = []
    for m in _TOKEN_RE.finditer(raw):
        tok = m.group(0).lower()
        if tok in _STOP or len(tok) < 2:
            continue
        tokens.append(light_stem(tok))
    return frozenset(tokens)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def duplicate_threshold() -> float:
    try:
        return float(getattr(config, "KEYWORD_DUPLICATE_JACCARD", 0.85) or 0.85)
    except (TypeError, ValueError):
        return 0.85


def similar_threshold() -> float:
    try:
        return float(getattr(config, "KEYWORD_SIMILAR_JACCARD", 0.55) or 0.55)
    except (TypeError, ValueError):
        return 0.55


def max_new_articles_per_week() -> int:
    try:
        return max(0, int(getattr(config, "MAX_NEW_ARTICLES_PER_WEEK", 0) or 0))
    except (TypeError, ValueError):
        return 0


def registry_enabled() -> bool:
    return bool(getattr(config, "KEYWORD_REGISTRY_ENABLED", True))


def override_from_manual(manual: Mapping[str, Any] | None) -> bool:
    if not isinstance(manual, dict):
        return False
    for key in (
        "Allow Duplicate Keyword",
        "allow_duplicate_keyword",
        "keyword_override",
        "Keyword Override",
    ):
        raw = str(manual.get(key) or "").strip().lower()
        if raw in {"1", "true", "yes", "y", "on", "override"}:
            return True
    return False


def primary_keyword_from_manual(manual: Mapping[str, Any] | None) -> str:
    if not isinstance(manual, dict):
        return ""
    for key in ("Seed Keyword", "seed_keyword", "Topic", "topic", "PRIMARY KEYWORD"):
        val = str(manual.get(key) or "").strip()
        if val:
            # Topic may be multi-line; use first line.
            return val.split("\n", 1)[0].strip()[:200]
    return ""


def secondary_keywords_from_manual(manual: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(manual, dict):
        return []
    raw = (
        manual.get("Secondary Keywords")
        or manual.get("secondary_keywords")
        or ""
    )
    parts = re.split(r"[,;\n]+", str(raw))
    return [p.strip() for p in parts if p.strip()][:12]


def _article_label(article: dict[str, Any]) -> str:
    title = (article.get("title") or "").strip()
    kw = (article.get("primary_keyword") or "").strip()
    run_id = (article.get("run_id") or "").strip()
    bits = [b for b in (title or kw, f"run={run_id}" if run_id else "", f"intent={article.get('intent') or '?'}") if b]
    return " | ".join(bits)


def find_matches(
    client_id: str,
    *,
    primary_keyword: str,
    intent: str,
    exclude_run_id: str | None = None,
) -> list[RegistryHit]:
    """Compare keyword+intent against registry. Does not raise."""
    if not registry_enabled():
        return []
    kw = (primary_keyword or "").strip()
    if not kw:
        return []
    intent_n = playbooks.coerce_intent(intent)
    tokens = normalize_tokens(kw)
    dup_t = duplicate_threshold()
    sim_t = similar_threshold()
    hits: list[RegistryHit] = []
    for article in load_registry(client_id).get("articles") or []:
        if not isinstance(article, dict):
            continue
        if exclude_run_id and article.get("run_id") == exclude_run_id:
            continue
        other_kw = (article.get("primary_keyword") or "").strip()
        if not other_kw:
            continue
        score = jaccard(tokens, normalize_tokens(other_kw))
        other_intent = playbooks.coerce_intent(article.get("intent"))
        label = _article_label(article)
        if score >= dup_t:
            if other_intent == intent_n:
                hits.append(
                    RegistryHit(
                        kind="block",
                        score=score,
                        article=article,
                        message=(
                            f"Near-duplicate primary keyword for the same intent "
                            f"({intent_n}). Conflicts with existing article: {label} "
                            f"(similarity={score:.2f}). Pass Allow Duplicate Keyword=Yes "
                            f"to override, or change the keyword/intent."
                        ),
                    )
                )
            else:
                hits.append(
                    RegistryHit(
                        kind="cross_intent",
                        score=score,
                        article=article,
                        message=(
                            f"Same/near keyword with DIFFERENT intent ({other_intent} vs "
                            f"{intent_n}). Link plan: informational ↔ commercial/solution "
                            f"pages should cross-link. Existing: {label}."
                        ),
                    )
                )
        elif score >= sim_t:
            hits.append(
                RegistryHit(
                    kind="similar",
                    score=score,
                    article=article,
                    message=(
                        f"Similar keyword to existing article ({label}, "
                        f"similarity={score:.2f}). Consider merging into that page "
                        f"instead of publishing a near-duplicate."
                    ),
                )
            )
    # Prefer strongest block first.
    kind_order = {"block": 0, "cross_intent": 1, "similar": 2, "pace_warn": 3}
    hits.sort(key=lambda h: (kind_order.get(h.kind, 9), -h.score))
    return hits


def weekly_pace_warning(client_id: str) -> RegistryHit | None:
    cap = max_new_articles_per_week()
    if cap <= 0:
        return None
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    count = 0
    for article in load_registry(client_id).get("articles") or []:
        if not isinstance(article, dict):
            continue
        raw = (article.get("created_at") or "").strip()
        if not raw:
            continue
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts >= cutoff:
            count += 1
    if count >= cap:
        return RegistryHit(
            kind="pace_warn",
            score=float(count),
            article={},
            message=(
                f"Publishing pace: {count} article(s) registered in the last 7 days "
                f"(cap MAX_NEW_ARTICLES_PER_WEEK={cap}). Consider slowing new pages "
                f"to reduce scaled-content risk."
            ),
        )
    return None


def evaluate_topic_card(
    client_id: str,
    run_id: str,
    manual: Mapping[str, Any] | None,
) -> tuple[list[RegistryHit], list[str]]:
    """Return (hits, topic_card_notes). Raises KeywordCannibalizationError if blocked."""
    if not registry_enabled():
        return [], []
    primary = primary_keyword_from_manual(manual)
    intent = playbooks.intent_from_manual(manual)
    hits = find_matches(
        client_id,
        primary_keyword=primary,
        intent=intent,
        exclude_run_id=run_id,
    )
    pace = weekly_pace_warning(client_id)
    if pace:
        hits.append(pace)

    override = override_from_manual(manual)
    blocks = [h for h in hits if h.kind == "block"]
    if blocks and not override:
        raise KeywordCannibalizationError(blocks[0].message)

    notes: list[str] = []
    for h in hits:
        if h.kind == "block" and override:
            notes.append(f"OVERRIDE: {h.message}")
        elif h.kind == "cross_intent":
            notes.append(
                "KEYWORD LINK PLAN: "
                + h.message
                + " Add reciprocal internal links between these pages."
            )
        elif h.kind == "similar":
            notes.append("KEYWORD WARNING: " + h.message)
        elif h.kind == "pace_warn":
            notes.append("PUBLISHING PACE: " + h.message)
    return hits, notes


def append_notes_to_topic_card(text: str, notes: list[str]) -> str:
    if not notes:
        return text
    block = (
        "\n\n## Keyword registry notes\n"
        + "\n".join(f"- {n}" for n in notes)
        + "\n"
    )
    # Prefer inserting before end marker if present.
    end = "---TOPIC CARD END---"
    if end in (text or ""):
        return (text or "").replace(end, block + end, 1)
    return (text or "") + block


def upsert_article(
    client_id: str,
    *,
    run_id: str,
    primary_keyword: str,
    secondary_keywords: list[str] | None = None,
    intent: str = "informational",
    title: str = "",
    slug: str = "",
    url: str = "",
    status: str = "created",
) -> dict[str, Any]:
    """Insert or update a registry row keyed by run_id (atomic write)."""
    reg = load_registry(client_id)
    articles: list[dict[str, Any]] = [
        a for a in (reg.get("articles") or []) if isinstance(a, dict)
    ]
    existing = next((a for a in articles if a.get("run_id") == run_id), None)
    now = _now_iso()
    if existing:
        row = dict(existing)
        if primary_keyword:
            row["primary_keyword"] = primary_keyword
        if secondary_keywords is not None:
            row["secondary_keywords"] = list(secondary_keywords)
        if intent:
            row["intent"] = playbooks.coerce_intent(intent)
        if title:
            row["title"] = title
        if slug:
            row["slug"] = slug
        if url:
            row["url"] = url
        if status:
            row["status"] = status
        row["updated_at"] = now
        articles = [row if a.get("run_id") == run_id else a for a in articles]
    else:
        row = {
            "id": str(uuid.uuid4()),
            "run_id": run_id,
            "primary_keyword": (primary_keyword or "").strip(),
            "secondary_keywords": list(secondary_keywords or []),
            "intent": playbooks.coerce_intent(intent),
            "title": (title or "").strip(),
            "slug": (slug or "").strip(),
            "url": (url or "").strip(),
            "created_at": now,
            "updated_at": now,
            "status": status or "created",
        }
        articles.append(row)
    save_registry(client_id, {"articles": articles})
    return row


def register_from_final_output(client_id: str, run_id: str, article_md: str = "") -> dict[str, Any] | None:
    """Best-effort register after final_output. Never raises to callers."""
    if not registry_enabled():
        return None
    try:
        from . import hard_gates

        manifest = artifacts.read_run_manifest(client_id, run_id) or {}
        manual = manifest.get("manual_inputs")
        if not isinstance(manual, dict):
            manual = {}
        topic_card = ""
        brief = ""
        try:
            topic_card = artifacts.load_artifact(client_id, run_id, "topic_card")
        except FileNotFoundError:
            pass
        try:
            brief = artifacts.load_artifact(client_id, run_id, "assignment_brief")
        except FileNotFoundError:
            pass
        primary = (
            hard_gates.parse_primary_keyword(topic_card, brief, article_md)
            or primary_keyword_from_manual(manual)
        )
        title = ""
        for line in (article_md or "").splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        if not title:
            title = (manifest.get("topic") or "").strip()
        return upsert_article(
            client_id,
            run_id=run_id,
            primary_keyword=primary,
            secondary_keywords=secondary_keywords_from_manual(manual),
            intent=playbooks.intent_from_manual(manual),
            title=title,
            status="final_output",
        )
    except Exception:
        logger.exception(
            "keyword_registry: failed to register final_output %s/%s",
            client_id,
            run_id,
        )
        return None


def update_from_cms(
    client_id: str,
    run_id: str,
    *,
    slug: str = "",
    url: str = "",
    title: str = "",
    status: str = "cms_draft",
) -> dict[str, Any] | None:
    if not registry_enabled():
        return None
    try:
        reg = load_registry(client_id)
        existing = next(
            (
                a
                for a in (reg.get("articles") or [])
                if isinstance(a, dict) and a.get("run_id") == run_id
            ),
            None,
        )
        if existing:
            return upsert_article(
                client_id,
                run_id=run_id,
                primary_keyword=existing.get("primary_keyword") or "",
                secondary_keywords=list(existing.get("secondary_keywords") or []),
                intent=existing.get("intent") or "informational",
                title=title or existing.get("title") or "",
                slug=slug or existing.get("slug") or "",
                url=url or existing.get("url") or "",
                status=status,
            )
        # CMS without prior final_output registration — create a thin row.
        manifest = artifacts.read_run_manifest(client_id, run_id) or {}
        manual = manifest.get("manual_inputs")
        return upsert_article(
            client_id,
            run_id=run_id,
            primary_keyword=primary_keyword_from_manual(
                manual if isinstance(manual, dict) else None
            ),
            secondary_keywords=secondary_keywords_from_manual(
                manual if isinstance(manual, dict) else None
            ),
            intent=playbooks.intent_from_manual(
                manual if isinstance(manual, dict) else None
            ),
            title=title or (manifest.get("topic") or ""),
            slug=slug,
            url=url,
            status=status,
        )
    except Exception:
        logger.exception(
            "keyword_registry: failed CMS update %s/%s", client_id, run_id
        )
        return None


def build_clusters(client_id: str) -> list[dict[str, Any]]:
    """Group similar keywords; mark one pillar per cluster (prefer informational)."""
    articles = [
        a
        for a in (load_registry(client_id).get("articles") or [])
        if isinstance(a, dict) and (a.get("primary_keyword") or "").strip()
    ]
    sim_t = similar_threshold()
    n = len(articles)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    token_sets = [normalize_tokens(a.get("primary_keyword") or "") for a in articles]
    for i in range(n):
        for j in range(i + 1, n):
            if jaccard(token_sets[i], token_sets[j]) >= sim_t:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    clusters: list[dict[str, Any]] = []
    for idxs in groups.values():
        members = [articles[i] for i in idxs]
        pillar = None
        for a in members:
            if playbooks.coerce_intent(a.get("intent")) == "informational":
                pillar = a
                break
        if pillar is None:
            members_sorted = sorted(
                members, key=lambda a: a.get("created_at") or ""
            )
            pillar = members_sorted[0]
        supporting = [a for a in members if a.get("id") != pillar.get("id")]
        clusters.append(
            {
                "pillar": pillar,
                "supporting": supporting,
                "size": len(members),
                "label": (pillar.get("primary_keyword") or pillar.get("title") or "cluster"),
            }
        )
    clusters.sort(key=lambda c: (-c["size"], c["label"].lower()))
    return clusters


def format_internal_link_candidates(
    client_id: str,
    *,
    exclude_run_id: str | None = None,
    limit: int = 24,
) -> str:
    """Shared-doc block of real registry URLs/slugs for the brief (never invent)."""
    articles = [
        a
        for a in (load_registry(client_id).get("articles") or [])
        if isinstance(a, dict)
        and (not exclude_run_id or a.get("run_id") != exclude_run_id)
        and (
            (a.get("url") or "").strip()
            or (a.get("slug") or "").strip()
            or (a.get("title") or "").strip()
        )
    ]
    lines = [
        "=== INTERNAL LINK CANDIDATES (keyword registry — real pages only) ===",
        "Use only these published/created pages for internal links. Never invent URLs.",
        "Prefer reciprocal links when intents differ for the same keyword family.",
        "",
    ]
    if not articles:
        lines.append("(none registered yet)")
        lines.append("=== END INTERNAL LINK CANDIDATES ===")
        return "\n".join(lines).strip() + "\n"

    # Prefer entries with URLs, then slugs.
    def sort_key(a: dict[str, Any]) -> tuple:
        return (
            0 if (a.get("url") or "").strip() else 1,
            0 if (a.get("slug") or "").strip() else 1,
            (a.get("created_at") or ""),
        )

    articles.sort(key=sort_key)
    for a in articles[: max(1, limit)]:
        title = (a.get("title") or a.get("primary_keyword") or "Untitled").strip()
        href = (a.get("url") or "").strip()
        if not href:
            slug = (a.get("slug") or "").strip()
            href = f"/{slug}" if slug else "(no url yet — skip or use form Internal Links)"
        intent = a.get("intent") or "?"
        kw = a.get("primary_keyword") or ""
        lines.append(
            f"- [{title}]({href}) — keyword: {kw}; intent: {intent}; "
            f"status: {a.get('status') or '?'}"
        )
    lines.append("=== END INTERNAL LINK CANDIDATES ===")
    return "\n".join(lines).strip() + "\n"


def format_internal_link_candidates_for_run(client_id: str, run_id: str) -> str:
    return format_internal_link_candidates(client_id, exclude_run_id=run_id)


def registry_payload_for_api(client_id: str) -> dict[str, Any]:
    reg = load_registry(client_id)
    return {
        "client_id": client_id,
        "version": reg.get("version", REGISTRY_VERSION),
        "articles": reg.get("articles") or [],
        "clusters": build_clusters(client_id),
        "settings": {
            "enabled": registry_enabled(),
            "duplicate_jaccard": duplicate_threshold(),
            "similar_jaccard": similar_threshold(),
            "max_new_articles_per_week": max_new_articles_per_week(),
        },
    }


__all__ = [
    "KeywordCannibalizationError",
    "REGISTRY_FILENAME",
    "RegistryHit",
    "append_notes_to_topic_card",
    "build_clusters",
    "evaluate_topic_card",
    "find_matches",
    "format_internal_link_candidates",
    "format_internal_link_candidates_for_run",
    "jaccard",
    "light_stem",
    "load_registry",
    "normalize_tokens",
    "override_from_manual",
    "primary_keyword_from_manual",
    "register_from_final_output",
    "registry_payload_for_api",
    "save_registry",
    "update_from_cms",
    "upsert_article",
    "weekly_pace_warning",
]
