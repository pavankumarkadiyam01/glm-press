import pytest

from crawler.adapters.api_adapter import ApiAdapter
from crawler.adapters.base import AdapterError
from crawler.models import PaginationSpec

from conftest import make_ctx, presswire_entry, wp_mapping


def test_api_adapter_walks_pages_and_maps_fields(tmp_path):
    ctx = make_ctx(mapping=wp_mapping(), data_dir=tmp_path)
    entry = presswire_entry()
    items = ApiAdapter().run(entry, ctx)
    # 10 items on page 1 + 5 on page 2; the short page stops the walk
    assert len(items) == 15
    first = items[0]
    assert first.source_tier == "api"
    assert first.company == "Presswire AB"
    assert first.title == "Presswire appoints new Chief Executive Officer"
    assert first.url == "https://presswire.example/press/new-chief-executive-officer"
    assert first.published_at == "2025-05-02"
    assert first.body.startswith("The board of Presswire AB")
    assert "<p>" not in first.body  # html stripped


def test_api_adapter_single_page_mode():
    # pagination type "none": fetch the endpoint once, no walking
    import json

    from crawler.context import CrawlContext
    from crawler.models import MapperSpec
    from crawler.utils.testing import FakeHTTP

    doc = [{"title": "Only item on a single-shot endpoint", "link": "/a", "date": "2025-01-01"}]
    http = FakeHTTP({"https://x.example/api/news": json.dumps(doc)})
    ctx = CrawlContext(http=http, data_dir="/tmp")
    entry = presswire_entry(
        domain="x.example",
        source_url="https://x.example/",
        endpoint="https://x.example/api/news",
        item_path="$[*]",
        mapper=MapperSpec(title="$.title", url="$.link", date="$.date"),
        pagination=PaginationSpec(type="none", stop="empty-array", per_page=1),
        expected_total=None,
    )
    items = ApiAdapter().run(entry, ctx)
    assert len(items) == 1
    assert items[0].title == "Only item on a single-shot endpoint"


def test_api_adapter_404_raises(tmp_path):
    ctx = make_ctx(mapping={}, data_dir=tmp_path)
    entry = presswire_entry()
    with pytest.raises(AdapterError):
        ApiAdapter().run(entry, ctx)


def test_api_adapter_requires_endpoint(tmp_path):
    ctx = make_ctx(mapping={}, data_dir=tmp_path)
    entry = presswire_entry(mode="static", endpoint=None)
    with pytest.raises(AdapterError):
        ApiAdapter().run(entry, ctx)


def test_api_adapter_schema_drift_raises(tmp_path):
    # endpoint answers JSON that no longer matches the mapper
    import json

    from crawler.utils.testing import FakeHTTP

    from crawler.context import CrawlContext

    bad = [{"headline_only": "no title field", "x": 1}] * 5
    http = FakeHTTP({"https://presswire.example/wp-json": json.dumps(bad)})
    # map any page request to the bad doc
    http.mapping["https://presswire.example/wp-json/wp/v2/posts?per_page=10&page=1"] = json.dumps(bad)
    ctx = CrawlContext(http=http, data_dir="/tmp")
    entry = presswire_entry()
    with pytest.raises(AdapterError):
        ApiAdapter().run(entry, ctx)
