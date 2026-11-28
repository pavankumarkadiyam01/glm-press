"""Tier 3 adapter - wire services, RSS/Atom and sitemap.xml detail URLs.

Consumes the domain's advertised RSS feed (``<link rel=alternate>``) or a
feed registered in the registry, else falls back to walking sitemap.xml
(sitemap index included) for press-release-looking URLs. Wire services
(Cision / GlobeNewswire / MFN) are consumed through their RSS feeds.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..extract.feeds import (
    humanize_slug,
    parse_rss,
    parse_sitemap,
    parse_sitemap_index,
)
from ..extract.html_parse import detect_rss
from ..models import PressRelease, RegistryEntry
from ..utils.normalize import normalize_date
from ..utils.http import HttpError
from .base import Adapter, AdapterError

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext

_SITEMAP_PATHS = ("/sitemap.xml", "/sitemap_index.xml", "/news-sitemap.xml")
_PRESS_PATH_RE = re.compile(
    r"/(press|news|nyhet|pressmeddelande|press-release|pressreleases)", re.I
)


class WireAdapter(Adapter):
    name = "wire"

    def run(self, entry: RegistryEntry, ctx: "CrawlContext") -> list[PressRelease]:
        # -- RSS / Atom (incl. wire-service feeds) ---------------------------
        feed_urls: list[str] = []
        if entry.rss_url:
            feed_urls.append(entry.rss_url)
        try:
            html = ctx.fetch_html(entry.source_url)
            advertised = detect_rss(html, entry.source_url)
            if advertised and advertised not in feed_urls:
                feed_urls.append(advertised)
        except HttpError:
            pass
        for feed_url in feed_urls:
            try:
                resp = ctx.http.get(feed_url)
            except HttpError:
                continue
            if resp.status_code != 200:
                continue
            head = resp.text[:1000].lstrip().lower()
            if not head.startswith("<?xml"):
                continue
            items = parse_rss(resp.text, entry.company, entry.domain)
            if items:
                return items
        # -- sitemap.xml --------------------------------------------------
        sitemap_items = self._sitemap_items(entry, ctx)
        if sitemap_items:
            return sitemap_items
        raise AdapterError("no rss/sitemap results")

    def _sitemap_items(
        self, entry: RegistryEntry, ctx: "CrawlContext"
    ) -> list[PressRelease]:
        for path in _SITEMAP_PATHS:
            url = f"https://{entry.domain}{path}"
            try:
                resp = ctx.http.get(url)
            except HttpError:
                continue
            if resp.status_code != 200:
                continue
            locs = parse_sitemap(resp.text)
            if not locs:
                for child in parse_sitemap_index(resp.text)[:4]:
                    try:
                        child_resp = ctx.http.get(child)
                    except HttpError:
                        continue
                    if child_resp.status_code == 200:
                        locs.extend(parse_sitemap(child_resp.text))
            items: list[PressRelease] = []
            for loc, lastmod in locs:
                if not _PRESS_PATH_RE.search(loc):
                    continue
                items.append(
                    PressRelease(
                        company=entry.company,
                        domain=entry.domain,
                        title=humanize_slug(loc) or loc,
                        url=loc,
                        published_at=normalize_date(lastmod),
                        source_tier="sitemap",
                    )
                )
                if len(items) >= 1000:
                    break
            if items:
                return items
        return []
