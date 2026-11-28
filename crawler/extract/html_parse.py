"""Generic static HTML parsing: press-release link extraction, framework
markers, RSS auto-detection.

The heuristic scores every anchor (path hints, headline-ness, nearby date)
and keeps links scoring >= ``min_score``. It is intentionally conservative -
this is the *safety-net* tier; JS-heavy sites are handled by the embedded /
API / browser tiers.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from ..utils.normalize import clean_text, normalize_date, normalize_url

# Navigation labels that must never be treated as releases.
NAV_LABELS = {
    "read more", "next", "previous", "older", "older posts", "newer",
    "next page", "previous page", "load more", "show more", "read the article",
    "contact", "contact us", "home", "about", "about us", "careers",
    "investors", "investor relations", "privacy policy", "cookie policy",
    "search", "menu", "subscribe", "subscribe to rss", "rss", "login",
    "visa fler", "visa alla", "läs mer", "nästa", "föregående", "äldre",
    "tillbaka",
}

_EXCLUDE_PATH = (
    "/privacy", "/cookie", "/terms", "/contact", "/careers", "/subscribe",
    "/login", "/search", "mailto:",
)

_MONTHS = (
    "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
    "|januari|februari|mars|april|maj|juni|juli|augusti|september|oktober|"
    "november|december"
)
DATE_PATTERNS = [
    re.compile(r"\b(19|20)\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b"),
    re.compile(r"\b(0?[1-9]|[12]\d|3[01])/(0?[1-9]|1[0-2])/(19|20)\d{2}\b"),
    re.compile(
        rf"\b(0?[1-9]|[12]\d|3[01])\s+({_MONTHS})[a-z]*\.?\s*,?\s*(19|20)\d{{2}}\b",
        re.I,
    ),
    re.compile(
        rf"\b({_MONTHS})[a-z]*\.?\s+(0?[1-9]|[12]\d|3[01]),?\s+(19|20)\d{{2}}\b",
        re.I,
    ),
]


def _soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def _same_site(host: str, base_host: str) -> bool:
    if not base_host:
        return True
    host = host.removeprefix("www.")
    base_host = base_host.removeprefix("www.")
    return host == base_host or host.endswith("." + base_host) or base_host.endswith("." + host)


def find_date_text(node, climb: int = 3) -> Optional[str]:
    """Find a date string near an anchor: prefer ``<time datetime>``, then
    search the anchor itself and up to ``climb`` ancestors (each ancestor is
    only trusted if it is small - large containers would bleed dates from
    neighbouring items)."""
    chain = [node] + list(node.parents)[:climb]
    for el in chain:
        if getattr(el, "name", None) == "time" and el.get("datetime"):
            return el["datetime"]
    for el in chain:
        text = el.get_text(" ", strip=True)
        if not text or len(text) > 2000:
            continue
        for rx in DATE_PATTERNS:
            m = rx.search(text)
            if m:
                return m.group(0)
    return None


def _score_link(path: str, text: str, has_date: bool) -> int:
    p = path.lower()
    s = 0
    if any(
        h in p
        for h in ("/press", "press-release", "pressrelease", "/news", "/nyhet",
                  "pressmeddelande", "ir-news", "ir-media", "financial-news")
    ):
        s += 2
    if re.search(r"/(19|20)\d{2}\b", p) or re.search(r"(19|20)\d{2}-\d{2}-\d{2}", p):
        s += 1
    if len(text.split()) >= 4 and text[0].isupper():
        s += 1
    if has_date:
        s += 1
    if text.lower() in NAV_LABELS:
        return -1
    return s


def extract_release_links(html: str, base_url: str, min_score: int = 3) -> list[dict]:
    """Extract candidate press-release items ``{title, url, published_at}``."""
    soup = _soup(html)
    base_host = urlparse(base_url).netloc.lower()
    items: list[dict] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        text = clean_text(a.get_text(" ", strip=True))
        if not (8 <= len(text) <= 300):
            continue
        url = normalize_url(a["href"], base_url)
        if not url:
            continue
        host = urlparse(url).netloc.lower()
        if not _same_site(host, base_host):
            continue
        path = urlparse(url).path or ""
        if any(x in path.lower() for x in _EXCLUDE_PATH):
            continue
        if any(x in url.lower() for x in ("/privacy", "/cookie")):
            continue
        date_raw = find_date_text(a)
        score = _score_link(path, text, bool(date_raw))
        if score < min_score:
            continue
        if url in seen:
            continue
        seen.add(url)
        items.append(
            {
                "title": text,
                "url": url,
                "published_at": normalize_date(date_raw) if date_raw else None,
            }
        )
    return items


def framework_markers(html: str) -> dict[str, bool]:
    """Cheap clues about how the page builds its list."""
    h = html[:300000]
    return {
        "next_data": '__NEXT_DATA__' in h,
        "nuxt": "__NUXT__" in h,
        "initial_state": re.search(r"window\.__[A-Z_]*STATE__?\s*=", h) is not None,
        "wordpress": "wp-content" in h or "wp-json" in h,
        "episerver_optimizely": "/siteassets/" in h or "/util/find" in h.lower(),
        "sitevision": "sitevision" in h.lower(),
        "angular": "ng-state" in h or "ng-app" in h,
    }


def detect_rss(html: str, base_url: str) -> Optional[str]:
    """Find the page's advertised RSS/Atom feed (``<link rel=alternate>``)."""
    soup = _soup(html)
    for link in soup.find_all("link", rel=True):
        rels = [r.lower() for r in link.get("rel")]
        if "alternate" not in rels:
            continue
        ctype = (link.get("type") or "").lower()
        if "rss" in ctype or "atom" in ctype:
            found = normalize_url(link.get("href", ""), base_url)
            if found:
                return found
    return None
