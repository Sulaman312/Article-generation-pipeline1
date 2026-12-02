"""Cross-run SERP / layout research cache keyed by (keyword, country, language).

TTL: ``REUSE_RESEARCH_DAYS`` (default 7). Invalidate from the UI or
``invalidate_research_cache``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from . import config

logger = logging.getLogger(__name__)

CACHE_ROOT_NAME = "_research_cache"
META_NAME = "meta.json"


def _cache_root() -> Path:
    return Path(config.CLIENTS_DIR) / CACHE_ROOT_NAME


def cache_key(keyword: str, *, country: str = "", language: str = "en") -> str:
    raw = "|".join(
        [
            re.sub(r"\s+", " ", (keyword or "").strip().lower()),
            (country or "").strip().lower(),
            (language or "en").strip().lower()[:8],
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _entry_dir(key: str) -> Path:
    return _cache_root() / key


def _ttl_seconds() -> float:
    days = float(getattr(config, "REUSE_RESEARCH_DAYS", 7) or 0)
    if days <= 0:
        return 0.0
    return days * 86400.0


def _read_meta(path: Path) -> dict[str, Any] | None:
    meta_path = path / META_NAME
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def get_cached(
    keyword: str,
    *,
    country: str = "",
    language: str = "en",
    kinds: tuple[str, ...] = ("serp_research", "layout_research", "layout_benchmark"),
) -> dict[str, str] | None:
    """Return cached artifact texts when fresh; else None."""
    if float(getattr(config, "REUSE_RESEARCH_DAYS", 7) or 0) <= 0:
        return None
    key = cache_key(keyword, country=country, language=language)
    folder = _entry_dir(key)
    meta = _read_meta(folder)
    if not meta:
        return None
    created = float(meta.get("created_at") or 0)
    ttl = _ttl_seconds()
    if ttl > 0 and created and (time.time() - created) > ttl:
        return None
    out: dict[str, str] = {}
    for kind in kinds:
        path = folder / f"{kind}.md"
        if kind == "layout_benchmark":
            path = folder / "layout_benchmark.json"
        if not path.is_file():
            continue
        try:
            out[kind] = path.read_text(encoding="utf-8")
        except OSError:
            continue
    return out or None


def store_cached(
    keyword: str,
    *,
    country: str = "",
    language: str = "en",
    artifacts_map: dict[str, str],
) -> str:
    """Persist research artifacts; returns cache key."""
    key = cache_key(keyword, country=country, language=language)
    folder = _entry_dir(key)
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in (artifacts_map or {}).items():
        if not body:
            continue
        if name == "layout_benchmark":
            path = folder / "layout_benchmark.json"
        else:
            path = folder / f"{name}.md"
        try:
            path.write_text(body, encoding="utf-8")
        except OSError:
            logger.exception("research cache write failed for %s", name)
    meta = {
        "key": key,
        "keyword": keyword,
        "country": country,
        "language": language,
        "created_at": time.time(),
        "files": sorted(artifacts_map.keys()),
    }
    try:
        (folder / META_NAME).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        logger.exception("research cache meta write failed")
    return key


def list_cache_entries() -> list[dict[str, Any]]:
    root = _cache_root()
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    ttl = _ttl_seconds()
    now = time.time()
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        meta = _read_meta(child) or {"key": child.name}
        created = float(meta.get("created_at") or 0)
        age_days = round((now - created) / 86400.0, 2) if created else None
        expired = bool(ttl and created and (now - created) > ttl)
        out.append({**meta, "age_days": age_days, "expired": expired})
    return out


def invalidate_research_cache(*, key: str | None = None, all_entries: bool = False) -> int:
    """Delete one entry or the whole cache. Returns number of directories removed."""
    root = _cache_root()
    if not root.is_dir():
        return 0
    removed = 0
    if all_entries:
        for child in list(root.iterdir()):
            if child.is_dir():
                _rm_tree(child)
                removed += 1
        return removed
    if not key:
        return 0
    folder = _entry_dir(key)
    if folder.is_dir():
        _rm_tree(folder)
        return 1
    return 0


def _rm_tree(path: Path) -> None:
    import shutil

    try:
        shutil.rmtree(path)
    except OSError:
        logger.exception("failed to remove research cache %s", path)


def extract_cache_seed_from_topic(topic_card: str, manual: dict | None = None) -> dict[str, str]:
    """Best-effort keyword / country / language for the cache key."""
    manual = manual if isinstance(manual, dict) else {}
    keyword = (
        (manual.get("Primary Keyword") or manual.get("primary_keyword") or "")
        or (manual.get("Topic") or manual.get("topic") or "")
    ).strip()
    if not keyword:
        m = re.search(
            r"(?im)^(?:primary\s+keyword|seed\s+keyword|topic)\s*[:\-]\s*(.+)$",
            topic_card or "",
        )
        if m:
            keyword = m.group(1).strip()
    if not keyword:
        for line in (topic_card or "").splitlines():
            if line.startswith("# "):
                keyword = line[2:].strip()
                break
    country = (
        manual.get("Country")
        or manual.get("country")
        or manual.get("Market")
        or ""
    ).strip()
    language = (
        manual.get("Language") or manual.get("language") or "en"
    ).strip().lower() or "en"
    return {"keyword": keyword or "unknown", "country": country, "language": language}


__all__ = [
    "cache_key",
    "extract_cache_seed_from_topic",
    "get_cached",
    "invalidate_research_cache",
    "list_cache_entries",
    "store_cached",
]
