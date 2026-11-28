from crawler.extract.embedded_json import (
    extract_json_candidates,
    find_item_arrays,
    find_item_arrays_with_path,
    guess_mapper,
    harvest_items,
    map_item_array,
)

from conftest import VOLTARIA_URL, fixture_text

HTML = fixture_text("next_data_site.html")


def test_next_data_extracted():
    docs = extract_json_candidates(HTML)
    assert len(docs) == 1
    assert len(docs[0]["props"]["pageProps"]["pressReleases"]) == 30


def test_find_item_arrays_locates_press_releases():
    doc = extract_json_candidates(HTML)[0]
    arrays = list(find_item_arrays(doc))
    assert arrays == [doc["props"]["pageProps"]["pressReleases"]]


def test_find_item_arrays_with_path():
    doc = extract_json_candidates(HTML)[0]
    found = dict(find_item_arrays_with_path(doc))
    assert "$.props.pageProps.pressReleases[*]" in found
    assert len(found["$.props.pageProps.pressReleases[*]"]) == 30


def test_harvest_items_maps_thirty():
    items = harvest_items(HTML, "Voltaria AB", "voltaria.example", VOLTARIA_URL)
    assert len(items) == 30
    first = items[0]
    assert first.company == "Voltaria AB"
    assert first.title.startswith("Voltaria ")
    assert first.url.startswith("https://voltaria.example/press/")
    assert first.published_at and len(first.published_at) == 10
    assert first.body  # summary mapped
    assert first.content_hash


def test_map_item_array_ignores_titleless_rows():
    arr = [
        {"title": "A proper headline here", "date": "2025-01-01", "link": "/x"},
        {"date": "2025-01-02"},  # no title -> skipped
    ]
    items = map_item_array(arr, "C", "c.example", "https://c.example/")
    assert len(items) == 1


def test_guess_mapper_matches_keys():
    arr = [{"title": "T", "publishDate": "2025-01-01", "link": "/a"}]
    mapper = guess_mapper(arr)
    assert mapper.title == "$.title"
    assert mapper.date == "$.publishDate"
    assert mapper.url == "$.link"


def test_guess_mapper_nested_wordpress():
    arr = [{"title": {"rendered": "T"}, "link": "/a", "date_gmt": "2025-01-01T10:00:00"}]
    mapper = guess_mapper(arr)
    assert mapper.title == "$.title.rendered"
    assert mapper.date == "$.date_gmt"
    assert mapper.url == "$.link"


def test_no_candidates_in_plain_html():
    from crawler.extract.embedded_json import extract_json_candidates

    assert extract_json_candidates("<html><body>plain</body></html>") == []
    assert harvest_items("<html><body>plain</body></html>", "C", "c.example") == []
