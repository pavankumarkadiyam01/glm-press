"""Tier 1 adapter - reversed / hidden endpoints, no browser needed.

Two cheap probes, in order (per the design's guardrail "test hidden query
params first"):

1. WordPress REST shortcut: ``/wp-json/wp/v2/posts?per_page=100&page=N``
   - public, zero discovery needed (Qiiwi / Hybricon / VNV class of sites).
2. Hidden server-side pager: does ``?page=2`` on the source URL return a
   *different* page even though the UI paginates via JS? If yes, walk it.

If neither hits, the tier raises ``AdapterError`` and the pipeline
escalates to the browser tier.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..extract.embedded_json import map_item_array
from ..extract.html_parse import extract_release_links
from ..models import MapperSpec, PaginationSpec, RegistryEntry
from ..utils.normalize import set_query_param
from ..utils.http import HttpError
from .base import Adapter, AdapterError
from .static_adapter import walk_server_pager

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext

# Shared so the discovery probe can write identical entries into the registry.
WP_ENDPOINT_TEMPLATE = "https://{domain}/wp-json/wp/v2/posts?per_page=100&page={{page}}"
WP_MAPPER = MapperSpec(
    title="$.title.rendered",
    url="$.link",
    date="$.date_gmt",
    body="$.content.rendered",
)
WP_PAGINATION = PaginationSpec(type="page-number", stop="empty-array", per_page=100, max_pages=60)


def _wp_url(domain: str, page: int, per_page: int = 100) -> str:
    return f"https://{domain}/wp-json/wp/v2/posts?per_page={per_page}&page={page}"


class XhrAdapter(Adapter):
    name = "xhr"

    def run(self, entry: RegistryEntry, ctx: "CrawlContext"):
        # -- 1) WordPress REST shortcut ------------------------------------
        if self._looks_wordpress(entry, ctx):
            wp_items = self._collect_wp(entry, ctx)
            if wp_items:
                return wp_items
        # -- 2) hidden server-side pager ------------------------------------
        html = ctx.fetch_html(entry.source_url)
        first = extract_release_links(html, entry.source_url)
        try:
            page2_html = ctx.fetch_html(set_query_param(entry.source_url, "page", 2))
        except HttpError:
            page2_html = ""
        if page2_html and page2_html != html:
            second = extract_release_links(page2_html, entry.source_url)
            first_urls = {i["url"] for i in first}
            if second and {i["url"] for i in second} - first_urls:
                return walk_server_pager(
                    entry, ctx, first, param="page", max_pages=200, tier="xhr"
                )
        raise AdapterError("no reversed endpoint found (wp-json and ?page=2 both miss)")

    # -- internals --------------------------------------------------------
    def _looks_wordpress(self, entry: RegistryEntry, ctx: "CrawlContext") -> bool:
        try:
            resp = ctx.http.get(_wp_url(entry.domain, 1))
        except HttpError:
            return False
        if resp.status_code != 200:
            return False
        try:
            doc = resp.json()
        except (ValueError, TypeError):
            return False
        return isinstance(doc, list) and bool(doc)

    def _collect_wp(self, entry: RegistryEntry, ctx: "CrawlContext") -> list:
        items: list = []
        seen: set[str] = set()
        for page in range(1, 61):
            try:
                resp = ctx.http.get(_wp_url(entry.domain, page))
            except HttpError:
                break
            if resp.status_code != 200:
                break
            try:
                doc = resp.json()
            except (ValueError, TypeError):
                break
            if not isinstance(doc, list) or not doc:
                break
            mapped = map_item_array(
                doc, entry.company, entry.domain, base_url=entry.source_url, tier="xhr"
            )
            new = [m for m in mapped if not m.url or m.url not in seen]
            for item in new:
                if item.url:
                    seen.add(item.url)
            items.extend(new)
            if not new or len(doc) < 100:
                break
        return items
