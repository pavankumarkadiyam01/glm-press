"""Tier 2 adapter - Playwright dynamic fallback.

Same capture logic as the discovery probe (``crawler/browser/capture.py``),
but the output is items, JSON-first: if any captured XHR response contains a
press-release array, we map that (cheaper and more stable than DOM parsing);
otherwise we parse the final DOM.
"""
from __future__ import annotations

import asyncio
import importlib.util
from typing import TYPE_CHECKING

from ..browser.capture import interact_and_capture
from ..extract.embedded_json import find_item_arrays, map_item_array
from ..extract.html_parse import extract_release_links
from ..models import PressRelease, RegistryEntry
from .base import Adapter, AdapterError

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext

PLAYWRIGHT_INSTALLED = importlib.util.find_spec("playwright") is not None


class BrowserAdapter(Adapter):
    name = "browser"

    def run(self, entry: RegistryEntry, ctx: "CrawlContext") -> list[PressRelease]:
        if not PLAYWRIGHT_INSTALLED:
            raise AdapterError(
                "playwright not installed (pip install playwright && playwright install chromium)"
            )
        capture = asyncio.run(interact_and_capture(entry.source_url))
        if capture.error and not capture.html and not capture.xhr:
            raise AdapterError(capture.error)
        # record captured endpoints for the probe / debugging
        ctx.xhr_endpoints = [
            {"url": hit.url, "method": hit.method, "post_data": hit.post_data}
            for hit in capture.xhr
        ]
        # JSON-first: captured API arrays beat DOM parsing
        best: list[PressRelease] = []
        for hit in capture.xhr:
            for arr in find_item_arrays(hit.doc):
                items = map_item_array(
                    arr, entry.company, entry.domain, entry.source_url, tier="browser"
                )
                if len(items) > len(best):
                    best = items
        if best:
            return best
        # DOM fallback on the fully-interacted page
        dom_items = extract_release_links(capture.html, entry.source_url)
        if not dom_items:
            raise AdapterError("browser tier found no items")
        return [
            PressRelease(
                company=entry.company,
                domain=entry.domain,
                title=item["title"],
                url=item.get("url", ""),
                published_at=item.get("published_at"),
                source_tier="browser-dom",
            )
            for item in dom_items
        ]
