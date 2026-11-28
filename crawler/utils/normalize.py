"""Normalization helpers: text, URLs, dates, content hashes, dedupe."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from dateutil import parser as dateparser

if TYPE_CHECKING:  # pragma: no cover - type hints only, avoids a cycle
    from ..models import PressRelease


def clean_text(value: Optional[str]) -> str:
    """Collapse all whitespace runs to single spaces and strip."""
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def normalize_url(url: Optional[str], base: str = "") -> str:
    """Absolutize (against ``base`` when relative) and sanity-check a URL."""
    if not url:
        return ""
    url = str(url).strip()
    if base:
        url = urljoin(base, url)
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return url


def normalize_date(value) -> Optional[str]:
    """Best-effort date normalization to ISO ``YYYY-MM-DD``.

    Accepts ISO strings, ``<time datetime=...>`` values, epoch seconds,
    "29 April 2025", "Apr 29, 2025", "29/04/2025" (day-first) and friends.
    Returns ``None`` when nothing parseable is found - never raises.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
        except ValueError:
            return None
    try:
        dt = dateparser.parse(text, dayfirst=True)
        if dt is not None:
            return dt.date().isoformat()
    except (ValueError, OverflowError, TypeError):
        return None
    return None


def content_hash(title: str, published_at: Optional[str] = None) -> str:
    """Stable identity for a release: normalized title + date."""
    key = f"{clean_text(title).lower()}|{published_at or ''}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _richness(item: PressRelease) -> tuple:
    return (
        1 if item.body else 0,
        1 if item.published_at else 0,
        1 if item.url else 0,
        item.collected_at or "",
    )


def dedupe(items: Iterable[PressRelease]) -> list[PressRelease]:
    """Dedupe by URL (fallback: content hash), keeping the richest copy.

    Result is sorted newest-first by published_at (undated rows last).
    """
    by_url: dict[str, PressRelease] = {}
    by_hash: dict[str, PressRelease] = {}
    for item in items:
        if item.url:
            prev = by_url.get(item.url)
            if prev is None or _richness(item) > _richness(prev):
                by_url[item.url] = item
        else:
            prev = by_hash.get(item.content_hash or "")
            if prev is None or _richness(item) > _richness(prev):
                by_hash[item.content_hash or ""] = item
    merged = list(by_url.values()) + list(by_hash.values())
    merged.sort(key=lambda i: (i.published_at or ""), reverse=True)
    return merged


def set_query_param(url: str, key: str, value) -> str:
    """Return ``url`` with query parameter ``key`` set to ``value``."""
    parsed = urlparse(url)
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != key]
    query.append((key, str(value)))
    return urlunparse(parsed._replace(query=urlencode(query)))
