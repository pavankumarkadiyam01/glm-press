"""The discovery probe - the cartographer.

For one domain it answers: how does this site actually serve data? Steps
(cheapest first, early exit):

1. Static fetch - count server-rendered items, detect framework markers,
   RSS feed, sitemap.xml.
2. WordPress REST shortcut (``/wp-json/wp/v2/posts``) - public, replayable
   outside a browser by construction (plain HTTP).
3. Hidden server-side pager - does ``?page=2`` differ from page 1?
4. Playwright capture (shared with the Tier 2 adapter): sniff XHR/fetch
   JSON while clicking pagers/tabs/scrolling, score every candidate array,
   turn the best-scoring endpoint into a request template with ``{page}``,
   and *replay it outside the browser* to confirm it works (guardrail).

Decision: api (wp / discovered) > static (+ server pager) > browser, and
the report classifies the failure taxonomy (A / B / C / OK).
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ..adapters.xhr_adapter import WP_ENDPOINT_TEMPLATE, WP_MAPPER, WP_PAGINATION
from ..browser.capture import CaptureResult, interact_and_capture
from ..context import CrawlContext
from ..extract.embedded_json import (
    find_item_arrays_with_path,
    guess_mapper,
    map_item_array,
)
from ..extract.html_parse import detect_rss, extract_release_links, framework_markers
from ..models import MapperSpec, PaginationSpec, RegistryEntry, utc_now_iso
from ..registry import Registry
from ..utils.http import HttpError

log = logging.getLogger("crawler.probe")

_YEAR_TAB_RE = re.compile(r">\s*(19|20)\d{2}\s*<")


@dataclass
class ProbeReport:
    domain: str
    company: str = ""
    probe_class: str = "TBD"  # A | B | C | OK | TBD
    mode: str = "unknown"  # api | static | browser
    endpoint: str = ""
    item_path: str = ""
    static_items: int = 0
    browser_dom_items: int = 0
    rss_url: str = ""
    sitemap: bool = False
    server_pager: bool = False
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


class DiscoveryProbe:
    def __init__(self, registry: Registry, ctx: CrawlContext, use_playwright: bool = True) -> None:
        self.registry = registry
        self.ctx = ctx
        self.use_playwright = use_playwright

    # -- entry points ------------------------------------------------------
    def probe_domain(self, entry: RegistryEntry) -> ProbeReport:
        report = ProbeReport(domain=entry.domain, company=entry.company)
        try:
            html = self.ctx.fetch_html(entry.source_url)
        except HttpError as exc:
            report.notes.append(f"source fetch failed: {exc}")
            self._finalize(entry, report)
            return report
        static_items = extract_release_links(html, entry.source_url)
        report.static_items = len(static_items)
        markers = framework_markers(html)
        report.rss_url = detect_rss(html, entry.source_url) or ""
        report.sitemap = self._sitemap_exists(entry)
        if markers:
            found = [k for k, v in markers.items() if v]
            report.notes.append("markers: " + ",".join(found))

        # 2) WordPress shortcut
        if self._try_wordpress(entry, report):
            self._finalize(entry, report)
            return report

        # 3) hidden server-side pager (?page=2)
        self._try_server_pager(entry, html, static_items, report)

        # 4) browser capture + endpoint scoring
        if self.use_playwright:
            self._browser_capture(entry, report)

        # decision
        if report.mode == "api":
            pass
        elif report.server_pager and static_items:
            report.mode = "static"
        elif static_items:
            report.mode = "static"
        else:
            report.mode = "browser"
        self._finalize(entry, report)
        return report

    def run(self, entries=None) -> list[ProbeReport]:
        entries = entries if entries is not None else self.registry.sorted_entries()
        reports = [self.probe_domain(e) for e in entries]
        self.registry.save()
        return reports

    # -- steps ------------------------------------------------------------
    def _try_wordpress(self, entry: RegistryEntry, report: ProbeReport) -> bool:
        url = f"https://{entry.domain}/wp-json/wp/v2/posts?per_page=100&page=1"
        try:
            resp = self.ctx.http.get(url)
        except HttpError:
            return False
        if resp.status_code != 200:
            return False
        try:
            doc = resp.json()
        except (ValueError, TypeError):
            return False
        if not (isinstance(doc, list) and doc):
            return False
        entry.mode = "api"
        entry.endpoint = WP_ENDPOINT_TEMPLATE.format(domain=entry.domain)
        entry.method = "GET"
        entry.item_path = "$[*]"
        entry.mapper = WP_MAPPER.model_copy(deep=True)
        entry.pagination = WP_PAGINATION.model_copy(deep=True)
        entry.notes = self._note(entry, "probe: WordPress REST confirmed")
        report.mode = "api"
        report.endpoint = entry.endpoint
        report.item_path = entry.item_path
        report.notes.append("wordpress wp-json confirmed (plain-HTTP replay)")
        return True

    def _try_server_pager(
        self, entry: RegistryEntry, html: str, static_items: list[dict], report: ProbeReport
    ) -> None:
        from ..utils.normalize import set_query_param

        try:
            page2 = self.ctx.fetch_html(set_query_param(entry.source_url, "page", 2))
        except HttpError:
            return
        if not page2 or page2 == html:
            return
        second = extract_release_links(page2, entry.source_url)
        first_urls = {i["url"] for i in static_items}
        if not second:
            return
        if not ({i["url"] for i in second} - first_urls):
            return
        report.server_pager = True
        report.notes.append("server-side pager accepts ?page=N")
        entry.static_pager = {"param": "page", "max_pages": 600}

    def _browser_capture(self, entry: RegistryEntry, report: ProbeReport) -> None:
        try:
            capture: CaptureResult = asyncio.run(interact_and_capture(entry.source_url))
        except Exception as exc:  # playwright missing / crashed
            report.notes.append(f"browser capture unavailable: {exc}")
            return
        if capture.error:
            report.notes.append(f"browser capture: {capture.error}")
        report.browser_dom_items = len(extract_release_links(capture.html, entry.source_url))
        self.ctx.xhr_endpoints = [
            {"url": h.url, "method": h.method, "post_data": h.post_data} for h in capture.xhr
        ]
        candidate = self._score_endpoints(capture, entry)
        if not candidate:
            return
        if not self._replay_ok(entry, candidate):
            report.notes.append(
                f"endpoint {candidate['endpoint']} does not replay outside browser - skipped"
            )
            return
        entry.mode = "api"
        entry.endpoint = candidate["endpoint"]
        entry.method = candidate.get("method", "GET")
        entry.body_template = candidate.get("post_data")
        entry.item_path = candidate["item_path"]
        entry.mapper = candidate["mapper"]
        entry.pagination = candidate["pagination"]
        entry.notes = self._note(
            entry, f"probe: discovered endpoint (score {candidate['score']})"
        )
        report.mode = "api"
        report.endpoint = entry.endpoint
        report.item_path = entry.item_path
        report.notes.append(
            f"discovered endpoint with pager ({candidate['pages_seen']} pages seen)"
        )

    # -- endpoint scoring ----------------------------------------------------
    def _score_endpoints(self, capture: CaptureResult, entry: RegistryEntry):
        candidates = []
        pages_seen: dict[str, set[int]] = {}
        for hit in capture.xhr:
            for path, arr in find_item_arrays_with_path(hit.doc):
                items = map_item_array(arr, entry.company, entry.domain, entry.source_url)
                if len(items) < 3:
                    continue
                template, page_param = self._template_from(hit.url)
                if page_param:
                    for key, value in parse_qsl(urlparse(hit.url).query):
                        if key == page_param and value.isdigit():
                            pages_seen.setdefault(template, set()).add(int(value))
                candidates.append(
                    {
                        "url": hit.url,
                        "method": hit.method,
                        "post_data": hit.post_data,
                        "template": template,
                        "page_param": page_param,
                        "item_path": path,
                        "arr": arr,
                        "items": items,
                    }
                )
        best = None
        best_score = -1
        for cand in candidates:
            score = len(cand["items"])
            score += 25 if len(pages_seen.get(cand["template"], ())) >= 2 else 0
            score += 5 if cand["page_param"] else 0
            if score > best_score:
                best, best_score = cand, score
        if best is None:
            return None
        pagination = PaginationSpec(
            type="page-number" if best["page_param"] else "none",
            page_param=best["page_param"] or "page",
            stop="empty-array",
            per_page=max(len(best["arr"]), 1),
            max_pages=600,
        )
        return {
            "endpoint": best["template"],
            "method": best["method"],
            "post_data": best["post_data"],
            "item_path": best["item_path"],
            "mapper": guess_mapper(best["arr"]),
            "pagination": pagination,
            "score": best_score,
            "pages_seen": len(pages_seen.get(best["template"], ())),
        }

    @staticmethod
    def _template_from(url: str) -> tuple[str, str]:
        """Turn a concrete URL into a ``{page}`` template + page param name."""
        parsed = urlparse(url)
        query = parse_qsl(parsed.query, keep_blank_values=True)
        page_param = ""
        for key, value in query:
            if value.isdigit() and 1 <= int(value) <= 999:
                page_param = key
                break
        if not page_param:
            for key, value in query:  # offset-style pagination
                if value.isdigit() and 1000 <= int(value) <= 1000000:
                    page_param = key
                    break
        if not page_param:
            return url, ""
        query = [
            (k, "{page}" if k == page_param else v) for k, v in query
        ]
        return urlunparse(parsed._replace(query=urlencode(query))), page_param

    def _replay_ok(self, entry: RegistryEntry, candidate: dict) -> bool:
        """Guardrail: confirm the request replays outside the browser."""
        url = candidate["endpoint"].replace("{page}", "1")
        try:
            resp = self.ctx.http.get(url)
        except HttpError:
            return False
        if resp.status_code != 200:
            return False
        try:
            doc = resp.json()
        except (ValueError, TypeError):
            return False
        from ..extract.jsonpath import resolve

        arr = resolve(doc, candidate["item_path"])
        if not isinstance(arr, list) or len(arr) < 3:
            return False
        first_row = arr[0] if arr and isinstance(arr[0], dict) else {}
        mapper: MapperSpec = candidate["mapper"]
        return bool(mapper.title and resolve(first_row, mapper.title))

    # -- helpers -----------------------------------------------------------
    def _sitemap_exists(self, entry: RegistryEntry) -> bool:
        for path in ("/sitemap.xml", "/sitemap_index.xml"):
            try:
                resp = self.ctx.http.get(f"https://{entry.domain}{path}")
            except HttpError:
                continue
            if resp.status_code == 200 and "<urlset" in resp.text[:2000].lower():
                return True
        return False

    @staticmethod
    def _note(entry: RegistryEntry, note: str) -> str:
        return f"{entry.notes} | {note}".strip(" |") if entry.notes else note

    def _finalize(self, entry: RegistryEntry, report: ProbeReport) -> None:
        entry.mode = report.mode
        entry.rss_url = entry.rss_url or (report.rss_url or None)
        entry.health.last_checked = utc_now_iso()
        if report.mode == "api" and not entry.endpoint:
            entry.mode = "static" if report.static_items else "browser"
            report.mode = entry.mode
        # failure-class heuristic
        if report.static_items == 0:
            report.probe_class = "A"
        elif self._year_tabs(entry):
            report.probe_class = "C"
        elif report.server_pager or any(
            "discovered endpoint" in n for n in report.notes
        ):
            report.probe_class = "B"
        else:
            report.probe_class = "OK"
        self.registry.upsert(entry)

    def _year_tabs(self, entry: RegistryEntry) -> bool:
        try:
            html = self.ctx.fetch_html(entry.source_url)
        except HttpError:
            return False
        return bool(_YEAR_TAB_RE.search(html))
