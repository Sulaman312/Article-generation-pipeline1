"""Layout / page-structure research with an SSRF-safe HTTP fetcher.

Used by article runs (competitor pages from SERP) and refresh runs (optional
reference URL). Fetch failures are non-fatal. Aggregate numbers are written to
``layout_benchmark.json`` when at least one page is measured.
"""

from __future__ import annotations

import html as html_lib
import ipaddress
import json
import logging
import math
import re
import socket
import ssl
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path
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

LAYOUT_BENCHMARK_FILENAME = "layout_benchmark.json"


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
_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|noscript|svg)\b[^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)
_WS_RE = re.compile(r"\s+")
_TABLE_RE = re.compile(r"<table\b", re.IGNORECASE)
_IMG_RE = re.compile(r"<img\b", re.IGNORECASE)
_FAQ_HEADING_RE = re.compile(
    r"(?i)\b(faq|frequently asked|questions?\s+fr[ée]quentes?|à retenir)\b"
)
_CTA_CLASS_RE = re.compile(
    r"(?i)<(?:a|button)\b[^>]*(?:class|id)=['\"][^'\"]*\b(?:cta|btn-primary|button-primary|"
    r"get-started|contact-us|book-demo)\b",
)
_CTA_TEXT_RE = re.compile(
    r"(?i)<(?:a|button)\b[^>]*>\s*(?:[^<]{0,80}?)\b("
    r"contact|demo|quote|get started|book|try|sign up|request|"
    r"demander|devis|essayer|contacter|rendez-vous"
    r")\b",
)
_URL_RE = re.compile(r"https?://[^\s\)\]\>\"']+", re.IGNORECASE)
_TRAIL_PUNCT = ".,;:!?)\"'"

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


@dataclass
class PageMetrics:
    url: str
    ok: bool
    words: int = 0
    h2_count: int = 0
    has_table: bool = False
    has_faq: bool = False
    images: int = 0
    ctas: int = 0
    headings: list[dict[str, str]] = field(default_factory=list)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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


def _fetch_timeout() -> float:
    try:
        from . import config

        return float(getattr(config, "LAYOUT_FETCH_TIMEOUT", 12.0) or 12.0)
    except Exception:
        return 12.0


def _max_pages() -> int:
    try:
        from . import config

        return int(getattr(config, "LAYOUT_RESEARCH_MAX_PAGES", 5) or 5)
    except Exception:
        return 5


def fetch_url_safe(
    url: str, *, timeout: float | None = None, max_bytes: int = 1_500_000
) -> FetchResult:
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
    to = float(timeout if timeout is not None else _fetch_timeout())
    try:
        req = Request(target, headers=headers, method="GET")
        opener = build_opener(
            _SafeRedirectHandler(),
            HTTPSHandler(context=ctx),
            HTTPHandler(),
        )
        with opener.open(req, timeout=to) as resp:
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


def analyze_html(html: str, *, url: str = "") -> PageMetrics:
    """Extract measurable layout signals from HTML (no network)."""
    raw = html or ""
    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw)
    headings = extract_headings(cleaned)
    h2_count = sum(1 for h in headings if h.get("level") == "H2")
    text = _strip_tags(cleaned)
    words = len([w for w in text.split() if w])
    has_table = bool(_TABLE_RE.search(cleaned))
    has_faq = any(_FAQ_HEADING_RE.search(h.get("text") or "") for h in headings)
    if not has_faq:
        has_faq = bool(_FAQ_HEADING_RE.search(cleaned[:50_000]))
    images = len(_IMG_RE.findall(cleaned))
    cta_hits = len(_CTA_CLASS_RE.findall(cleaned)) + len(_CTA_TEXT_RE.findall(cleaned))
    return PageMetrics(
        url=url,
        ok=True,
        words=words,
        h2_count=h2_count,
        has_table=has_table,
        has_faq=has_faq,
        images=images,
        ctas=min(cta_hits, 20),
        headings=headings,
        detail="ok",
    )


def extract_urls_from_text(text: str, *, limit: int = 40) -> list[str]:
    """Unique http(s) URLs from SERP / research text, in order of appearance.

    Skips obviously blocked hosts / non-public literal IPs without DNS (fetch
    re-validates fully). Safe to call in tests with no network.
    """
    seen: set[str] = set()
    out: list[str] = []
    for m in _URL_RE.finditer(text or ""):
        raw = m.group(0).rstrip(_TRAIL_PUNCT)
        if raw.endswith("]"):
            raw = raw[:-1]
        if not raw or raw in seen:
            continue
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        host = parsed.hostname
        if not host or _hostname_blocked(host):
            continue
        try:
            ip = ipaddress.ip_address(host)
            if _ip_is_non_public(ip):
                continue
        except ValueError:
            pass
        seen.add(raw)
        out.append(raw)
        if len(out) >= limit:
            break
    return out


def _median_int(values: list[int]) -> int | None:
    if not values:
        return None
    return int(round(statistics.median(values)))


def aggregate_benchmarks(pages: list[PageMetrics]) -> dict[str, Any]:
    """Aggregate measured pages into layout_benchmark.json fields."""
    ok_pages = [p for p in pages if p.ok]
    words = [p.words for p in ok_pages if p.words > 0]
    h2s = [p.h2_count for p in ok_pages]
    images = [p.images for p in ok_pages]
    ctas = [p.ctas for p in ok_pages]
    n = len(ok_pages)
    share_tables = (sum(1 for p in ok_pages if p.has_table) / n) if n else None
    share_faq = (sum(1 for p in ok_pages if p.has_faq) / n) if n else None

    # Common H2 order: headings that appear in ≥40% of pages, by median first-index.
    section_votes: dict[str, list[int]] = {}
    for p in ok_pages:
        seen_local: set[str] = set()
        for idx, h in enumerate(p.headings):
            if h.get("level") != "H2":
                continue
            key = _WS_RE.sub(" ", (h.get("text") or "").strip().lower())
            if not key or key in seen_local:
                continue
            seen_local.add(key)
            section_votes.setdefault(key, []).append(idx)
    common_sections: list[str] = []
    if n:
        threshold = max(1, math.ceil(0.4 * n))
        ranked = sorted(
            (
                (statistics.median(idxs), title)
                for title, idxs in section_votes.items()
                if len(idxs) >= threshold
            ),
            key=lambda t: t[0],
        )
        # Restore original casing from first page that had it.
        title_case: dict[str, str] = {}
        for p in ok_pages:
            for h in p.headings:
                if h.get("level") != "H2":
                    continue
                key = _WS_RE.sub(" ", (h.get("text") or "").strip().lower())
                title_case.setdefault(key, (h.get("text") or "").strip())
        common_sections = [title_case.get(t, t) for _, t in ranked[:12]]

    return {
        "pages_measured": n,
        "pages_attempted": len(pages),
        "median_words": _median_int(words),
        "min_words": min(words) if words else None,
        "max_words": max(words) if words else None,
        "median_h2": _median_int(h2s) if h2s else None,
        "share_tables": round(share_tables, 3) if share_tables is not None else None,
        "share_faq": round(share_faq, 3) if share_faq is not None else None,
        "median_images": _median_int(images) if images else None,
        "median_ctas": _median_int(ctas) if ctas else None,
        "common_h2_order": common_sections,
        "pages": [p.to_dict() for p in pages],
    }


def empty_benchmark(*, note: str = "") -> dict[str, Any]:
    return {
        "pages_measured": 0,
        "pages_attempted": 0,
        "median_words": None,
        "min_words": None,
        "max_words": None,
        "median_h2": None,
        "share_tables": None,
        "share_faq": None,
        "median_images": None,
        "median_ctas": None,
        "common_h2_order": [],
        "pages": [],
        "note": note,
    }


def format_layout_report(
    *,
    reference_url: str = "",
    fetch: FetchResult | None = None,
    headings: list[dict[str, str]] | None = None,
    note: str = "",
    pages: list[PageMetrics] | None = None,
    benchmark: dict[str, Any] | None = None,
) -> str:
    lines = [
        "---LAYOUT RESEARCH START---",
        "## Purpose",
        "Measure on-page structure for competitor / refresh benchmarking. "
        "Fetch failures are non-fatal.",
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
    if benchmark and (benchmark.get("pages_measured") or 0) > 0:
        lines.append("## Aggregate benchmarks")
        lines.append(f"- pages_measured: {benchmark.get('pages_measured')}")
        lines.append(f"- median_words: {benchmark.get('median_words')}")
        lines.append(
            f"- min_words / max_words: {benchmark.get('min_words')} / {benchmark.get('max_words')}"
        )
        lines.append(f"- median_h2: {benchmark.get('median_h2')}")
        lines.append(f"- share_tables: {benchmark.get('share_tables')}")
        lines.append(f"- share_faq: {benchmark.get('share_faq')}")
        lines.append(f"- median_images: {benchmark.get('median_images')}")
        lines.append(f"- median_ctas: {benchmark.get('median_ctas')}")
        order = benchmark.get("common_h2_order") or []
        if order:
            lines.append("- common_h2_order:")
            for title in order:
                lines.append(f"  - {title}")
        lines.append("")
        # Human-readable lines for visual_plan / keyword ceiling parsers.
        mi = benchmark.get("median_images")
        if mi is not None:
            lines.append(f"Images per page median: {mi}")
        mw = benchmark.get("median_words")
        if mw is not None:
            lines.append(f"Typical word-count median: {mw}")
        lines.append("")

    heads = headings or []
    if pages:
        lines.append("## Pages measured")
        for p in pages:
            status = "ok" if p.ok else f"fail ({p.detail})"
            lines.append(
                f"- {p.url}: {status}; words={p.words}; h2={p.h2_count}; "
                f"tables={p.has_table}; faq={p.has_faq}; images={p.images}; ctas={p.ctas}"
            )
        lines.append("")
        for p in pages:
            if not p.ok or not p.headings:
                continue
            lines.append(f"## Heading outline — {p.url}")
            for h in p.headings[:30]:
                lines.append(f"- {h['level']}: {h['text']}")
            lines.append("")
    elif heads:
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


def format_layout_benchmarks_doc(benchmark: dict[str, Any] | None) -> str:
    """Compact shared-doc block for brief / outline prompts."""
    data = benchmark or {}
    if not data or not data.get("pages_measured"):
        note = (data.get("note") or "").strip()
        if note:
            return (
                "=== LAYOUT BENCHMARKS ===\n"
                f"{note}\n"
                "=== END LAYOUT BENCHMARKS ===\n"
            )
        return ""
    lines = [
        "=== LAYOUT BENCHMARKS ===",
        f"pages_measured: {data.get('pages_measured')}",
        f"median_words: {data.get('median_words')}",
        f"min_words: {data.get('min_words')}",
        f"max_words: {data.get('max_words')}",
        f"median_h2: {data.get('median_h2')}",
        f"share_tables: {data.get('share_tables')}",
        f"share_faq: {data.get('share_faq')}",
        f"median_images: {data.get('median_images')}",
        f"median_ctas: {data.get('median_ctas')}",
    ]
    mi = data.get("median_images")
    if mi is not None:
        lines.append(f"Images per page median: {mi}")
    order = data.get("common_h2_order") or []
    if order:
        lines.append("common_h2_order (follow this section sequence when it fits the playbook):")
        for title in order:
            lines.append(f"- {title}")
    lines.append("=== END LAYOUT BENCHMARKS ===")
    return "\n".join(lines) + "\n"


def format_measured_competitor_layout_block(layout_md: str) -> str:
    body = (layout_md or "").strip()
    if not body:
        return ""
    return f"---MEASURED COMPETITOR LAYOUT---\n{body}\n---END MEASURED COMPETITOR LAYOUT---\n"


def write_layout_benchmark(run_dir: Path, data: dict[str, Any]) -> Path:
    path = Path(run_dir) / LAYOUT_BENCHMARK_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        from . import artifacts

        artifacts._flush_mongo_path(path)
    except Exception:
        logger.exception("flush layout_benchmark.json failed (ignored)")
    return path


def load_layout_benchmark(run_dir: Path | None = None, *, client_id: str = "", run_id: str = "") -> dict[str, Any] | None:
    path: Path | None = None
    if run_dir is not None:
        path = Path(run_dir) / LAYOUT_BENCHMARK_FILENAME
    elif client_id and run_id:
        try:
            from . import artifacts

            path = artifacts.get_run_dir(client_id, run_id) / LAYOUT_BENCHMARK_FILENAME
        except Exception:
            return None
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("layout_benchmark.json unreadable")
        return None
    return data if isinstance(data, dict) else None


def layout_benchmark_as_text(benchmark: dict[str, Any] | None) -> str:
    """Flatten JSON into text parsers (images median, keyword ceiling) understand."""
    if not benchmark:
        return ""
    return format_layout_benchmarks_doc(benchmark)


def measure_url(url: str, *, timeout: float | None = None) -> PageMetrics:
    ref = (url or "").strip()
    if not ref:
        return PageMetrics(url="", ok=False, detail="empty URL")
    try:
        result = fetch_url_safe(ref, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        logger.exception("layout measure fetch crashed (non-fatal)")
        return PageMetrics(url=ref, ok=False, detail=f"{type(e).__name__}: {e}")
    if not result.ok:
        return PageMetrics(url=ref, ok=False, detail=result.detail)
    metrics = analyze_html(result.body, url=result.url or ref)
    return metrics


def run_layout_research_for_urls(
    urls: list[str],
    *,
    timeout: float | None = None,
    max_pages: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Fetch and measure competitor URLs. Never raises; returns (markdown, benchmark)."""
    limit = max_pages if max_pages is not None else _max_pages()
    limit = max(0, int(limit))
    selected = [u.strip() for u in (urls or []) if (u or "").strip()][:limit]
    if not selected:
        bench = empty_benchmark(note="No competitor URLs available to measure.")
        report = format_layout_report(
            note="No competitor URLs extracted from SERP research. Continue without measured layout.",
            benchmark=bench,
        )
        return report, bench

    pages: list[PageMetrics] = []
    for url in selected:
        pages.append(measure_url(url, timeout=timeout))
    bench = aggregate_benchmarks(pages)
    note = ""
    if bench["pages_measured"] == 0:
        note = "All competitor fetches failed — treated as non-fatal."
    report = format_layout_report(pages=pages, benchmark=bench, note=note)
    return report, bench


def run_layout_research_from_serp(
    serp_text: str,
    *,
    timeout: float | None = None,
    max_pages: int | None = None,
) -> tuple[str, dict[str, Any]]:
    limit = max_pages if max_pages is not None else _max_pages()
    urls = extract_urls_from_text(serp_text, limit=max(limit * 3, limit))
    return run_layout_research_for_urls(urls, timeout=timeout, max_pages=limit)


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
    pages: list[PageMetrics] = []
    bench: dict[str, Any]
    if result.ok and result.body:
        metrics = analyze_html(result.body, url=result.url or ref)
        pages = [metrics]
        bench = aggregate_benchmarks(pages)
    else:
        bench = empty_benchmark(note=result.detail or "fetch failed")
    note = "" if result.ok else "Fetch failed — treated as non-fatal for the refresh run."
    return format_layout_report(
        reference_url=ref,
        fetch=result,
        headings=headings,
        pages=pages or None,
        benchmark=bench if bench.get("pages_measured") else None,
        note=note,
    )


def run_layout_research_for_url_with_benchmark(
    url: str | None,
) -> tuple[str, dict[str, Any]]:
    """Like ``run_layout_research_for_url`` but also returns aggregate JSON."""
    ref = (url or "").strip()
    if not ref:
        bench = empty_benchmark(note="No reference URL provided.")
        return (
            format_layout_report(
                note="No reference URL provided. Continue using SERP research alone.",
                benchmark=bench,
            ),
            bench,
        )
    report_md, bench = run_layout_research_for_urls([ref])
    try:
        result_note = ""
        if bench.get("pages_measured") == 0:
            result_note = "Fetch failed — treated as non-fatal for the refresh run."
        rebuilt: list[PageMetrics] = []
        for raw in bench.get("pages") or []:
            if not isinstance(raw, dict):
                continue
            rebuilt.append(
                PageMetrics(
                    url=str(raw.get("url") or ref),
                    ok=bool(raw.get("ok")),
                    words=int(raw.get("words") or 0),
                    h2_count=int(raw.get("h2_count") or 0),
                    has_table=bool(raw.get("has_table")),
                    has_faq=bool(raw.get("has_faq")),
                    images=int(raw.get("images") or 0),
                    ctas=int(raw.get("ctas") or 0),
                    headings=list(raw.get("headings") or []),
                    detail=str(raw.get("detail") or ""),
                )
            )
        md = format_layout_report(
            reference_url=ref,
            pages=rebuilt,
            benchmark=bench,
            note=result_note,
        )
        return md, bench
    except Exception:
        logger.exception("refresh layout reformat failed; using multi-page report")
        return report_md, bench
