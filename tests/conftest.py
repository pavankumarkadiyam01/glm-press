"""Shared test helpers: repo-root import path, fixture loader, offline ctx."""
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from crawler.context import CrawlContext  # noqa: E402
from crawler.models import MapperSpec, PaginationSpec, RegistryEntry  # noqa: E402
from crawler.registry import Registry  # noqa: E402
from crawler.utils.testing import FakeHTTP  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures"

NORTHMET_URL = "https://northmet.example/news-and-press"
VOLTARIA_URL = "https://voltaria.example/press"
PRESSWIRE_URL = "https://presswire.example/news"
WP_API_URL = "https://presswire.example/wp-json/wp/v2/posts?per_page=10&page={page}"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_path(name: str) -> Path:
    return FIXTURES / name


def make_ctx(mapping=None, overrides=None, data_dir=None):
    """Offline CrawlContext backed by FakeHTTP + local HTML overrides."""
    return CrawlContext(
        http=FakeHTTP(mapping or {}),
        data_dir=data_dir or Path(tempfile.mkdtemp()),
        local_overrides=overrides or {},
    )


def wp_mapping():
    return {
        WP_API_URL.replace("{page}", "1"): fixture_path("wp_posts_page1.json"),
        WP_API_URL.replace("{page}", "2"): fixture_path("wp_posts_page2.json"),
        WP_API_URL.replace("{page}", "3"): fixture_path("wp_posts_page3.json"),
        # probe uses per_page=100
        "https://presswire.example/wp-json/wp/v2/posts?per_page=100&page=1": fixture_path("wp_posts_page1.json"),
    }


def northmet_entry(**kw):
    base = dict(
        company="Northmet AB",
        domain="northmet.example",
        source_url=NORTHMET_URL,
    )
    base.update(kw)
    return RegistryEntry(**base)


def voltaria_entry(**kw):
    base = dict(
        company="Voltaria AB",
        domain="voltaria.example",
        source_url=VOLTARIA_URL,
    )
    base.update(kw)
    return RegistryEntry(**base)


def presswire_entry(**kw):
    base = dict(
        company="Presswire AB",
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
    base.update(kw)
    return RegistryEntry(**base)


@pytest.fixture()
def tmp_data_dir(tmp_path):
    return tmp_path / "data"
