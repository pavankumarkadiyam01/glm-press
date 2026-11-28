from crawler.extract.html_parse import (
    detect_rss,
    extract_release_links,
    framework_markers,
)

from conftest import NORTHMET_URL, fixture_text


def test_extracts_all_fifteen_items():
    items = extract_release_links(fixture_text("static_site.html"), NORTHMET_URL)
    assert len(items) == 15


def test_titles_and_dates():
    items = extract_release_links(fixture_text("static_site.html"), NORTHMET_URL)
    first = items[0]
    assert first["title"].startswith("Northmet interim report Q1 2025")
    assert first["published_at"] == "2025-04-29"
    # plain-text (non <time>) date is parsed too
    by_url = {i["url"]: i for i in items}
    plain = by_url["https://northmet.example/press/northmet-dividend-proposal-2023/"]
    assert plain["published_at"] == "2024-02-14"


def test_urls_are_absolute_and_same_site():
    items = extract_release_links(fixture_text("static_site.html"), NORTHMET_URL)
    for item in items:
        assert item["url"].startswith("https://northmet.example/")


def test_nav_and_boilerplate_excluded():
    items = extract_release_links(fixture_text("static_site.html"), NORTHMET_URL)
    urls = {i["url"] for i in items}
    assert "https://northmet.example/contact" not in urls
    assert "https://northmet.example/about/strategy" not in urls
    titles = {i["title"].lower() for i in items}
    assert "subscribe to rss" not in titles
    assert "contact us" not in titles


def test_news_path_hint_counts():
    items = extract_release_links(fixture_text("static_site.html"), NORTHMET_URL)
    urls = {i["url"] for i in items}
    assert "https://northmet.example/news/northmet-sustainability-award-2024/" in urls


def test_detect_rss():
    rss = detect_rss(fixture_text("static_site.html"), NORTHMET_URL)
    assert rss == "https://northmet.example/press/rss.xml"


def test_framework_markers_wordpress():
    markers = framework_markers(fixture_text("wp_home.html"))
    assert markers["wordpress"] is True
    assert markers["initial_state"] is True


def test_framework_markers_static_site():
    markers = framework_markers(fixture_text("static_site.html"))
    assert not any(markers.values())
