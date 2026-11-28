"""The runtime pipeline: cheapest tier first, escalate on misses.

Order (per the design doc, adapted at runtime):

    api      - registered endpoint, validated, healthy      (frontliner)
    static   - server-rendered list page (+ server-side pager)
    embedded - Tier 0: harvest embedded JSON from fetched HTML
    xhr      - Tier 1: reversed endpoints (wp-json, ?page=2)
    browser  - Tier 2: Playwright scroll/click/tab capture
    wire     - Tier 3: RSS/sitemap/wire-service feeds

Escalation rule (the audit's "Missed" column as an automatic QA assertion):

- If ``expected_total`` is known, the first tier reaching it wins; tiers
  before it that fail or underdeliver are skipped over.
- The winning tier is recorded per domain, so the next run jumps straight
  to it (``health.last_tier`` first in the plan).
- If nothing reaches the expectation, the best (max items) result is kept,
  ``expected_total`` is ratcheted UP to whatever a run has found at most,
  and the run is reported as undercounting.
"""
from __future__ import annotations

import logging
from typing import Optional

from .adapters.api_adapter import ApiAdapter
from .adapters.base import Adapter, AdapterError
from .adapters.browser_adapter import BrowserAdapter
from .adapters.embedded_adapter import EmbeddedAdapter
from .adapters.static_adapter import StaticAdapter
from .adapters.wire_adapter import WireAdapter
from .adapters.xhr_adapter import XhrAdapter
from .context import CrawlContext
from .models import CrawlResult, PressRelease, RegistryEntry
from .output.csv_writer import write_combined_csv, write_domain_csv, write_run_summary
from .registry import Registry
from .utils.http import HttpError
from .utils.normalize import dedupe

log = logging.getLogger("crawler.pipeline")

DEFAULT_TIER_ORDER = ["api", "static", "embedded", "xhr", "browser", "wire"]


class Pipeline:
    def __init__(
        self,
        registry: Registry,
        ctx: CrawlContext,
        data_dir=None,
        no_browser: bool = False,
        tier_limit: Optional[int] = None,
        merge_csv: bool = True,
    ) -> None:
        self.registry = registry
        self.ctx = ctx
        self.data_dir = data_dir if data_dir is not None else ctx.data_dir
        self.tier_limit = tier_limit
        self.merge_csv = merge_csv
        self.no_browser = no_browser
        self._adapters: dict[str, Adapter] = {
            "api": ApiAdapter(),
            "static": StaticAdapter(),
            "embedded": EmbeddedAdapter(),
            "xhr": XhrAdapter(),
            "browser": BrowserAdapter(),
            "wire": WireAdapter(),
        }

    # -- planning -----------------------------------------------------------
    def plan(self, entry: RegistryEntry) -> list[Adapter]:
        names = [n for n in DEFAULT_TIER_ORDER if not (self.no_browser and n == "browser")]
        if not entry.api_ready or entry.health.demoted:
            names = [n for n in names if n != "api"]
        last = entry.health.last_tier
        if last in names:
            names = [last] + [n for n in names if n != last]
        if self.tier_limit:
            names = names[: self.tier_limit]
        return [self._adapters[n] for n in names]

    # -- execution ------------------------------------------------------------
    def run_domain(self, entry: RegistryEntry) -> CrawlResult:
        result = CrawlResult(domain=entry.domain, company=entry.company, expected=entry.expected_total)
        best_items: list[PressRelease] = []
        best_tier: Optional[str] = None
        for adapter in self.plan(entry):
            try:
                items = adapter.run(entry, self.ctx)
            except (AdapterError, HttpError) as exc:
                result.tiers[adapter.name] = 0
                log.warning("[%s] tier %-8s failed: %s", entry.domain, adapter.name, exc)
                if adapter.name == "api":
                    self.registry.record_api_failure(entry.domain, str(exc))
                continue
            items = dedupe(items)
            result.tiers[adapter.name] = len(items)
            log.info("[%s] tier %-8s -> %d items", entry.domain, adapter.name, len(items))
            if adapter.name == "api" and items:
                self.registry.record_api_success(entry.domain)
            if len(items) > len(best_items):
                best_items, best_tier = items, adapter.name
            if entry.expected_total is not None and len(items) >= entry.expected_total:
                break  # QA assertion satisfied - stop escalating
        result.found = len(best_items)
        result.tier = best_tier
        # ratchet the expectation upward (companies keep publishing)
        if result.found > 0 and (entry.expected_total is None or result.found > entry.expected_total):
            entry.expected_total = result.found
        result.expected = entry.expected_total
        if result.found == 0:
            result.error = "all tiers returned no items - run the discovery probe"
            log.error("[%s] %s", entry.domain, result.error)
        else:
            if result.expected is not None and result.found < result.expected:
                result.missed = result.expected - result.found
                log.warning(
                    "[%s] undercount: found %d of expected %d",
                    entry.domain, result.found, result.expected,
                )
            self.registry.record_success(entry.domain, result.tier or "", result.found)
            try:
                write_domain_csv(best_items, self.data_dir, entry.domain, merge=self.merge_csv)
            except OSError as exc:  # disk/permission problems should not kill the run
                log.error("[%s] csv write failed: %s", entry.domain, exc)
                result.error = f"csv write failed: {exc}"
        return result

    def run_all(self, entries=None) -> list[CrawlResult]:
        entries = entries if entries is not None else self.registry.sorted_entries()
        results = [self.run_domain(e) for e in entries]
        try:
            write_combined_csv(self.data_dir)
            write_run_summary(results, self.data_dir)
        except OSError as exc:
            log.error("combined/summary csv write failed: %s", exc)
        self.registry.save()
        return results
