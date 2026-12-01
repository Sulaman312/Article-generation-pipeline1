"""Lenient parser for Search Console query exports pasted by the user.

No Google API — CSV/TSV/free-text only. Bad rows are skipped; empty input is fine.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class QueryRow:
    query: str
    clicks: float | None = None
    impressions: float | None = None
    position: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_HEADER_ALIASES: dict[str, str] = {
    "query": "query",
    "queries": "query",
    "top queries": "query",
    "search query": "query",
    "keyword": "query",
    "keywords": "query",
    "clicks": "clicks",
    "click": "clicks",
    "impressions": "impressions",
    "impression": "impressions",
    "impr": "impressions",
    "impr.": "impressions",
    "position": "position",
    "avg. position": "position",
    "average position": "position",
    "avg position": "position",
    "pos": "position",
}


def _norm_header(cell: str) -> str:
    return re.sub(r"\s+", " ", (cell or "").strip().lower())


def _parse_number(raw: str) -> float | None:
    text = (raw or "").strip()
    if not text or text in {".", "-", "—", "n/a", "na", "null"}:
        return None
    text = text.replace(",", "").replace("%", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _detect_delimiter(sample: str) -> str:
    if "\t" in sample and sample.count("\t") >= sample.count(","):
        return "\t"
    return ","


def _map_headers(headers: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, raw in enumerate(headers):
        key = _HEADER_ALIASES.get(_norm_header(raw))
        if key and key not in mapping:
            mapping[key] = idx
    return mapping


def _row_from_cells(cells: list[str], mapping: dict[str, int] | None) -> QueryRow | None:
    if mapping:
        if "query" not in mapping:
            return None
        q_idx = mapping["query"]
        if q_idx >= len(cells):
            return None
        query = (cells[q_idx] or "").strip()
        if not query:
            return None
        clicks = (
            _parse_number(cells[mapping["clicks"]]) if "clicks" in mapping and mapping["clicks"] < len(cells) else None
        )
        impressions = (
            _parse_number(cells[mapping["impressions"]])
            if "impressions" in mapping and mapping["impressions"] < len(cells)
            else None
        )
        position = (
            _parse_number(cells[mapping["position"]])
            if "position" in mapping and mapping["position"] < len(cells)
            else None
        )
        return QueryRow(query=query, clicks=clicks, impressions=impressions, position=position)

    # Headerless: treat first non-empty cell as query; optional trailing numbers.
    nonempty = [c.strip() for c in cells if (c or "").strip()]
    if not nonempty:
        return None
    query = nonempty[0]
    nums = [_parse_number(c) for c in nonempty[1:]]
    nums = [n for n in nums if n is not None]
    clicks = nums[0] if len(nums) > 0 else None
    impressions = nums[1] if len(nums) > 1 else None
    position = nums[2] if len(nums) > 2 else None
    return QueryRow(query=query, clicks=clicks, impressions=impressions, position=position)


def parse_top_queries(raw: str | None) -> list[QueryRow]:
    """Parse pasted Search Console export. Never raises; returns [] when nothing usable."""
    text = (raw or "").strip()
    if not text:
        return []

    # Normalize newlines; drop BOM.
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    first_line = text.split("\n", 1)[0]
    delim = _detect_delimiter(first_line)

    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = list(reader)
    except csv.Error:
        rows = [ln.split("\t" if delim == "\t" else ",") for ln in text.split("\n") if ln.strip()]

    if not rows:
        return []

    mapping: dict[str, int] | None = None
    start = 0
    header_map = _map_headers(rows[0])
    if "query" in header_map:
        mapping = header_map
        start = 1

    out: list[QueryRow] = []
    seen: set[str] = set()
    for cells in rows[start:]:
        if not cells or all(not (c or "").strip() for c in cells):
            continue
        try:
            item = _row_from_cells(cells, mapping)
        except Exception:
            continue
        if item is None:
            continue
        key = item.query.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def format_top_queries_block(rows: list[QueryRow], *, limit: int = 50) -> str:
    if not rows:
        return ""
    lines = [
        "=== TOP QUERIES (user-pasted Search Console export — signals only) ===",
        "| Query | Clicks | Impressions | Position |",
        "| --- | --- | --- | --- |",
    ]
    for row in rows[:limit]:
        clicks = "" if row.clicks is None else str(row.clicks)
        impressions = "" if row.impressions is None else str(row.impressions)
        position = "" if row.position is None else str(row.position)
        q = row.query.replace("|", "/")
        lines.append(f"| {q} | {clicks} | {impressions} | {position} |")
    if len(rows) > limit:
        lines.append(f"| … | ({len(rows) - limit} more omitted) |  |  |")
    lines.append("=== END TOP QUERIES ===")
    return "\n".join(lines) + "\n"


def parse_and_format(raw: str | None, *, limit: int = 50) -> tuple[list[QueryRow], str]:
    rows = parse_top_queries(raw)
    return rows, format_top_queries_block(rows, limit=limit)
