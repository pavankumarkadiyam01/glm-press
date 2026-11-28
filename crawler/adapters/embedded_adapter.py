"""Tier 0 adapter - harvest embedded JSON (``__NEXT_DATA__``,
``window.__*``, ``<script type="application/json">``, JSON-LD) from the page
the pipeline already fetched. No extra requests."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..extract.embedded_json import harvest_items
from ..models import RegistryEntry
from .base import Adapter

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext


class EmbeddedAdapter(Adapter):
    name = "embedded"

    def run(self, entry: RegistryEntry, ctx: "CrawlContext"):
        html = ctx.fetch_html(entry.source_url)
        return harvest_items(html, entry.company, entry.domain, entry.source_url)
