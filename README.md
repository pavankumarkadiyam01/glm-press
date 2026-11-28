# Press Release Crawler

API-first crawler for company IR / press-release pages, built around a
**per-domain registry** and a **tiered fallback chain**. The old generic
static crawler kept missing rows on JS-heavy pages; this project fixes the
three distinct failure classes behind those misses:

| Class | Symptom | Example |
|---|---|---|
| **A** | Fully client-side rendered list - zero items in served HTML | Volvo Cars IR |
| **B** | JS pager / load-more - items on page 1, pagination keeps the same URL | Balco, Hoodin, Qiiwi, Holmen, AB Volvo |
| **C** | Filter tabs (year/category), same URL | Safello |

Core idea: **API-first as the primary source, driven by a per-domain
registry - not API-only.** Most of these pages load content from internal
XHR endpoints; if we discover and record those endpoints, the crawler
consumes clean, stable JSON instead of rendering pages, and API response
totals turn the audit's "Missed" column into an automatic QA assertion.
Full motivation and architecture: [PRESS_CRAWLER_DESIGN.md](PRESS_CRAWLER_DESIGN.md).

## Components

| Component | Job | Runs when |
|---|---|---|
| **Discovery probe** | Find how a site serves data (sniff XHR while clicking pagers/tabs, score responses, replay outside the browser, write registry entry) | Once per domain - onboarding, or when a domain breaks |
| **Registry** (`config/registry.json`, in git) | Per domain: mode, endpoint template, pagination, mapper, expected total, health | Read at runtime; written by probe + crawl |
| **Main crawler** (`python -m crawler.cli crawl`) | Fetch press releases via tiered adapters; write CSVs; ratchet expectations | Daily / scheduled |
| **API adapter** | Replay the registered endpoint, validate every response, map fields | Per domain, when `mode: api` |

Probe = cartographer, registry = map, crawler = driver. When a map goes
stale the crawler flags it (undercount / consecutive API failures ->
auto-demotion) and the probe re-runs for that one domain.

## Runtime pipeline (cheapest first)

```
registry lookup
  -> api        replayed, validated endpoint                (frontliner)
  -> static     server-rendered list (+ hidden ?page=N server pager)
  -> embedded   Tier 0: __NEXT_DATA__ / window.__* / JSON-LD
  -> xhr        Tier 1: reversed endpoints (wp-json shortcut, ?page=2 test)
  -> browser    Tier 2: Playwright scroll + pager-click + tab-walk, JSON-first
  -> wire      Tier 3: RSS / sitemap.xml / wire-service feeds
```

Escalation is driven by the **Missed column**: once `expected_total` is
known, the first tier reaching it wins; the winning tier is recorded per
domain so later runs jump straight to it. If nothing reaches it, the best
result is kept, the expectation only ratchets **up**, and the run is
reported as undercounting.

## Install

```bash
pip install -r requirements.txt
playwright install chromium        # only needed for Tier 2 / the probe
```

## Quickstart (offline demo, no network)

```bash
python -m crawler.cli demo
```

Runs the whole pipeline over bundled synthetic fixtures (static page,
`__NEXT_DATA__` page, a WordPress-style API) and the probe on one of them,
then prints the generated files - a 30-second tour of every moving part.

## Daily use

```bash
# 1. classify + register the failing domains (once per domain)
python -m crawler.cli probe                      # all domains
python -m crawler.cli probe --domain balcogroup.se

# 2. crawl everything; writes data/csv/*.csv
python -m crawler.cli crawl                      # all domains
python -m crawler.cli crawl --domain qiiwi.com   # one domain
python -m crawler.cli crawl --no-browser         # skip Tier 2

# 3. QA view: expected vs found vs tier
python -m crawler.cli report

# 4. sanity-check hand-edited registry entries
python -m crawler.cli validate
```

Add `-v` for debug logging. `scripts/run_crawler.py` and `scripts/run_probe.py`
are thin wrappers for cron/schedulers.

## File structure - raw archive and CSV output mirror each other

```
data/
├── raw/                                  # immutable raw snapshots per fetch
│   └── <domain>/                         #   (gitignored)
│       ├── 20260127T101500Z-a1b2c3d4.html
│       └── index.jsonl                   # ts, url, status, file
└── csv/
    ├── <domain>.csv                      # one row per release, per domain
    ├── all_press_releases.csv            # combined across all domains
    └── _run_summary.csv                  # per-run QA: expected/found/tier
```

Rules:

- **Every CSV has the identical column structure**:
  `company, domain, title, published_at, url, source_tier, collected_at, content_hash, body`
- `data/csv/<domain>.csv` mirrors `data/raw/<domain>/` one-to-one - the CSV
  is the collected-document deliverable; the raw archive means parser bugs
  never require re-crawling.
- CSVs are `utf-8-sig` (Excel-friendly), fully quoted, merged by URL on
  every run (richest copy wins) - re-runs never duplicate or lose rows.
- `data/raw/` is gitignored; `data/csv/` is tracked.
- `examples/data/` holds the offline-demo output (synthetic fixture data).

## Registry entry

```json
{
  "domain": "balcogroup.se",
  "company": "Balco",
  "source_url": "https://balcogroup.se/en/press",
  "mode": "api",
  "endpoint": "https://balcogroup.se/api/news?page={page}&lang=en",
  "method": "GET",
  "pagination": {"type": "page-number", "stop": "empty-array"},
  "item_path": "$.results[*]",
  "mapper": {"title": "$.title", "date": "$.publishDate", "url": "$.link"},
  "expected_total": 190,
  "health": {"consecutive_failures": 0, "last_tier": "api"}
}
```

Modes: `api` | `static` | `browser` | `unknown` (probe me). Hand edits are
fine - `crawl` and `probe` preserve unknown fields, and `validate` checks
consistency.

## Guardrails

- **Undocumented APIs are not contracts.** Every API response is validated
  against the mapper; >10% unmappable items, non-JSON bodies or HTTP errors
  raise `AdapterError`, and 3 consecutive failures auto-demote the domain to
  static/browser mode with a `re-run probe` note. A broken endpoint can never
  silently write empty results.
- **Full request templates**, not just URLs: method, POST body, headers are
  recorded; the probe only registers an endpoint after replaying it outside
  the browser.
- **Test hidden query params first** (`?page=2`) - several CMS pagers accept
  them server-side; that is recorded as `static_pager` and walked cheaply.
- **WordPress shortcut**: `/wp-json/wp/v2/posts?per_page=100&page=N` is
  tried before any browser work (Qiiwi / Hybricon / VNV class of sites).
- **Politeness**: 1 request per 2.5 s per domain, retries with backoff,
  robots.txt respected, images/fonts/media blocked in the browser tier,
  every raw response cached to disk.
- **Dedupe everywhere**: by URL, fallback title+date content hash - wire
  services overlap IR pages.

## Tests

```bash
python -m pytest          # fully offline, fixture-driven
```

Fixtures under `tests/fixtures/` cover all four data shapes the crawler can
meet: a server-rendered list, a `__NEXT_DATA__` page, a WordPress REST API
(paginated) and RSS/sitemap feeds.

## Onboarding: a 5-day plan (1-2 tasks per working day)

| Day | Task | What you touch |
|---|---|---|
| **1** | Environment + tour: `pip install -r requirements.txt`, run `python -m crawler.cli demo`, read `PRESS_CRAWLER_DESIGN.md`, skim `crawler/pipeline.py` and `crawler/models.py` | mental model |
| **2** | Run `python -m crawler.cli probe` against the ~10 failing domains; review `data/discovery_catalog.json`; hand-check 2-3 endpoints in a browser dev-tools Network tab | probe + registry |
| **3** | Run `python -m crawler.cli crawl`; compare `found` vs the audit's missed counts; fix mappers for any domain the probe mis-guessed | adapters, registry |
| **4** | Tier 3 coverage for stubborn domains (RSS / sitemap / wire services); add any domain still at 0 | wire adapter |
| **5** | QA loop: `report`, alerting on undercounts, re-probe broken domains, review politeness and raw archive sizes | ops habits |

## Limitations / roadmap

- Sitemap tier yields URL+date skeleton rows (titles are humanized slugs);
  detail-page body fetching is intentionally out of scope for v1.
- The probe's endpoint scoring is heuristic - always eyeball new registry
  entries before the daily run.
- No scheduling/queueing: run `crawl` from cron; results are idempotent.
