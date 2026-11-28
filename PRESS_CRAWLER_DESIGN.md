# Press Release Crawler — API-First Architecture (Working Idea → v1.0)

## 1. Problem

The generic static crawler misses rows on company IR/press-release pages where
content is hidden behind scripts. Current failures (Q3 coverage audit):

| Company | Missed | URL | Failure class |
|---|---|---|---|
| Volvo Cars | 34 | investors.volvocars.com/en/news-and-events/financial-news-press-releases | A — fully client-side rendered |
| Studsvik | 25 | investors.studsvik.com/en/press-releases | ✅ works (already solved) |
| AB Volvo | 21 | volvogroup.com/en/news-and-media.html | B — pager (551 numbered pages; Cision; RSS exists) |
| Hoodin | 19 | investors.hoodin.com/ir-news | B — numbered pager [1–5] |
| Safello | 16 | safello.com/investors/press | C — year filter tabs, same URL |
| SKF | 16 | skf.com/us/newsroom/press-releases | ✅ works |
| Boliden | 15 | investors.boliden.com/en/reports-and-presentations/press-releases | ✅ works |
| Qiiwi | 12 | qiiwi.com/press-releases | B — "Page 1 of 27", Prev/Next; likely WordPress |
| VNV Global | 12 | vnv.global/investor-relations/press-releases | TBD (likely WordPress) |
| Balco | 11 | balcogroup.se/en/press | B — script pager: `<li>` items, **no href**, 19 pages × 10, URL never changes |
| Verisure | 11 | verisure.com/financial-results-reports-and-presentations | TBD |
| Hybricon | 10 | hybricon.se/ir-media | TBD (likely WordPress) |
| Holmen | 10 | holmen.com/en/Newsroom/press/press-releases | B — Optimizely/EPiServer AJAX pager |

**Three distinct failure classes, not one:**

- **A — JS-rendered list**: zero items in served HTML (Volvo Cars IR).
- **B — JS pager / load-more**: items on page 1, but pagination keeps the same URL (Balco, Hoodin, Qiiwi, Holmen).
- **C — filter tabs**: paging = clicking year/category tabs, same URL (Safello).

## 2. Core Idea

**API-first as the primary source, driven by a per-domain registry — not API-only.**
Most of these pages load content from internal APIs/XHR endpoints. If we can
discover and record those endpoints, the crawler consumes clean, stable JSON
instead of rendering pages. The generic static crawler is demoted to a
safety-net fallback, not replaced.

Why API-first:
- Cheapest per run (one JSON call vs rendering a page).
- JSON schemas drift far slower than CSS selectors / DOM structure.
- APIs return totals (`totalItems: 2751`) → "Missed" count becomes an
  automatic QA assertion (expected vs received each run).
- One mechanism handles all three failure classes (tabs/pagers just change API params).

Caveat: not every page is fully API-fed — several server-render page 1 (AB Volvo,
Hoodin, Safello, Qiiwi, Balco); the API only serves *subsequent* pages, or the
pager silently accepts `?page=2` server-side. Hence registry modes, not API-only.

## 3. Architecture — Components

| Component | Job | Runs when |
|---|---|---|
| **Discovery probe** (new tool) | Find how a site serves data: sniffs XHR while clicking pagers/tabs/scrolling, scores responses, writes registry entry | Once per domain — onboarding or when a domain breaks |
| **Registry** (config file, in git) | Per domain: mode, endpoint template, params, pagination, mapper, expected total | Read at runtime; written by probe |
| **Main crawler** (existing) | Fetch press releases via registered adapters + fallbacks | Daily / scheduled |
| **API adapter** | Replays registered endpoint, validates response, maps fields | Per domain, when `mode: api` |

Probe = cartographer, registry = map, crawler = driver. The driver never draws
maps; when a map goes stale, the crawler flags it and the probe re-runs for
that one domain. The probe is ~90% shared code with the Playwright fallback
module (same capture logic, different output: endpoints + templates vs items).

## 4. Registry Entry Schema

```json
{
  "domain": "balcogroup.se",
  "mode": "api",
  "endpoint": "https://balcogroup.se/api/news?page={page}&lang=en",
  "method": "GET",
  "pagination": {"type": "page-number", "stop": "empty-array"},
  "item_path": "$.results[*]",
  "mapper": {"title": "$.title", "date": "$.publishDate", "url": "$.link"},
  "expected_total": 190,
  "health": {"consecutive_failures": 0, "last_checked": "..."}
}
```

Modes: `api` | `static` | `browser` (no API found → generic crawler /
Playwright, e.g. Volvo Cars IR).

## 5. Runtime Pipeline (cheapest first)

```
registry lookup
  → API adapter (validated, healthy)          ← frontliner
  → static parse (server-rendered sites)
  → Tier 0: harvest embedded JSON (__NEXT_DATA__, window.__INITIAL_STATE__, JSON-LD)
  → Tier 1: reversed XHR endpoint
  → Tier 2: Playwright dynamic fallback (scroll + pager-click + tab-walk, JSON-first)
  → Tier 3: wire services (Cision / GlobeNewswire / MFN), RSS, sitemap.xml detail URLs
```

Escalation trigger: the **Missed column** — after each run, if
`found < expected` (or HTML has an empty list container + framework markers),
re-run that URL down the chain. Record winning tier per **domain** in the
registry so subsequent runs jump straight to it.

## 6. Key Code Sketches

**Tier 0 — find item arrays in embedded JSON (no browser):**

```python
def find_item_arrays(node):
    if isinstance(node, list) and node and all(isinstance(x, dict) for x in node):
        keys = {k.lower() for d in node[:5] for k in d}
        if sum(any(h in k for h in ("title", "name", "date", "published", "url", "link"))
               for k in keys) >= 2:
            yield node
    if isinstance(node, dict):   [find_item_arrays(v) for v in node.values()]
    elif isinstance(node, list):  [find_item_arrays(v) for v in node]
```

**Tier 2 — one Playwright module (scroll + pager + tabs), JSON-first:**

```python
async def dynamic_fallback(url, item_sel="a[href]", rounds=40, stagnant_limit=3):
    xhr = []                                   # captured JSON beats DOM parsing
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(locale="sv-SE")
        page.on("response", lambda r: xhr.append((r.url, r.json()))
                if r.request.resource_type in ("xhr", "fetch")
                and "json" in (r.headers.get("content-type") or "") else None)
        await page.route("**/*", lambda route: route.abort()
                if route.request.resource_type in ("image", "font", "media") else route.continue_())
        await page.goto(url, wait_until="domcontentloaded")   # never networkidle
        last, stale = -1, 0
        for _ in range(rounds):
            await page.mouse.wheel(0, 5000)
            for label in ("next", "load more", "show more", "visa fler", "nästa", "äldre"):
                loc = page.get_by_role("button", name=label)
                if await loc.count():
                    try: await loc.first.click(timeout=1500)
                    except Exception: pass
            await asyncio.sleep(1.0)
            n = await page.locator(item_sel).count()
            stale = stale + 1 if n == last else 0
            last = n
            if stale >= stagnant_limit: break
        html = await page.content()
        await browser.close()
    return {"xhr": xhr, "html": html}
```

**Discovery probe = same capture + interaction loop, but output is the winning
endpoint + request template written to the registry (scored: array of dicts
with title/date keys; length/total matches expected count).**

## 7. Guardrails

- **Undocumented APIs are not contracts** — validate every response against
  the mapper (Pydantic/jsonschema); 2–3 consecutive schema failures → auto-demote
  domain to static/browser mode + flag for re-discovery. Never let a broken API
  silently write empty results.
- **Record full request templates**, not just URLs: method, POST body, cookies,
  CSRF headers. Confirm the request replays outside the browser.
- **Accept HTML-fragment APIs too** (Episerver/Optimizely block endpoints,
  e.g. Holmen) — stable fragment endpoints are fine.
- **Test hidden query params first** (`?page=2` server-side) before assuming
  an API is needed — several CMS pagers accept them (test Balco, Hoodin, Qiiwi).
- **WordPress shortcut** (Qiiwi, Hybricon, VNV likely): `/wp-json/wp/v2/posts?per_page=100&page=N` — public, zero discovery needed.
- **Politeness**: these are undocumented endpoints of small IR sites — 1 request
  per 2–5s, respect robots.txt/ToS, cache raw responses.
- **Store raw HTML/JSON per fetch** — parser bugs never require re-crawling.
- **Normalize + dedupe**: `{company, title, published_at, url, body, source_tier}`,
  dedupe by URL/content hash (wire services overlap IR pages).

## 8. Build Plan

- **Day 1–2**: Discovery probe (Playwright response-sniffer + scorer + registry
  writer, ~150 lines on the capture module). Run against the ~10 failing
  domains → catalog: class, endpoint, RSS, sitemap per domain.
- **Day 2–3**: Tier 0 + Tier 1 adapters + registry loading in the main crawler.
- **Day 3–4**: Playwright fallback module + escalation trigger wiring.
- **Day 4**: Wire services (Cision/GNW/MFN) + RSS + sitemap.xml for stubborn domains.
- **Day 5**: Per-domain metrics, missed-ratio alerting, health/demotion logic.

---

*Implementation status (v1.0): all components above are implemented and
covered by offline unit tests — see README.md for the layout and `python -m
crawler.cli demo` for a live tour. The Tier 2 sketch above became
`crawler/browser/capture.py` (shared by the probe); the pipeline lives in
`crawler/pipeline.py`.*
