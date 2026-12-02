"""CTA href validation, UTM tagging, and SSRF-safe reachability checks."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from . import config
from . import url_verify

logger = logging.getLogger(__name__)

_PLACEHOLDER_HREFS = frozenset(
    {
        "",
        "#",
        "/#",
        "todo",
        "tbd",
        "placeholder",
        "http://example.com",
        "https://example.com",
        "http://example.com/",
        "https://example.com/",
        "https://example.com/contact",
        "/example",
        "{{href}}",
        "{{ url }}",
    }
)


@dataclass(frozen=True)
class CtaHrefStatus:
    href: str
    ok: bool
    reason: str
    network_error: bool = False
    http_fail: bool = False


def is_placeholder_href(href: str | None) -> bool:
    raw = (href or "").strip()
    if not raw:
        return True
    low = raw.lower().rstrip("/")
    if low in _PLACEHOLDER_HREFS or low.rstrip("/") in {
        h.rstrip("/") for h in _PLACEHOLDER_HREFS
    }:
        return True
    if "{{" in raw or "}}" in raw:
        return True
    if re.search(r"(?i)\b(todo|tbd|placeholder|your[-_]?url|changeme)\b", raw):
        return True
    return False


def validate_cta_href(href: str | None) -> tuple[bool, str]:
    """Require a non-empty absolute http(s) or workspace-relative path."""
    raw = (href or "").strip()
    if is_placeholder_href(raw):
        return False, "CTA href is empty or a placeholder"
    if raw.startswith("/"):
        if len(raw) < 2:
            return False, "CTA href path is empty"
        return True, "ok"
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return True, "ok"
    return False, "CTA href must be an absolute http(s) URL or a root-relative path"


def article_slug_from_markdown(article: str, fallback: str = "article") -> str:
    for line in (article or "").splitlines():
        if line.startswith("# "):
            title = line[2:].strip().lower()
            slug = re.sub(r"[^a-z0-9]+", "-", title).strip("-")
            if slug:
                return slug[:80]
            break
    fb = re.sub(r"[^a-z0-9]+", "-", (fallback or "article").lower()).strip("-")
    return (fb or "article")[:80]


def with_utm_params(
    href: str,
    *,
    campaign: str,
    enabled: bool | None = None,
) -> str:
    """Append standard blog CTA UTM params unless disabled or already present."""
    if enabled is None:
        enabled = bool(getattr(config, "CTA_UTM_ENABLED", True))
    raw = (href or "").strip()
    if not enabled or not raw or is_placeholder_href(raw):
        return raw
    # Relative paths: append query string directly.
    if raw.startswith("/"):
        path, _, query = raw.partition("?")
        params = dict(parse_qsl(query, keep_blank_values=True))
        params.setdefault("utm_source", "blog")
        params.setdefault("utm_medium", "cta")
        params.setdefault("utm_campaign", (campaign or "article")[:80])
        return f"{path}?{urlencode(params)}"
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return raw
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.setdefault("utm_source", "blog")
    params.setdefault("utm_medium", "cta")
    params.setdefault("utm_campaign", (campaign or "article")[:80])
    return urlunparse(parsed._replace(query=urlencode(params)))


def absolute_cta_url(href: str, *, site_base: str = "") -> str:
    """Turn a root-relative path into an absolute URL when a site base is known."""
    raw = (href or "").strip()
    if not raw:
        return ""
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    base = (site_base or "").rstrip("/")
    if raw.startswith("/") and base:
        return f"{base}{raw}"
    return raw


def check_cta_href_reachable(
    href: str,
    *,
    site_base: str = "",
    timeout: float | None = None,
) -> CtaHrefStatus:
    """SSRF-safe reachability. Network failures are flagged separately from HTTP fails."""
    ok, reason = validate_cta_href(href)
    if not ok:
        return CtaHrefStatus(href=href or "", ok=False, reason=reason)

    target = absolute_cta_url(href, site_base=site_base)
    if target.startswith("/"):
        # Relative-only workspaces: cannot HTTP-check without a public base.
        return CtaHrefStatus(
            href=href,
            ok=True,
            reason="relative href (skipped live check; path looks valid)",
        )

    try:
        from .layout_research import is_safe_public_url

        safe, safe_reason = is_safe_public_url(target)
        if not safe:
            return CtaHrefStatus(
                href=href, ok=False, reason=f"unsafe URL: {safe_reason}", http_fail=True
            )
    except Exception:
        logger.exception("CTA SSRF precheck failed")

    to = (
        float(timeout)
        if timeout is not None
        else float(getattr(config, "CTA_LINK_CHECK_TIMEOUT", 6) or 6)
    )
    result = url_verify.check_url(target, timeout=to)
    if result.ok:
        return CtaHrefStatus(href=href, ok=True, reason=result.detail)
    network = result.status is None and "network" in (result.detail or "").lower()
    return CtaHrefStatus(
        href=href,
        ok=False,
        reason=result.detail,
        network_error=network,
        http_fail=not network,
    )


class BrokenCtaHrefError(RuntimeError):
    """Raised at CMS push when the CTA landing URL is unreachable."""

    def __init__(self, status: CtaHrefStatus):
        self.status = status
        super().__init__(
            "Publication blocked: CTA landing URL is unreachable.\n"
            f"- href: {status.href}\n"
            f"- detail: {status.reason}\n"
            "Fix the workspace CTA URL, or set CMS_ALLOW_BROKEN_CTA_HREF=1 to override."
        )


__all__ = [
    "BrokenCtaHrefError",
    "CtaHrefStatus",
    "absolute_cta_url",
    "article_slug_from_markdown",
    "check_cta_href_reachable",
    "is_placeholder_href",
    "validate_cta_href",
    "with_utm_params",
]
