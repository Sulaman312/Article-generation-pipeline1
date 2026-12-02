"""Per-section visual planning (tables / diagrams / screenshots) for outlines.

Editors replace ``![alt](IMAGE: slug)`` placeholders — this module never fetches
or generates copyrighted images.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from . import image_alt

VALID_VISUAL_TYPES = frozenset(
    {"table", "diagram", "screenshot", "chart", "none"}
)
IMAGE_TYPES = frozenset({"diagram", "screenshot", "chart"})

# Outline line examples:
#   VISUAL: type=diagram; brief=Flow of three onboarding steps; alt=Flowchart of three onboarding steps for new users; slug=onboarding-flow
#   VISUAL: type=table; brief=Feature comparison across three plans; alt=none
#   VISUAL: type=none
_VISUAL_LINE_RE = re.compile(
    r"(?im)^\s*VISUAL\s*:\s*(.+?)\s*$"
)
_H2_LINE_RE = re.compile(r"(?im)^\s*H2\s*:\s*(.+?)\s*$")
_IMAGE_MD_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<src>[^)\n]*)\)")
_IMAGES_MEDIAN_RE = re.compile(
    r"(?i)(?:images?\s+per\s+page|in[- ]text\s+images?|visuals?)\s*"
    r"(?:median|average|avg|typically|usually|about|around|~)?\s*[:=]?\s*"
    r"(\d+)\s*(?:[-–—to]+|\s+to\s+)\s*(\d+)"
)
_IMAGES_SINGLE_RE = re.compile(
    r"(?i)(?:images?\s+per\s+page|in[- ]text\s+images?|visuals?)\s*"
    r"(?:median|average|avg|typically|usually|about|around|~)?\s*[:=]?\s*"
    r"(\d+)"
)
_IMAGE_COUNT_BULLET_RE = re.compile(
    r"(?i)(?:^|\n)\s*[-*+]\s*.*?(?:image|visual|screenshot|diagram).{0,40}?"
    r"(\d+)\s*(?:[-–—to]+|\s+to\s+)\s*(\d+)"
)


@dataclass(frozen=True)
class VisualSpec:
    section: str
    type: str
    brief: str = ""
    alt: str = ""
    slug: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def needs_image_placeholder(self) -> bool:
        return self.type in IMAGE_TYPES

    def placeholder_markdown(self) -> str:
        """Editor-replaceable placeholder using the pipeline IMAGE: convention."""
        if not self.needs_image_placeholder:
            return ""
        alt = (self.alt or "").strip() or "Descriptive scene for this section visual"
        # image_alt forbids hyphens in alt; keep spaces only.
        alt = image_alt.strip_hyphens(alt)
        slug = (self.slug or "").strip()
        if not slug:
            slug = re.sub(r"[^a-z0-9]+", "-", (self.section or "section").lower()).strip("-")
            slug = slug or "section-visual"
        return f"![{alt}](IMAGE: {slug})"


def _parse_visual_fields(raw: str) -> dict[str, str]:
    text = (raw or "").strip()
    out: dict[str, str] = {}
    if not text:
        return out
    # Bare type token: "none" / "table"
    if re.fullmatch(r"(?i)table|diagram|screenshot|chart|none", text):
        out["type"] = text.lower()
        return out
    # key=value; key=value
    if "=" in text:
        for part in re.split(r"[;|]", text):
            part = part.strip()
            if not part:
                continue
            if "=" in part:
                key, val = part.split("=", 1)
                out[key.strip().lower()] = val.strip().strip("\"'")
            elif "type" not in out and part.lower() in VALID_VISUAL_TYPES:
                out["type"] = part.lower()
        return out
    # "diagram — brief — alt: …"
    m = re.match(
        r"(?i)^(table|diagram|screenshot|chart|none)\s*[—\-–:]\s*(.+)$",
        text,
    )
    if m:
        out["type"] = m.group(1).lower()
        rest = m.group(2).strip()
        alt_m = re.search(r"(?i)\balt\s*:\s*(.+)$", rest)
        if alt_m:
            out["alt"] = alt_m.group(1).strip()
            rest = rest[: alt_m.start()].rstrip(" —–-;")
        out["brief"] = rest.strip()
        return out
    out["brief"] = text
    return out


def parse_outline_visuals(outline: str) -> list[VisualSpec]:
    """Parse VISUAL lines paired with the nearest preceding H2."""
    section = ""
    specs: list[VisualSpec] = []
    for line in (outline or "").splitlines():
        hm = _H2_LINE_RE.match(line)
        if hm:
            section = hm.group(1).strip()
            continue
        vm = _VISUAL_LINE_RE.match(line)
        if not vm:
            continue
        fields = _parse_visual_fields(vm.group(1))
        vtype = (fields.get("type") or "none").strip().lower()
        if vtype not in VALID_VISUAL_TYPES:
            vtype = "none"
        alt = fields.get("alt") or ""
        if alt.lower() in {"none", "n/a", "na", "-"}:
            alt = ""
        specs.append(
            VisualSpec(
                section=section or "(unscoped)",
                type=vtype,
                brief=(fields.get("brief") or "").strip(),
                alt=alt.strip(),
                slug=(fields.get("slug") or "").strip(),
            )
        )
    return specs


def target_image_count(
    layout_benchmark: str | None = None,
    *,
    default_min: int = 2,
    default_max: int = 3,
    layout_benchmark_json: dict | None = None,
) -> tuple[int, int]:
    """Return (min, max) in-text image target from layout/SERP benchmark text or JSON."""
    if isinstance(layout_benchmark_json, dict):
        mi = layout_benchmark_json.get("median_images")
        if isinstance(mi, (int, float)) and mi >= 1:
            n = max(1, int(round(mi)))
            return n, n
    text = layout_benchmark or ""
    for pattern in (_IMAGES_MEDIAN_RE, _IMAGE_COUNT_BULLET_RE):
        m = pattern.search(text)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            lo, hi = (a, b) if a <= b else (b, a)
            return max(1, lo), max(lo, hi)
    m = _IMAGES_SINGLE_RE.search(text)
    if m:
        n = max(1, int(m.group(1)))
        return n, n
    return default_min, default_max


def count_image_placeholders(article: str) -> int:
    n = 0
    for m in _IMAGE_MD_RE.finditer(article or ""):
        src = (m.group("src") or "").strip()
        if src.upper().startswith("IMAGE:") or src.startswith("http"):
            n += 1
    return n


def format_visual_budget_note(
    layout_benchmark: str | None = None,
    *,
    layout_benchmark_json: dict | None = None,
) -> str:
    lo, hi = target_image_count(
        layout_benchmark, layout_benchmark_json=layout_benchmark_json
    )
    return (
        f"VISUAL BUDGET (from layout/SERP benchmarks when available): plan about "
        f"{lo}–{hi} in-text image placeholders (`![alt](IMAGE: slug)`) plus markdown "
        f"tables where VISUAL type=table. Never fetch or invent copyrighted images — "
        f"placeholders and briefs only."
    )


@dataclass(frozen=True)
class VisualFinding:
    rule: str
    severity: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_visuals(
    article: str,
    *,
    layout_benchmark: str | None = None,
    outline_text: str | None = None,
    layout_benchmark_json: dict | None = None,
) -> list[VisualFinding]:
    """Advisory checks: missing/poor alt, image count far below benchmark."""
    findings: list[VisualFinding] = []
    body = article or ""

    # Missing / poor alt (reuse image_alt rules).
    for problem in image_alt.find_alt_problems(body):
        findings.append(
            VisualFinding(
                rule="image_alt_poor",
                severity="advisory",
                message=f'Image alt problem ({problem.reason}): "{problem.alt}"',
            )
        )

    # Empty alt specifically
    for m in _IMAGE_MD_RE.finditer(body):
        if not (m.group("alt") or "").strip():
            findings.append(
                VisualFinding(
                    rule="image_alt_missing",
                    severity="warn",
                    message="Image placeholder has empty alt text — editors need a descriptive alt.",
                )
            )

    lo, hi = target_image_count(
        layout_benchmark, layout_benchmark_json=layout_benchmark_json
    )
    # Prefer outline VISUAL image specs when present.
    if outline_text:
        planned = [
            v for v in parse_outline_visuals(outline_text) if v.needs_image_placeholder
        ]
        if planned:
            lo = max(1, min(lo, len(planned)))
            hi = max(hi, len(planned))

    found = count_image_placeholders(body)
    # "Far below" = less than half the minimum benchmark (at least 1 short).
    threshold = max(1, lo // 2) if lo > 1 else 1
    if found < threshold:
        findings.append(
            VisualFinding(
                rule="images_below_benchmark",
                severity="warn",
                message=(
                    f"Article has {found} image placeholder(s); layout/SERP benchmark "
                    f"suggests about {lo}–{hi}. Add `![descriptive alt](IMAGE: slug)` "
                    "placeholders (do not fetch copyrighted images)."
                ),
            )
        )
    elif found < lo:
        findings.append(
            VisualFinding(
                rule="images_below_benchmark",
                severity="advisory",
                message=(
                    f"Article has {found} image placeholder(s); benchmark target is "
                    f"about {lo}–{hi}."
                ),
            )
        )
    return findings


__all__ = [
    "IMAGE_TYPES",
    "VALID_VISUAL_TYPES",
    "VisualFinding",
    "VisualSpec",
    "check_visuals",
    "count_image_placeholders",
    "format_visual_budget_note",
    "parse_outline_visuals",
    "target_image_count",
]
