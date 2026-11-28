from crawler.adapters.static_adapter import StaticAdapter
from crawler.adapters.xhr_adapter import XhrAdapter
from crawler.adapters.base import AdapterError

from conftest import (
    NORTHMET_URL,
    VOLTARIA_URL,
    fixture_path,
    make_ctx,
    northmet_entry,
    presswire_entry,
    wp_mapping,
)


def test_static_adapter_extracts_items(tmp_path):
    ctx = make_ctx(
        mapping={},
        overrides={NORTHMET_URL: fixture_path("static_site.html")},
        data_dir=tmp_path,
    )
    items = StaticAdapter().run(northmet_entry(), ctx)
    assert len(items) == 15
    assert all(i.source_tier == "static" for i in items)
    assert items[0].company == "Northmet AB"


def test_static_adapter_returns_empty_on_js_site(tmp_path):
    ctx = make_ctx(
        mapping={},
        overrides={VOLTARIA_URL: fixture_path("next_data_site.html")},
        data_dir=tmp_path,
    )
    from conftest import voltaria_entry

    assert StaticAdapter().run(voltaria_entry(), ctx) == []


def test_xhr_adapter_wordpress_shortcut(tmp_path):
    ctx = make_ctx(mapping=wp_mapping(), data_dir=tmp_path)
    entry = presswire_entry(mode="unknown", endpoint=None)
    # ctx has only the per_page=100 page-1 fixture -> single page, 10 items
    items = XhrAdapter().run(entry, ctx)
    assert len(items) == 10
    assert all(i.source_tier == "xhr" for i in items)
    assert items[0].title == "Presswire appoints new Chief Executive Officer"
    # wp date_gmt is picked up by the key-guesser and normalized
    assert items[0].published_at == "2025-05-02"


def test_xhr_adapter_hidden_pager(tmp_path):
    ctx = make_ctx(
        mapping={},
        overrides={
            "https://paged.example/press": fixture_path("paged_home.html"),
            "https://paged.example/press?page=2": fixture_path("paged_page2.html"),
            "https://paged.example/press?page=3": fixture_path("paged_page2.html"),
        },
        data_dir=tmp_path,
    )
    entry = northmet_entry(
        company="Paged Company",
        domain="paged.example",
        source_url="https://paged.example/press",
    )
    items = XhrAdapter().run(entry, ctx)
    assert len(items) == 6
    assert all(i.source_tier == "xhr" for i in items)


def test_xhr_adapter_raises_when_nothing_works(tmp_path):
    ctx = make_ctx(
        mapping={},
        overrides={NORTHMET_URL: fixture_path("static_site.html")},
        data_dir=tmp_path,
    )
    import pytest

    with pytest.raises(AdapterError):
        XhrAdapter().run(northmet_entry(), ctx)
