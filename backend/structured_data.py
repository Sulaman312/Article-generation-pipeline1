"""Trust signals + JSON-LD for published articles (opt-in per workspace).

Structured data must match visible content. FAQPage is copied from the FAQ
section only — never invented. dateModified updates only when the content hash
changes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from . import artifacts
from . import faq_schema

logger = logging.getLogger(__name__)

TRUST_META_FILENAME = "trust_meta.json"

_BYLINE_BLOCK_RE = re.compile(
    r"(?is)\n*<!--\s*TRUST BYLINES\s*-->.*?<!--\s*/TRUST BYLINES\s*-->\n*"
)
_JSONLD_SCRIPT_RE = re.compile(
    r"(?is)<script\s+type=[\"']application/ld\+json[\"'][^>]*>.*?</script>"
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def trust_enabled(config: Mapping[str, Any] | None) -> bool:
    if not isinstance(config, dict):
        return False
    raw = config.get("enabled")
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_trust_config(client_id: str = "") -> dict[str, Any]:
    """Workspace ``trust`` block. Default ``enabled=False`` (opt-in)."""
    meta = artifacts.read_workspace_meta(client_id) if client_id else {}
    raw = meta.get("trust") if isinstance(meta, dict) else None
    trust = dict(raw) if isinstance(raw, dict) else {}

    def s(key: str, default: str = "") -> str:
        if key not in trust or trust[key] is None:
            return default
        return str(trust[key]).strip()

    enabled = trust_enabled(trust)
    return {
        "enabled": enabled,
        "author_name": s("author_name"),
        "author_bio": s("author_bio"),
        "author_credentials": s("author_credentials"),
        "reviewer_name": s("reviewer_name"),
        "reviewer_credentials": s("reviewer_credentials"),
        "organisation_name": s("organisation_name"),
        "organisation_logo_url": s("organisation_logo_url"),
        "field_author": s("field_author", "authour"),
        "field_reviewer": s("field_reviewer"),
        "field_organisation": s("field_organisation"),
        "field_json_ld": s("field_json_ld"),
        "inject_visible_bylines": trust.get("inject_visible_bylines", True) not in (
            False,
            "0",
            "false",
            "no",
            "off",
        ),
        "inject_json_ld_in_body": trust.get("inject_json_ld_in_body", True) not in (
            False,
            "0",
            "false",
            "no",
            "off",
        ),
    }


def public_trust_settings(client_id: str) -> dict[str, Any]:
    cfg = resolve_trust_config(client_id)
    return dict(cfg)


def merge_trust_settings(existing: dict | None, patch: dict | None) -> dict:
    base = dict(existing) if isinstance(existing, dict) else {}
    incoming = dict(patch) if isinstance(patch, dict) else {}
    keys = (
        "enabled",
        "author_name",
        "author_bio",
        "author_credentials",
        "reviewer_name",
        "reviewer_credentials",
        "organisation_name",
        "organisation_logo_url",
        "field_author",
        "field_reviewer",
        "field_organisation",
        "field_json_ld",
        "inject_visible_bylines",
        "inject_json_ld_in_body",
    )
    for key in keys:
        if key not in incoming:
            continue
        value = incoming[key]
        if key == "enabled":
            if isinstance(value, bool):
                base["enabled"] = value
            else:
                base["enabled"] = str(value or "").strip().lower() in {
                    "1",
                    "true",
                    "yes",
                    "on",
                }
            continue
        if key in ("inject_visible_bylines", "inject_json_ld_in_body"):
            if isinstance(value, bool):
                base[key] = value
            else:
                base[key] = str(value or "").strip().lower() not in {
                    "0",
                    "false",
                    "no",
                    "off",
                }
            continue
        if value is None:
            continue
        base[key] = str(value).strip()
    if "enabled" not in base:
        base["enabled"] = False
    return base


def normalize_for_hash(markdown: str) -> str:
    text = faq_schema.strip_faq_schema_block(markdown or "")
    text = _BYLINE_BLOCK_RE.sub("\n", text)
    text = _JSONLD_SCRIPT_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def content_hash(markdown: str) -> str:
    return hashlib.sha256(normalize_for_hash(markdown).encode("utf-8")).hexdigest()


def _trust_meta_path(client_id: str, run_id: str):
    return artifacts.get_run_dir(client_id, run_id) / TRUST_META_FILENAME


def load_trust_meta(client_id: str, run_id: str) -> dict[str, Any]:
    path = _trust_meta_path(client_id, run_id)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_trust_meta(client_id: str, run_id: str, payload: dict[str, Any]) -> None:
    artifacts._write_json_atomic(_trust_meta_path(client_id, run_id), payload)


_VISIBLE_PUBLISHED_RE = re.compile(
    r"(?im)\*\*Published:\*\*\s*(\d{4}-\d{2}-\d{2})"
)
_VISIBLE_UPDATED_RE = re.compile(
    r"(?im)\*\*Last updated:\*\*\s*(\d{4}-\d{2}-\d{2})"
)


def extract_visible_trust_dates(markdown: str) -> dict[str, str]:
    """Pull Published / Last updated dates from visible bylines only — never invent."""
    text = markdown or ""
    out: dict[str, str] = {}
    m = _VISIBLE_PUBLISHED_RE.search(text)
    if m:
        out["date_published"] = m.group(1)
    m = _VISIBLE_UPDATED_RE.search(text)
    if m:
        out["date_modified"] = m.group(1)
    return out


def seed_refresh_trust_meta(client_id: str, run_id: str, article_md: str) -> dict[str, str]:
    """Pin content hash for refresh runs without inventing publish dates.

    Uses visible byline dates when present; otherwise leaves dates empty so the
    first real publish path can set them. Never stamps ``now`` as datePublished.
    """
    prev = load_trust_meta(client_id, run_id)
    if (prev.get("content_hash") or "").strip():
        return {
            "content_hash": str(prev.get("content_hash") or ""),
            "date_published": str(prev.get("date_published") or ""),
            "date_modified": str(prev.get("date_modified") or ""),
            "updated_at": str(prev.get("updated_at") or ""),
        }
    digest = content_hash(article_md)
    visible = extract_visible_trust_dates(article_md)
    published = (prev.get("date_published") or visible.get("date_published") or "").strip()
    modified = (
        prev.get("date_modified") or visible.get("date_modified") or published or ""
    ).strip()
    meta = {
        "content_hash": digest,
        "date_published": published,
        "date_modified": modified,
        "updated_at": _now_iso(),
        "seeded_from": "refresh_existing_article",
    }
    save_trust_meta(client_id, run_id, meta)
    return meta


def resolve_dates(
    client_id: str,
    run_id: str,
    article_md: str,
    *,
    now: str | None = None,
) -> dict[str, str]:
    """Return datePublished / dateModified / content_hash.

    dateModified changes only when the content hash changes.
    """
    stamp = now or _now_iso()
    digest = content_hash(article_md)
    prev = load_trust_meta(client_id, run_id)
    published = (prev.get("date_published") or "").strip() or stamp
    prev_hash = (prev.get("content_hash") or "").strip()
    if prev_hash and prev_hash == digest:
        modified = (prev.get("date_modified") or published).strip() or published
    else:
        modified = stamp if prev_hash else published
    meta = {
        "content_hash": digest,
        "date_published": published,
        "date_modified": modified,
        "updated_at": stamp,
    }
    save_trust_meta(client_id, run_id, meta)
    return meta


def strip_trust_bylines(markdown: str) -> str:
    return _BYLINE_BLOCK_RE.sub("\n", markdown or "").strip()


def build_visible_bylines(
    *,
    date_published: str,
    date_modified: str,
    author_name: str = "",
    author_credentials: str = "",
    reviewer_name: str = "",
    reviewer_credentials: str = "",
) -> str:
    lines = ["<!-- TRUST BYLINES -->", ""]
    if date_published:
        lines.append(f"**Published:** {date_published[:10]}")
    if date_modified:
        lines.append(f"**Last updated:** {date_modified[:10]}")
    if reviewer_name:
        cred = f" — {reviewer_credentials}" if reviewer_credentials else ""
        lines.append(f"**Reviewed by:** {reviewer_name}{cred}")
    if author_name:
        cred = f" — {author_credentials}" if author_credentials else ""
        lines.append(f"**Author:** {author_name}{cred}")
    lines.extend(["", "<!-- /TRUST BYLINES -->", ""])
    return "\n".join(lines)


def inject_visible_bylines(markdown: str, bylines_md: str) -> str:
    body = strip_trust_bylines(markdown or "").strip()
    if not bylines_md.strip():
        return body
    # Place after H1 when present.
    match = re.search(r"^#\s+.+$", body, flags=re.M)
    if not match:
        return f"{bylines_md.strip()}\n\n{body}".strip()
    end = match.end()
    return f"{body[:end]}\n\n{bylines_md.strip()}\n\n{body[end:].lstrip()}".strip()


def _person_node(name: str, *, credentials: str = "", bio: str = "") -> dict[str, Any] | None:
    name = (name or "").strip()
    if not name:
        return None
    node: dict[str, Any] = {"@type": "Person", "name": name}
    desc_parts = [p for p in ((credentials or "").strip(), (bio or "").strip()) if p]
    if desc_parts:
        node["description"] = " — ".join(desc_parts)
    return node


def _org_node(name: str, *, logo_url: str = "") -> dict[str, Any] | None:
    name = (name or "").strip()
    if not name:
        return None
    node: dict[str, Any] = {"@type": "Organization", "name": name}
    logo = (logo_url or "").strip()
    if logo:
        node["logo"] = {"@type": "ImageObject", "url": logo}
    return node


def build_article_jsonld(
    *,
    headline: str,
    description: str,
    date_published: str,
    date_modified: str,
    author_name: str = "",
    author_credentials: str = "",
    author_bio: str = "",
    organisation_name: str = "",
    organisation_logo_url: str = "",
    image_url: str = "",
    canonical_url: str = "",
    faq_pairs: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Build @graph JSON-LD. FAQPage only when real FAQ pairs exist."""
    graph: list[dict[str, Any]] = []
    article: dict[str, Any] = {
        "@type": "BlogPosting",
        "headline": (headline or "").strip(),
        "datePublished": (date_published or "").strip(),
        "dateModified": (date_modified or "").strip(),
    }
    if (description or "").strip():
        article["description"] = description.strip()
    if (canonical_url or "").strip():
        article["mainEntityOfPage"] = {
            "@type": "WebPage",
            "@id": canonical_url.strip(),
        }
        article["url"] = canonical_url.strip()
    if (image_url or "").strip():
        article["image"] = [image_url.strip()]

    author = _person_node(
        author_name, credentials=author_credentials, bio=author_bio
    )
    if author:
        article["author"] = author
        graph.append({**author, "@id": "#author"})
        article["author"] = {"@id": "#author"}

    org = _org_node(organisation_name, logo_url=organisation_logo_url)
    if org:
        graph.append({**org, "@id": "#publisher"})
        article["publisher"] = {"@id": "#publisher"}

    graph.insert(0, article)

    pairs = [(q.strip(), a.strip()) for q, a in (faq_pairs or []) if q.strip() and a.strip()]
    if pairs:
        graph.append(faq_schema.build_faq_page_schema(pairs))

    return {"@context": "https://schema.org", "@graph": graph}


def validate_structured_data(
    payload: Mapping[str, Any],
    *,
    visible_faq_pairs: list[tuple[str, str]] | None = None,
) -> list[str]:
    """Small structural check (no extra dependency). Returns error strings."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["payload must be an object"]
    if payload.get("@context") != "https://schema.org":
        errors.append("missing @context https://schema.org")
    graph = payload.get("@graph")
    if not isinstance(graph, list) or not graph:
        errors.append("@graph must be a non-empty list")
        return errors

    article = next(
        (
            n
            for n in graph
            if isinstance(n, dict) and n.get("@type") in ("BlogPosting", "Article")
        ),
        None,
    )
    if not article:
        errors.append("missing BlogPosting/Article node")
    else:
        for key in ("headline", "datePublished", "dateModified"):
            if not str(article.get(key) or "").strip():
                errors.append(f"article missing {key}")

    faq_node = next(
        (n for n in graph if isinstance(n, dict) and n.get("@type") == "FAQPage"),
        None,
    )
    visible = [
        (q.strip(), a.strip())
        for q, a in (visible_faq_pairs or [])
        if q.strip() and a.strip()
    ]
    if visible and not faq_node:
        errors.append("visible FAQ exists but FAQPage node missing")
    if faq_node and not visible:
        errors.append("FAQPage present but no visible FAQ pairs")
    if faq_node and visible:
        entities = faq_node.get("mainEntity") or []
        if not isinstance(entities, list) or len(entities) != len(visible):
            errors.append("FAQPage question count does not match visible FAQ")
        else:
            for idx, (q, a) in enumerate(visible):
                ent = entities[idx] if idx < len(entities) else {}
                name = str((ent or {}).get("name") or "")
                ans = str(
                    ((ent or {}).get("acceptedAnswer") or {}).get("text") or ""
                )
                if name != q:
                    errors.append(f"FAQ question {idx + 1} mismatch vs visible text")
                if ans != a:
                    errors.append(f"FAQ answer {idx + 1} mismatch vs visible text")
    return errors


def render_jsonld_script(payload: Mapping[str, Any]) -> str:
    """Serialize JSON-LD with correct escaping for embedding in HTML."""
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    # Prevent premature script termination if content contains </script>.
    raw = raw.replace("</", "<\\/")
    return f'<script type="application/ld+json">\n{raw}\n</script>'


def first_image_url(markdown: str) -> str:
    match = re.search(r"!\[[^\]]*\]\((https?://[^)\s]+)\)", markdown or "")
    return match.group(1).strip() if match else ""


def prepare_publish_payload(
    *,
    client_id: str,
    run_id: str,
    article_md: str,
    title: str,
    description: str = "",
    canonical_url: str = "",
    trust: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply trust bylines + dates + JSON-LD when enabled.

    Returns dict with keys: enabled, markdown, dates, jsonld, jsonld_script,
    cms_fields, validation_errors.
    """
    cfg = dict(trust) if isinstance(trust, dict) else resolve_trust_config(client_id)
    if not trust_enabled(cfg):
        return {
            "enabled": False,
            "markdown": article_md,
            "dates": {},
            "jsonld": None,
            "jsonld_script": "",
            "cms_fields": {},
            "validation_errors": [],
        }

    clean = strip_trust_bylines(article_md)
    dates = resolve_dates(client_id, run_id, clean)
    md = clean
    if cfg.get("inject_visible_bylines", True):
        bylines = build_visible_bylines(
            date_published=dates["date_published"],
            date_modified=dates["date_modified"],
            author_name=str(cfg.get("author_name") or ""),
            author_credentials=str(cfg.get("author_credentials") or ""),
            reviewer_name=str(cfg.get("reviewer_name") or ""),
            reviewer_credentials=str(cfg.get("reviewer_credentials") or ""),
        )
        md = inject_visible_bylines(md, bylines)

    faq_pairs = faq_schema.extract_faq_pairs(clean)
    image = first_image_url(clean)
    payload = build_article_jsonld(
        headline=title,
        description=description,
        date_published=dates["date_published"],
        date_modified=dates["date_modified"],
        author_name=str(cfg.get("author_name") or ""),
        author_credentials=str(cfg.get("author_credentials") or ""),
        author_bio=str(cfg.get("author_bio") or ""),
        organisation_name=str(cfg.get("organisation_name") or ""),
        organisation_logo_url=str(cfg.get("organisation_logo_url") or ""),
        image_url=image,
        canonical_url=canonical_url,
        faq_pairs=faq_pairs if len(faq_pairs) >= 1 else None,
    )
    errors = validate_structured_data(payload, visible_faq_pairs=faq_pairs)
    if errors:
        logger.warning("structured_data validation: %s", "; ".join(errors))

    script = render_jsonld_script(payload) if cfg.get("inject_json_ld_in_body", True) else ""

    cms_fields: dict[str, str] = {}
    author_field = str(cfg.get("field_author") or "").strip()
    if author_field and cfg.get("author_name"):
        cms_fields[author_field] = str(cfg.get("author_name")).strip()
    reviewer_field = str(cfg.get("field_reviewer") or "").strip()
    if reviewer_field and cfg.get("reviewer_name"):
        cms_fields[reviewer_field] = str(cfg.get("reviewer_name")).strip()
    org_field = str(cfg.get("field_organisation") or "").strip()
    if org_field and cfg.get("organisation_name"):
        cms_fields[org_field] = str(cfg.get("organisation_name")).strip()
    jsonld_field = str(cfg.get("field_json_ld") or "").strip()
    if jsonld_field:
        cms_fields[jsonld_field] = script or render_jsonld_script(payload)

    return {
        "enabled": True,
        "markdown": md,
        "dates": dates,
        "jsonld": payload,
        "jsonld_script": script,
        "cms_fields": cms_fields,
        "validation_errors": errors,
    }


__all__ = [
    "TRUST_META_FILENAME",
    "build_article_jsonld",
    "build_visible_bylines",
    "content_hash",
    "inject_visible_bylines",
    "load_trust_meta",
    "merge_trust_settings",
    "normalize_for_hash",
    "prepare_publish_payload",
    "public_trust_settings",
    "render_jsonld_script",
    "resolve_dates",
    "resolve_trust_config",
    "save_trust_meta",
    "strip_trust_bylines",
    "trust_enabled",
    "validate_structured_data",
]
