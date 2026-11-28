from crawler.adapters.wire_adapter import WireAdapter

from conftest import (
    NORTHMET_URL,
    fixture_path,
    make_ctx,
    northmet_entry,
)


def _ctx_with_feeds(tmp_path, include_rss=True):
    mapping = {"https://northmet.example/sitemap.xml": fixture_path("sitemap_sample.xml")}
    if include_rss:
        mapping["https://northmet.example/press/rss.xml"] = fixture_path("rss_sample.xml")
    overrides = {NORTHMET_URL: fixture_path("static_site.html")}
    return make_ctx(mapping=mapping, overrides=overrides, data_dir=tmp_path)


def test_wire_adapter_prefers_rss(tmp_path):
    ctx = _ctx_with_feeds(tmp_path)
    items = WireAdapter().run(northmet_entry(), ctx)
    assert len(items) == 5
    assert all(i.source_tier == "rss" for i in items)
    assert items[0].url.startswith("https://northmet.example/press/")
    assert items[0].published_at  # pubDate parsed


def test_wire_adapter_falls_back_to_sitemap(tmp_path):
    ctx = _ctx_with_feeds(tmp_path, include_rss=False)
    items = WireAdapter().run(northmet_entry(), ctx)
    assert len(items) == 5
    assert all(i.source_tier == "sitemap" for i in items)
    # only press-like paths pass the filter
    urls = {i.url for i in items}
    assert all("/press/" in u for u in urls)
    assert "https://northmet.example/about/company-overview" not in urls
    # lastmod dates parsed
    assert all(i.published_at for i in items)
