"""Layout / page-structure research with an SSRF-safe HTTP fetcher.

Used by refresh runs to optionally re-measure a published URL (reference only)
and to sketch heading layouts from HTML. Fetch failures are non-fatal.
"""

from __future__ import annotations

import html as html_lib
import ipaddress
import logging
import re
import socket
import ssl
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)

logger = logging.getLogger(__name__)


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Validate every redirect hop before following (blocks SSRF via open redirect)."""

    max_redirs = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        target = urljoin(req.full_url, newurl)
        ok, reason = is_safe_public_url(target)
        if not ok:
            raise URLError(f"redirect blocked: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

_HEADING_RE = re.compile(
    r"<h([1-3])\b[^>]*>(.*?)</h\1>",
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.",
        "metadata.google.internal",
        "metadata",
    }
)


@dataclass(frozen=True)
class FetchResult:
    url: str
    ok: bool
    status: int | None
    detail: str
    body: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "ok": self.ok,
            "status": self.status,
            "detail": self.detail,
            "bytes": len(self.body.encode("utf-8")) if self.body else 0,
        }


def _hostname_blocked(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return True
    if h in _BLOCKED_HOSTS or h.endswith(".localhost") or h.endswith(".local"):
        return True
    if h == "0" or h.startswith("0."):
        return True
    return False


def _ip_is_non_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (ip.version == 4 and ip in ipaddress.ip_network("169.254.0.0/16"))
        or (ip.version == 6 and ip in ipaddress.ip_network("fc00::/7"))
    )


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Return (ok, reason). Only http(s) to public DNS-resolvable hosts."""
    raw = (url or "").strip()
    if not raw:
        return False, "empty URL"
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return False, "scheme must be http or https"
    if parsed.username or parsed.password:
        return False, "credentials in URL not allowed"
    host = parsed.hostname
    if not host or _hostname_blocked(host):
        return False, "blocked host"
    # Literal IP in URL
    try:
        ip = ipaddress.ip_address(host)
        if _ip_is_non_public(ip):
            return False, "non-public IP"
        return True, "ok"
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as e:
        return False, f"DNS failed: {e}"
    if not infos:
        return False, "DNS returned no addresses"
    for info in infos:
        sockaddr = info[4]
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if _ip_is_non_public(ip):
            return False, f"resolves to non-public IP {ip}"
    return True, "ok"


def fetch_url_safe(url: str, *, timeout: float = 12.0, max_bytes: int = 1_500_000) -> FetchResult:
    """SSRF-safe GET. Validates the URL and every redirect hop; truncates body."""
    target = (url or "").strip()
    ok, reason = is_safe_public_url(target)
    if not ok:
        return FetchResult(url=target, ok=False, status=None, detail=reason)

    headers = {
        "User-Agent": "ContentFlowLayoutResearch/1.0 (+article-generation-pipeline)",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    }
    ctx = ssl.create_default_context()
    try:
        req = Request(target, headers=headers, method="GET")
        opener = build_opener(
            _SafeRedirectHandler(),
            HTTPSHandler(context=ctx),
            HTTPHandler(),
        )
        with opener.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode() or 0)
            final = resp.geturl() or target
            # Defense in depth — hops already validated; re-check final URL.
            ok_final, reason_final = is_safe_public_url(final)
            if not ok_final:
                return FetchResult(
                    url=target,
                    ok=False,
                    status=status,
                    detail=f"redirect blocked: {reason_final}",
                )
            chunks: list[bytes] = []
            total = 0
            while True:
                piece = resp.read(64_000)
                if not piece:
                    break
                total += len(piece)
                if total > max_bytes:
                    chunks.append(piece[: max(0, max_bytes - (total - len(piece)))])
                    break
                chunks.append(piece)
            body = b"".join(chunks).decode("utf-8", errors="replace")
            if 200 <= status < 400:
                return FetchResult(url=final, ok=True, status=status, detail="ok", body=body)
            return FetchResult(url=final, ok=False, status=status, detail=f"HTTP {status}", body=body)
    except HTTPError as e:
        return FetchResult(url=target, ok=False, status=int(e.code), detail=f"HTTPError {e.code}")
    except URLError as e:
        return FetchResult(url=target, ok=False, status=None, detail=f"network: {e.reason}")
    except Exception as e:  # noqa: BLE001
        return FetchResult(url=target, ok=False, status=None, detail=f"{type(e).__name__}: {e}")


def _strip_tags(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment or "")
    text = html_lib.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def extract_headings(html: str, *, limit: int = 40) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for m in _HEADING_RE.finditer(html or ""):
        level = m.group(1)
        title = _strip_tags(m.group(2))
        if not title:
            continue
        out.append({"level": f"H{level}", "text": title})
        if len(out) >= limit:
            break
    return out


def format_layout_report(
    *,
    reference_url: str = "",
    fetch: FetchResult | None = None,
    headings: list[dict[str, str]] | None = None,
    note: str = "",
) -> str:
    lines = [
        "---LAYOUT RESEARCH START---",
        "## Purpose",
        "Re-measure on-page structure for refresh benchmarking. Fetch failures are non-fatal.",
        "",
    ]
    if reference_url:
        lines.append(f"## Reference URL\n{reference_url.strip()}\n")
    if fetch is not None:
        lines.append("## Fetch status")
        lines.append(f"- ok: {fetch.ok}")
        lines.append(f"- status: {fetch.status}")
        lines.append(f"- detail: {fetch.detail}")
        if fetch.url and fetch.url != reference_url:
            lines.append(f"- final_url: {fetch.url}")
        lines.append("")
    heads = headings or []
    if heads:
        lines.append("## Heading outline (fetched page)")
        for h in heads:
            lines.append(f"- {h['level']}: {h['text']}")
        lines.append("")
    elif fetch is not None and fetch.ok:
        lines.append("## Heading outline (fetched page)\n(No H1–H3 headings extracted.)\n")
    if note:
        lines.append(f"## Notes\n{note.strip()}\n")
    lines.append("---LAYOUT RESEARCH END---")
    return "\n".join(lines).rstrip() + "\n"


def run_layout_research_for_url(url: str | None) -> str:
    """Fetch optional reference URL; always returns a markdown artifact (never raises)."""
    ref = (url or "").strip()
    if not ref:
        return format_layout_report(
            note="No reference URL provided. Continue using SERP research alone."
        )
    try:
        result = fetch_url_safe(ref)
    except Exception as e:  # noqa: BLE001 — non-fatal
        logger.exception("layout_research fetch crashed (non-fatal)")
        return format_layout_report(
            reference_url=ref,
            note=f"Fetch crashed (ignored): {type(e).__name__}: {e}",
        )
    headings = extract_headings(result.body) if result.ok and result.body else []
    note = "" if result.ok else "Fetch failed — treated as non-fatal for the refresh run."
    return format_layout_report(
        reference_url=ref,
        fetch=result,
        headings=headings,
        note=note,
    )
