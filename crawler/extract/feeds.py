"""RSS / Atom and sitemap.xml parsing (Tier 3 - wire services, feeds,
sitemap detail URLs). Stdlib ``xml.etree`` only."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Optional

from ..models import PressRelease
from ..utils.normalize import clean_text, normalize_date

ATOM_NS = "{http://www.w3.org/2005/Atom}"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _fromstring(text: str) -> Optional[ET.Element]:
    try:
        return ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError:
        return None


def parse_rss(text: str, company: str, domain: str) -> list[PressRelease]:
    """Parse RSS 2.0 or Atom into PressRelease items (tier ``rss``)."""
    root = _fromstring(text)
    if root is None:
        return []
    items: list[PressRelease] = []
    for it in root.iter("item"):  # RSS 2.0
        title = clean_text(it.findtext("title") or "")
        link = clean_text(it.findtext("link") or "")
        if not title or not link:
            continue
        items.append(
            PressRelease(
                company=company,
                domain=domain,
                title=title,
                url=link,
                published_at=normalize_date(it.findtext("pubDate")),
                body=clean_text(it.findtext("description") or "") or None,
                source_tier="rss",
            )
        )
    if items:
        return items
    for it in root.iter(f"{ATOM_NS}entry"):  # Atom
        title = clean_text(it.findtext(f"{ATOM_NS}title") or "")
        link = ""
        for l in it.findall(f"{ATOM_NS}link"):
            if l.get("href"):
                link = l.get("href") or ""
                break
        if not title or not link:
            continue
        date = it.findtext(f"{ATOM_NS}published") or it.findtext(f"{ATOM_NS}updated")
        items.append(
            PressRelease(
                company=company,
                domain=domain,
                title=title,
                url=link,
                published_at=normalize_date(date),
                body=clean_text(it.findtext(f"{ATOM_NS}summary") or "") or None,
                source_tier="rss",
            )
        )
    return items


def parse_sitemap(text: str) -> list[tuple[str, Optional[str]]]:
    """Parse a sitemap into ``(loc, lastmod)`` pairs."""
    root = _fromstring(text)
    if root is None:
        return []
    out: list[tuple[str, Optional[str]]] = []
    for url in list(root.iter(f"{SITEMAP_NS}url")) + list(root.iter("url")):
        loc = (url.findtext(f"{SITEMAP_NS}loc") or url.findtext("loc") or "").strip()
        lastmod = url.findtext(f"{SITEMAP_NS}lastmod") or url.findtext("lastmod")
        if loc:
            out.append((loc, lastmod.strip() if lastmod else None))
    return out


def parse_sitemap_index(text: str) -> list[str]:
    """Parse a sitemap index into child sitemap URLs."""
    root = _fromstring(text)
    if root is None:
        return []
    out: list[str] = []
    for sm in list(root.iter(f"{SITEMAP_NS}sitemap")) + list(root.iter("sitemap")):
        loc = (sm.findtext(f"{SITEMAP_NS}loc") or sm.findtext("loc") or "").strip()
        if loc:
            out.append(loc)
    return out


def humanize_slug(loc: str) -> str:
    """Turn a URL slug into a readable placeholder title (sitemap tier only)."""
    slug = loc.rstrip("/").rsplit("/", 1)[-1]
    slug = re.sub(r"\.(html?|php|aspx?)$", "", slug)
    words = slug.replace("-", " ").replace("_", " ").replace("%20", " ").strip()
    return words[:120]
