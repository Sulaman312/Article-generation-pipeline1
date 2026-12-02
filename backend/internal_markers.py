"""Resolve and clean ``INTERNAL:`` markdown markers before publish.

Supporting-post placeholders look like
``[anchor](INTERNAL: Supporting: Chatbot Regression Testing and Audit Evidence)``.
When a registry / form / supporting-map entry has a real URL or path, replace the
marker with that href. Unresolved markers are reported and (by default) reduced
to plain anchor text so the article never carries marker syntax into the CMS.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from . import artifacts
from . import config
from . import editorial_input

logger = logging.getLogger(__name__)

_MD_INTERNAL_LINK = re.compile(
    r"\[([^\]]+)\]\((INTERNAL:\s*[^)]+)\)",
    re.IGNORECASE,
)

_SUPPORTING_PREFIX = re.compile(
    r"^INTERNAL:\s*Supporting:\s*(.+)$",
    re.IGNORECASE,
)
_MAIN_PREFIX = re.compile(
    r"^INTERNAL:\s*Main:\s*(.+)$",
    re.IGNORECASE,
)
_PATH_PREFIX = re.compile(
    r"^INTERNAL:\s*(/[\w\-./%]+)/?\s*$",
    re.IGNORECASE,
)
_GENERIC_PREFIX = re.compile(
    r"^INTERNAL:\s*(.+)$",
    re.IGNORECASE,
)


@dataclass
class InternalMarkerReport:
    resolved: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    missing_brief_links: list[str] = field(default_factory=list)
    remaining: list[str] = field(default_factory=list)

    def notes(self) -> list[str]:
        lines: list[str] = []
        for title in self.unresolved:
            lines.append(f"planned, not linked: {title}")
        for item in self.missing_brief_links:
            lines.append(f"missing brief/form internal link: {item}")
        for item in self.resolved:
            lines.append(f"resolved INTERNAL marker → {item}")
        for item in self.remaining:
            lines.append(f"remaining INTERNAL marker: {item}")
        return lines

    def as_markdown_section(self) -> str:
        notes = self.notes()
        if not notes:
            return ""
        body = "\n".join(f"- {n}" for n in notes)
        return f"\n\n## Internal links report\n{body}\n"


def _norm_key(text: str) -> str:
    raw = (text or "").lower().strip()
    raw = re.sub(r"[^a-z0-9àâäéèêëïîôùûüçœæ\s\-]+", " ", raw, flags=re.I)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw


def _slug_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _norm_key(text)).strip("-")


def parse_internal_target(href: str) -> dict[str, str]:
    """Classify an ``INTERNAL:…`` target."""
    raw = (href or "").strip()
    m = _SUPPORTING_PREFIX.match(raw)
    if m:
        return {"kind": "supporting", "title": m.group(1).strip(), "raw": raw}
    m = _MAIN_PREFIX.match(raw)
    if m:
        return {"kind": "main", "title": m.group(1).strip(), "raw": raw}
    m = _PATH_PREFIX.match(raw)
    if m:
        path = m.group(1).rstrip("/") or m.group(1)
        return {"kind": "path", "title": path, "href": path, "raw": raw}
    m = _GENERIC_PREFIX.match(raw)
    if m:
        title = m.group(1).strip()
        if title.startswith("/"):
            return {"kind": "path", "title": title, "href": title, "raw": raw}
        return {"kind": "cluster", "title": title, "raw": raw}
    return {"kind": "unknown", "title": raw, "raw": raw}


def list_internal_markers(markdown: str) -> list[tuple[str, str]]:
    """Return ``(anchor, href)`` pairs for every ``](INTERNAL:…)`` link."""
    return [(m.group(1), m.group(2).strip()) for m in _MD_INTERNAL_LINK.finditer(markdown or "")]


def remaining_internal_markers(markdown: str) -> list[str]:
    """Human-readable leftovers for publish gates."""
    out: list[str] = []
    for anchor, href in list_internal_markers(markdown):
        out.append(f"[{anchor}]({href})")
    return out


def _href_from_registry_row(row: dict[str, Any]) -> str:
    url = (row.get("url") or "").strip()
    if url:
        return url
    slug = (row.get("slug") or "").strip().lstrip("/")
    if slug:
        return f"/{slug}"
    return ""


def build_title_url_map(
    client_id: str,
    run_id: str = "",
    *,
    form_links: list[dict[str, str]] | None = None,
) -> dict[str, str]:
    """Map normalized titles / keywords / slugs → real URL or path."""
    mapping: dict[str, str] = {}

    def _put(label: str, href: str) -> None:
        href = (href or "").strip()
        label = (label or "").strip()
        if not href or not label:
            return
        if href.lower().startswith("internal:"):
            return
        mapping[_norm_key(label)] = href
        slug = _slug_key(label)
        if slug:
            mapping[slug] = href

    for item in form_links or []:
        _put(item.get("title") or "", item.get("href") or "")

    try:
        from . import keyword_registry

        if keyword_registry.registry_enabled():
            for row in keyword_registry.load_registry(client_id).get("articles") or []:
                if not isinstance(row, dict):
                    continue
                if run_id and row.get("run_id") == run_id:
                    continue
                href = _href_from_registry_row(row)
                if not href:
                    continue
                _put(row.get("title") or "", href)
                _put(row.get("primary_keyword") or "", href)
                if row.get("slug"):
                    mapping[_norm_key(row["slug"])] = href
                    mapping[_slug_key(row["slug"])] = href
    except Exception:
        logger.exception("internal_markers: registry lookup failed for %s", client_id)

    # Supporting-posts artifact titles: only useful when registry already has URLs;
    # still index H1s so fuzzy title matching can hit registry rows above.
    try:
        posts = artifacts.load_artifact(client_id, run_id, "supporting_posts")
    except Exception:
        posts = ""
    if posts:
        for m in re.finditer(r"^#\s+(.+)$", posts, re.M):
            title = m.group(1).strip()
            key = _norm_key(title)
            if key and key not in mapping:
                # No URL yet — leave unmapped (will report planned, not linked).
                pass

    return mapping


def resolve_href_for_target(
    target: dict[str, str],
    title_map: dict[str, str],
) -> str | None:
    kind = target.get("kind") or ""
    if kind == "path":
        href = (target.get("href") or target.get("title") or "").strip()
        return href or None
    title = (target.get("title") or "").strip()
    if not title:
        return None
    for key in (_norm_key(title), _slug_key(title)):
        if key and key in title_map:
            return title_map[key]
    # Soft contain match on longer titles
    needle = _norm_key(title)
    if len(needle) >= 12:
        for key, href in title_map.items():
            if needle in key or key in needle:
                return href
    return None


def resolve_internal_markers(
    markdown: str,
    *,
    client_id: str = "",
    run_id: str = "",
    form_links: list[dict[str, str]] | None = None,
    strip_unresolved: bool | None = None,
    title_map: dict[str, str] | None = None,
) -> tuple[str, InternalMarkerReport]:
    """Replace resolvable ``INTERNAL:`` links; optionally strip the rest to anchors."""
    if strip_unresolved is None:
        strip_unresolved = bool(
            getattr(config, "INTERNAL_MARKER_STRIP_UNRESOLVED", True)
        )
    report = InternalMarkerReport()
    text = markdown or ""
    links = form_links
    if links is None and client_id and run_id:
        manifest = artifacts.read_run_manifest(client_id, run_id) or {}
        manual = manifest.get("manual_inputs")
        links = editorial_input.parse_form_internal_links(
            manual if isinstance(manual, dict) else None
        )
    mapping = title_map if title_map is not None else build_title_url_map(
        client_id, run_id, form_links=links or []
    )

    def _replace(match: re.Match[str]) -> str:
        anchor = match.group(1)
        href = match.group(2).strip()
        target = parse_internal_target(href)
        resolved = resolve_href_for_target(target, mapping)
        title = (target.get("title") or href).strip()
        if resolved:
            report.resolved.append(f"{title} → {resolved}")
            return f"[{anchor}]({resolved})"
        # Unresolved supporting / main / cluster markers
        if target.get("kind") in {"supporting", "main", "cluster", "unknown"}:
            report.unresolved.append(title)
            if strip_unresolved:
                return anchor
            return match.group(0)
        if strip_unresolved:
            report.unresolved.append(title)
            return anchor
        return match.group(0)

    text = _MD_INTERNAL_LINK.sub(_replace, text)
    report.remaining = remaining_internal_markers(text)

    if links:
        missing = editorial_input.missing_form_internal_links(text, links)
        for item in missing:
            title = (item.get("title") or "page").strip()
            href = (item.get("href") or "").strip()
            report.missing_brief_links.append(
                f"{title} → {href}" if href else title
            )
    return text, report


def ensure_no_internal_markers(
    markdown: str,
    *,
    allow: bool = False,
) -> list[str]:
    """Return remaining markers (empty when publish may proceed).

    When ``allow`` is True, always return ``[]`` so callers skip the block.
    """
    if allow:
        return []
    return remaining_internal_markers(markdown)


class InternalMarkerPublishError(RuntimeError):
    """Raised when Content to CMS still sees ``INTERNAL:`` markers."""

    def __init__(self, markers: list[str]):
        self.markers = list(markers)
        lines = [
            "Publication blocked: unresolved INTERNAL: markers remain in the article.",
            "Resolve them to real URLs/paths, re-run Final Output, or override with "
            "CMS_ALLOW_INTERNAL_MARKERS=1.",
            "Remaining markers:",
        ]
        for m in self.markers:
            lines.append(f"- {m}")
        super().__init__("\n".join(lines))


__all__ = [
    "InternalMarkerPublishError",
    "InternalMarkerReport",
    "build_title_url_map",
    "ensure_no_internal_markers",
    "list_internal_markers",
    "parse_internal_target",
    "remaining_internal_markers",
    "resolve_href_for_target",
    "resolve_internal_markers",
]
