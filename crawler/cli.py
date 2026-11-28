"""Command line interface.

    python -m crawler.cli demo                     # offline, uses bundled fixtures
    python -m crawler.cli crawl [--domain D]       # daily run; writes data/csv/*.csv
    python -m crawler.cli probe [--domain D]       # discovery; updates the registry
    python -m crawler.cli report                   # QA table from the last run
    python -m crawler.cli validate                 # sanity-check the registry
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Optional, Sequence

from .context import CrawlContext
from .discovery.probe import DiscoveryProbe
from .models import MapperSpec, PaginationSpec, RegistryEntry
from .output.csv_writer import read_last_summary
from .pipeline import Pipeline
from .registry import REPO_ROOT, Registry
from .utils.testing import FakeHTTP

DEMO_DATA_DIR = REPO_ROOT / "examples" / "data"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

NORTHMET_URL = "https://northmet.example/news-and-press"
VOLTARIA_URL = "https://voltaria.example/press"
PRESSWIRE_URL = "https://presswire.example/news"
WP_API_URL = "https://presswire.example/wp-json/wp/v2/posts?per_page=10&page={page}"

log = logging.getLogger("crawler")


def _table(rows: Sequence[Sequence], headers: Sequence[str]) -> str:
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]
    lines = [
        "  ".join(str(h).ljust(w) for h, w in zip(headers, widths)),
        "  ".join("-" * w for w in widths),
    ]
    for row in rows:
        lines.append("  ".join(str(c).ljust(w) for c, w in zip(row, widths)))
    return "\n".join(lines)


def _build_ctx(args, offline: bool = False) -> CrawlContext:
    if offline:
        return CrawlContext(http=FakeHTTP(), data_dir=args.data_dir)
    return CrawlContext(data_dir=args.data_dir)


# -- commands ----------------------------------------------------------------
def cmd_crawl(args) -> int:
    registry = Registry(Path(args.registry))
    added = registry.sync_from_seed(Path(args.seed))
    if added:
        log.info("seeded %d new domain(s) from %s", len(added), args.seed)
    entries = registry.sorted_entries()
    if args.domain:
        entries = [e for e in entries if e.domain == args.domain]
        if not entries:
            log.error("unknown domain %r (see %s)", args.domain, args.seed)
            return 1
    ctx = _build_ctx(args)
    pipeline = Pipeline(
        registry,
        ctx,
        data_dir=args.data_dir,
        no_browser=args.no_browser,
        tier_limit=args.tier_limit,
        merge_csv=not args.no_merge,
    )
    results = pipeline.run_all(entries)
    rows = [
        (
            r.domain,
            r.company,
            str(r.expected if r.expected is not None else "-"),
            r.found,
            r.missed,
            r.tier or "-",
        )
        for r in results
    ]
    print(_table(rows, ("domain", "company", "expected", "found", "missed", "tier")))
    print(f"\nCSV output under: {Path(args.data_dir).resolve() / 'csv'}")
    print("Run `python -m crawler.cli report` for the QA view.")
    return 0 if all(r.found > 0 for r in results) else 2


def cmd_probe(args) -> int:
    registry = Registry(Path(args.registry))
    registry.sync_from_seed(Path(args.seed))
    entries = registry.sorted_entries()
    if args.domain:
        entries = [e for e in entries if e.domain == args.domain]
    ctx = _build_ctx(args)
    probe = DiscoveryProbe(registry, ctx, use_playwright=not args.no_playwright)
    reports = probe.run(entries)
    rows = [
        (
            r.domain,
            r.probe_class,
            r.mode,
            (r.endpoint[:60] + "...") if len(r.endpoint) > 60 else r.endpoint or "-",
            r.static_items,
            r.rss_url or "-",
        )
        for r in reports
    ]
    print(_table(rows, ("domain", "class", "mode", "endpoint", "static", "rss")))
    catalog = Path(args.data_dir) / "discovery_catalog.json"
    catalog.parent.mkdir(parents=True, exist_ok=True)
    catalog.write_text(
        json.dumps([r.as_dict() for r in reports], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    registry.save()
    print(f"\nCatalog written to {catalog}")
    return 0


def cmd_report(args) -> int:
    registry = Registry(Path(args.registry))
    summary = read_last_summary(args.data_dir)
    if not summary:
        print("No run summary yet - run `python -m crawler.cli crawl` first.")
        return 1
    rows = []
    by_domain = {r["domain"]: r for r in summary}
    for entry in registry.sorted_entries():
        s = by_domain.get(entry.domain)
        if not s:
            continue
        rows.append(
            (
                entry.domain,
                entry.mode,
                s.get("expected") or "-",
                s.get("found", "?"),
                s.get("missed", 0),
                s.get("tier") or "-",
                str(entry.health.consecutive_failures),
            )
        )
    print(_table(rows, ("domain", "mode", "expected", "found", "missed", "tier", "api_fails")))
    print(f"\nRun timestamp: {summary[0].get('collected_at', '?')}")
    return 0


def cmd_validate(args) -> int:
    registry = Registry(Path(args.registry))
    problems = 0
    for entry in registry.sorted_entries():
        issues = []
        if entry.mode == "api":
            if not entry.endpoint:
                issues.append("mode=api but no endpoint")
            elif "{page}" not in entry.endpoint and entry.pagination.type != "none":
                issues.append("endpoint has no {page} placeholder and pagination != none")
            if not entry.item_path.startswith("$"):
                issues.append("item_path must start with '$'")
            if not entry.mapper.title.startswith("$"):
                issues.append("mapper.title must start with '$'")
        if not entry.source_url.startswith("http"):
            issues.append("source_url must be http(s)")
        if entry.expected_total is not None and entry.expected_total < 0:
            issues.append("expected_total must be >= 0")
        status = "OK" if not issues else "PROBLEM"
        print(f"[{status}] {entry.domain} ({entry.mode})")
        for issue in issues:
            print(f"       - {issue}")
        problems += len(issues)
    print(f"\n{len(registry.entries)} entries checked, {problems} problem(s).")
    return 0 if problems == 0 else 1


def cmd_demo(args) -> int:
    """Offline end-to-end run over bundled synthetic fixtures."""
    args.data_dir = str(DEMO_DATA_DIR)
    registry = Registry(None)  # in-memory only

    def entry(**kwargs) -> RegistryEntry:
        return RegistryEntry(**kwargs)

    northmet = entry(
        company="Northmet AB (demo)",
        domain="northmet.example",
        source_url=NORTHMET_URL,
        mode="unknown",
    )
    voltaria = entry(
        company="Voltaria AB (demo)",
        domain="voltaria.example",
        source_url=VOLTARIA_URL,
        mode="unknown",
    )
    presswire = entry(
        company="Presswire AB (demo)",
        domain="presswire.example",
        source_url=PRESSWIRE_URL,
        mode="api",
        endpoint=WP_API_URL,
        item_path="$[*]",
        mapper=MapperSpec(
            title="$.title.rendered",
            url="$.link",
            date="$.date_gmt",
            body="$.content.rendered",
        ),
        pagination=PaginationSpec(type="page-number", stop="empty-array", per_page=10),
        expected_total=15,
    )
    for e in (northmet, voltaria, presswire):
        registry.upsert(e)

    http = FakeHTTP()
    for page in (1, 2, 3):
        http.add(
            WP_API_URL.replace("{page}", str(page)),
            FIXTURES_DIR / f"wp_posts_page{page}.json",
        )
    ctx = CrawlContext(
        http=http,
        data_dir=DEMO_DATA_DIR,
        local_overrides={
            NORTHMET_URL: FIXTURES_DIR / "static_site.html",
            VOLTARIA_URL: FIXTURES_DIR / "next_data_site.html",
        },
    )
    pipeline = Pipeline(registry, ctx, data_dir=DEMO_DATA_DIR, no_browser=True)
    results = pipeline.run_all([northmet, voltaria, presswire])
    print("Crawl (offline, synthetic fixtures):")
    rows = [(r.domain, r.company, str(r.expected), r.found, r.missed, r.tier or "-") for r in results]
    print(_table(rows, ("domain", "company", "expected", "found", "missed", "tier")))

    # quick probe demo on the static fixture (no playwright)
    demo_reg = Registry(None)
    probe_entry = RegistryEntry(
        company="Northmet AB (demo)", domain="northmet.example", source_url=NORTHMET_URL
    )
    demo_reg.upsert(probe_entry)
    probe_http = FakeHTTP(
        {
            "https://northmet.example/sitemap.xml": FIXTURES_DIR / "sitemap_sample.xml",
        }
    )
    probe_ctx = CrawlContext(
        http=probe_http,
        data_dir=DEMO_DATA_DIR,
        local_overrides={NORTHMET_URL: FIXTURES_DIR / "static_site.html"},
    )
    probe = DiscoveryProbe(demo_reg, probe_ctx, use_playwright=False)
    report = probe.probe_domain(probe_entry)
    print("\nProbe (static fixture, no playwright):")
    print(
        _table(
            [(report.domain, report.probe_class, report.mode, report.static_items,
              report.rss_url or "-", "yes" if report.sitemap else "no")],
            ("domain", "class", "mode", "static", "rss", "sitemap"),
        )
    )

    print(f"\nGenerated CSV files under {DEMO_DATA_DIR / 'csv'}:")
    for f in sorted((DEMO_DATA_DIR / "csv").glob("*.csv")):
        print(f"  {f.name}  ({f.stat().st_size} bytes)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="press-crawler", description="API-first press-release crawler"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--registry", default=str(REPO_ROOT / "config" / "registry.json"))
        p.add_argument("--seed", default=str(REPO_ROOT / "config" / "domains.yaml"))
        p.add_argument("--data-dir", default="data")
        p.add_argument("--domain", help="restrict to one domain")

    p = sub.add_parser("crawl", help="run the crawler; writes data/csv/*.csv")
    common(p)
    p.add_argument("--no-browser", action="store_true", help="skip Tier 2 (no playwright)")
    p.add_argument("--no-merge", action="store_true", help="overwrite instead of merging CSVs")
    p.add_argument("--tier-limit", type=int, default=None, help="max tiers to try")
    p.set_defaults(func=cmd_crawl)

    p = sub.add_parser("probe", help="run the discovery probe; updates the registry")
    common(p)
    p.add_argument("--no-playwright", action="store_true", help="skip browser capture")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("report", help="QA table from the last run")
    p.add_argument("--registry", default=str(REPO_ROOT / "config" / "registry.json"))
    p.add_argument("--data-dir", default="data")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("validate", help="sanity-check the registry")
    p.add_argument("--registry", default=str(REPO_ROOT / "config" / "registry.json"))
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("demo", help="offline end-to-end run on bundled fixtures")
    p.add_argument("--data-dir", default=str(DEMO_DATA_DIR))
    p.set_defaults(func=cmd_demo)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)-7s %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
