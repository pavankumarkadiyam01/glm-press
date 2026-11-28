"""API adapter - the frontliner tier.

Replays the endpoint recorded in the registry for the domain, walks its
pagination, maps fields through the registered mapper and *validates every
response* against the mapper. Undocumented APIs are not contracts: any
schema drift raises ``AdapterError``; after three consecutive failures the
registry auto-demotes the domain to static/browser mode and flags it for
re-discovery.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..extract.embedded_json import strip_html
from ..extract.jsonpath import first, resolve
from ..models import PressRelease, RegistryEntry
from ..utils.normalize import clean_text, normalize_date, normalize_url
from ..utils.http import HttpError
from .base import Adapter, AdapterError

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext

# A page is considered schema-drifted when more than this share of items
# fail the mapper (missing title).
_MAX_BAD_ITEM_SHARE = 0.1


class ApiAdapter(Adapter):
    name = "api"

    def run(self, entry: RegistryEntry, ctx: "CrawlContext") -> list[PressRelease]:
        if not entry.api_ready:
            raise AdapterError("no api endpoint registered for this domain")
        pg = entry.pagination
        items: list[PressRelease] = []
        seen_urls: set[str] = set()
        page = pg.start
        while page < pg.start + pg.max_pages:
            url = self._build_url(entry, page)
            try:
                if entry.method.upper() == "POST":
                    body = (entry.body_template or "").replace("{page}", str(page))
                    resp = ctx.http.post(url, data=body, headers=entry.headers or None)
                else:
                    resp = ctx.http.get(url, headers=entry.headers or None)
            except HttpError as exc:
                raise AdapterError(str(exc)) from exc
            if resp.status_code != 200:
                raise AdapterError(
                    f"endpoint returned HTTP {resp.status_code} (gone or blocked?)"
                )
            try:
                doc = resp.json()
            except ValueError as exc:
                raise AdapterError("response is not JSON - endpoint drifted") from exc

            arr = resolve(doc, entry.item_path)
            if not arr:
                if page == pg.start:
                    raise AdapterError(
                        f"item_path {entry.item_path} matched nothing on first page"
                    )
                break
            mapped = self._map_page(arr, entry)
            if mapped is None:
                raise AdapterError("mapper failed on >10% of items - schema drift")
            new = [m for m in mapped if not m.url or m.url not in seen_urls]
            for item in new:
                if item.url:
                    seen_urls.add(item.url)
            items.extend(new)

            if pg.type == "none":
                break
            if pg.stop == "total-pages" and pg.total_pages_path:
                total = first(doc, pg.total_pages_path)
                if total is not None and page >= int(total):
                    break
            if new and len(arr) < pg.per_page:
                break  # short page = last page
            if not new and page > pg.start:
                break  # pager started repeating itself
            page += 1

        if not items:
            raise AdapterError("api returned no items")
        return items

    # -- internals --------------------------------------------------------
    @staticmethod
    def _build_url(entry: RegistryEntry, page: int) -> str:
        from ..utils.normalize import set_query_param

        url = entry.endpoint or ""
        if "{page}" in url:
            url = url.replace("{page}", str(page))
        for key, value in entry.params_template.items():
            value = value.replace("{page}", str(page)) if isinstance(value, str) else str(value)
            url = set_query_param(url, key, value)
        return url

    def _map_page(self, arr: list, entry: RegistryEntry):
        mapper = entry.mapper
        out: list[PressRelease] = []
        bad = 0
        for d in arr:
            if not isinstance(d, dict):
                bad += 1
                continue
            title = first(d, mapper.title) if mapper.title else None
            title = clean_text(str(title)) if title else ""
            if not title:
                bad += 1
                continue
            url = first(d, mapper.url) if mapper.url else None
            url = normalize_url(str(url), entry.source_url) if url else ""
            date = first(d, mapper.date) if mapper.date else None
            body = first(d, mapper.body) if mapper.body else None
            out.append(
                PressRelease(
                    company=entry.company,
                    domain=entry.domain,
                    title=title,
                    url=url,
                    published_at=normalize_date(date) if date else None,
                    body=strip_html(str(body)) if body else None,
                    source_tier="api",
                )
            )
        limit = max(1, int(len(arr) * _MAX_BAD_ITEM_SHARE))
        if bad > limit:
            return None
        return out
