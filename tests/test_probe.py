from crawler.discovery.probe import DiscoveryProbe
from crawler.registry import Registry

from conftest import (
    NORTHMET_URL,
    PRESSWIRE_URL,
    fixture_path,
    make_ctx,
    northmet_entry,
    presswire_entry,
)


def _probe(reg, ctx):
    return DiscoveryProbe(reg, ctx, use_playwright=False)


def test_probe_static_site(tmp_path):
    reg = Registry(None)
    entry = northmet_entry()
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={"https://northmet.example/sitemap.xml": fixture_path("sitemap_sample.xml")},
        overrides={NORTHMET_URL: fixture_path("static_site.html")},
        data_dir=tmp_path,
    )
    report = _probe(reg, ctx).probe_domain(entry)
    assert report.mode == "static"
    assert report.static_items == 15
    assert report.rss_url == "https://northmet.example/press/rss.xml"
    assert report.sitemap is True
    assert report.probe_class == "OK"
    # registry entry updated
    assert reg.get("northmet.example").mode == "static"
    assert reg.get("northmet.example").rss_url == "https://northmet.example/press/rss.xml"
    assert reg.get("northmet.example").health.last_checked


def test_probe_discovers_wordpress(tmp_path):
    reg = Registry(None)
    entry = presswire_entry(mode="unknown", endpoint=None, expected_total=None)
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={
            # probe probes with per_page=100
            "https://presswire.example/wp-json/wp/v2/posts?per_page=100&page=1": fixture_path("wp_posts_page1.json"),
        },
        overrides={PRESSWIRE_URL: fixture_path("wp_home.html")},
        data_dir=tmp_path,
    )
    report = _probe(reg, ctx).probe_domain(entry)
    assert report.mode == "api"
    assert report.endpoint == (
        "https://presswire.example/wp-json/wp/v2/posts?per_page=100&page={page}"
    )
    saved = reg.get("presswire.example")
    assert saved.mode == "api"
    assert saved.item_path == "$[*]"
    assert saved.mapper.title == "$.title.rendered"
    assert saved.mapper.date == "$.date_gmt"
    assert saved.pagination.per_page == 100
    assert "WordPress REST confirmed" in saved.notes


def test_probe_detects_server_side_pager(tmp_path):
    reg = Registry(None)
    entry = northmet_entry(
        company="Paged Company",
        domain="paged.example",
        source_url="https://paged.example/press",
    )
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={},
        overrides={
            "https://paged.example/press": fixture_path("paged_home.html"),
            "https://paged.example/press?page=2": fixture_path("paged_page2.html"),
        },
        data_dir=tmp_path,
    )
    report = _probe(reg, ctx).probe_domain(entry)
    assert report.mode == "static"
    assert report.server_pager is True
    assert report.probe_class == "B"
    saved = reg.get("paged.example")
    assert saved.static_pager == {"param": "page", "max_pages": 600}


def test_probe_class_a_when_page_has_no_items(tmp_path):
    reg = Registry(None)
    entry = presswire_entry(mode="unknown", endpoint=None, expected_total=None)
    # no wp mapping this time -> wp-json probe misses
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={},
        overrides={PRESSWIRE_URL: fixture_path("wp_home.html")},
        data_dir=tmp_path,
    )
    report = _probe(reg, ctx).probe_domain(entry)
    assert report.static_items == 0
    assert report.probe_class == "A"
    assert report.mode == "browser"  # nothing server-rendered


def test_probe_runs_all_and_saves_registry(tmp_path):
    reg = Registry(None)
    reg.upsert(northmet_entry())
    ctx = make_ctx(
        mapping={"https://northmet.example/sitemap.xml": fixture_path("sitemap_sample.xml")},
        overrides={NORTHMET_URL: fixture_path("static_site.html")},
        data_dir=tmp_path,
    )
    reports = _probe(reg, ctx).run()
    assert len(reports) == 1
    # Registry(None) has no path; saving is a no-op, entries stay in memory
    assert reg.get("northmet.example").mode == "static"
