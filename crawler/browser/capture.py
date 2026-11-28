"""Shared Playwright capture logic (design: "the probe is ~90% shared code
with the Playwright fallback module").

``interact_and_capture`` loads a page, then loops: scroll, click pager
buttons/links (including script pagers whose ``<li>`` items have no href),
click year tabs (Safello-style class C), and record every XHR/fetch JSON
response. Images/fonts/media are blocked for speed.

Consumers:
- the Tier 2 browser adapter (output: items - JSON-first, then DOM parse)
- the discovery probe (output: the winning endpoint + request template)
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Optional

PAGER_BUTTON_LABELS = (
    "next", "load more", "show more", "visa fler", "visa alla",
    "nästa", "äldre", "older posts", "fler nyheter", "more news",
)
PAGER_SELECTORS = (
    "a[rel='next']", "a.next", "li.next a", "a[title='Next']",
    "a[aria-label*='ext']", "a[class*='next']",
)
PAGINATION_LIST_SELECTOR = (
    "ul[class*='pagination'] li, ul[class*='pager'] li, "
    "nav[aria-label*='pagination'] li"
)
YEAR_TAB_RE = re.compile(r"^\s*(19|20)\d{2}\s*$")


@dataclass
class XhrHit:
    url: str
    method: str
    post_data: Optional[str]
    doc: Any


@dataclass
class CaptureResult:
    xhr: list[XhrHit] = field(default_factory=list)
    html: str = ""
    final_url: str = ""
    url_changed: bool = False
    initial_anchor_count: int = -1
    error: Optional[str] = None


async def _capture_response(xhr: list[XhrHit], response) -> None:
    try:
        request = response.request
        if request.resource_type not in ("xhr", "fetch"):
            return
        ctype = (response.headers or {}).get("content-type", "")
        if "json" not in ctype:
            return
        doc = await response.json()
        xhr.append(
            XhrHit(url=response.url, method=request.method,
                   post_data=request.post_data, doc=doc)
        )
    except Exception:
        pass


async def _route_filter(route) -> None:
    try:
        if route.request.resource_type in ("image", "font", "media"):
            await route.abort()
        else:
            await route.continue_()
    except Exception:
        pass


async def _click_pagers(page) -> None:
    for label in PAGER_BUTTON_LABELS:
        try:
            loc = page.get_by_role("button", name=label)
            if await loc.count():
                await loc.first.click(timeout=1200)
        except Exception:
            pass
    for selector in PAGER_SELECTORS:
        try:
            loc = page.locator(selector)
            if await loc.count():
                await loc.first.click(timeout=1200)
        except Exception:
            pass
    # Script pagers: <li> items with no href (Balco style) - the last <li>
    # in a pagination-looking list is usually "next".
    try:
        pag = page.locator(PAGINATION_LIST_SELECTOR)
        count = await pag.count()
        if count:
            await pag.nth(count - 1).click(timeout=800)
    except Exception:
        pass


async def _click_year_tabs(page) -> None:
    """Safello-style class C year tabs."""
    try:
        tabs = page.locator("a", has_text=YEAR_TAB_RE)
        count = min(await tabs.count(), 10)
        for i in range(count):
            try:
                await tabs.nth(i).click(timeout=800)
                await page.wait_for_timeout(400)
            except Exception:
                pass
    except Exception:
        pass


async def interact_and_capture(
    url: str,
    rounds: int = 30,
    stagnant_limit: int = 3,
    item_sel: str = "a[href]",
    locale: str = "sv-SE",
) -> CaptureResult:
    """Load ``url``, interact with pagers/tabs/scroll, capture XHR JSON."""
    from playwright.async_api import async_playwright

    result = CaptureResult()
    xhr: list[XhrHit] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page(locale=locale)
            page.on("response", lambda r: asyncio.ensure_future(_capture_response(xhr, r)))
            await page.route("**/*", _route_filter)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception as exc:
                result.error = f"goto: {exc}"
            try:
                result.initial_anchor_count = await page.locator(item_sel).count()
            except Exception:
                pass
            last, stale = -1, 0
            for _ in range(rounds):
                try:
                    await page.mouse.wheel(0, 5000)
                    await _click_pagers(page)
                    await _click_year_tabs(page)
                    await asyncio.sleep(1.0)
                    count = await page.locator(item_sel).count()
                except Exception:
                    await asyncio.sleep(1.0)
                    continue
                stale = stale + 1 if count == last else 0
                last = count
                if stale >= stagnant_limit:
                    break
            try:
                result.html = await page.content()
                result.final_url = page.url
                result.url_changed = result.final_url.split("#")[0] != url.split("#")[0]
            except Exception as exc:
                result.error = f"content: {exc}"
        finally:
            await browser.close()
    result.xhr = xhr
    return result
