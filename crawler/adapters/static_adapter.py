"""Static adapter - server-rendered list pages (the old baseline, now the
safety net). Also handles server-side pagers discovered by the probe
(``?page=N`` accepted even though the UI never shows it)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..extract.html_parse import extract_release_links
from ..models import PressRelease, RegistryEntry
from ..utils.http import HttpError
from ..utils.normalize import set_query_param
from .base import Adapter, AdapterError

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext


def walk_server_pager(
    entry: RegistryEntry,
    ctx: "CrawlContext",
    first_items: list[dict],
    param: str,
    max_pages: int,
    tier: str,
) -> list[PressRelease]:
    """Walk ``source_url?<param>=N`` for N = 2.. while new items keep
    appearing. Page 1 items are passed in (already fetched)."""
    all_items: list[PressRelease] = [
        _to_release(i, entry, tier) for i in first_items
    ]
    seen = {i.url for i in all_items if i.url}
    for page in range(2, max_pages + 1):
        url = set_query_param(entry.source_url, param, page)
        try:
            html = ctx.fetch_html(url)
        except HttpError:
            break
        if not html:
            break
        page_items = extract_release_links(html, url)
        new = [i for i in page_items if i["url"] not in seen]
        if not new:
            break
        for item in new:
            seen.add(item["url"])
            all_items.append(_to_release(item, entry, tier))
    return all_items


def _to_release(item: dict[str, Any], entry: RegistryEntry, tier: str) -> PressRelease:
    return PressRelease(
        company=entry.company,
        domain=entry.domain,
        title=item["title"],
        url=item.get("url", ""),
        published_at=item.get("published_at"),
        source_tier=tier,
    )


class StaticAdapter(Adapter):
    name = "static"

    def run(self, entry: RegistryEntry, ctx: "CrawlContext") -> list[PressRelease]:
        html = ctx.fetch_html(entry.source_url)
        if not html:
            raise AdapterError("empty HTML from source URL")
        items = extract_release_links(html, entry.source_url)
        pager = entry.static_pager or {}
        if pager.get("param"):
            return walk_server_pager(
                entry,
                ctx,
                items,
                param=str(pager["param"]),
                max_pages=int(pager.get("max_pages", 600)),
                tier="static",
            )
        return [_to_release(i, entry, "static") for i in items]
