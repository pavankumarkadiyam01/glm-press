from crawler.output.csv_writer import read_domain_csv, domain_csv_path
from crawler.pipeline import Pipeline
from crawler.registry import Registry

from conftest import (
    NORTHMET_URL,
    VOLTARIA_URL,
    fixture_path,
    make_ctx,
    northmet_entry,
    presswire_entry,
    voltaria_entry,
    wp_mapping,
)


def _pipeline(reg, ctx, data_dir, no_browser=True):
    return Pipeline(reg, ctx, data_dir=data_dir, no_browser=no_browser)


def test_api_tier_wins_and_writes_csv(tmp_path):
    reg = Registry(None)
    reg.upsert(presswire_entry())
    ctx = make_ctx(mapping=wp_mapping(), data_dir=tmp_path)
    result = _pipeline(reg, ctx, tmp_path).run_domain(reg.get("presswire.example"))
    assert result.found == 15
    assert result.tier == "api"
    assert set(result.tiers) == {"api"}  # acceptance stopped escalation
    assert result.missed == 0
    rows = read_domain_csv(domain_csv_path(tmp_path, "presswire.example"))
    assert len(rows) == 15


def test_escalation_picks_best_tier_when_expected_unknown(tmp_path):
    reg = Registry(None)
    reg.upsert(voltaria_entry())  # expected_total unknown
    ctx = make_ctx(
        mapping={},
        overrides={VOLTARIA_URL: fixture_path("next_data_site.html")},
        data_dir=tmp_path,
    )
    result = _pipeline(reg, ctx, tmp_path).run_domain(reg.get("voltaria.example"))
    assert result.found == 30
    assert result.tier == "embedded"
    assert result.tiers["static"] == 0
    # expectation ratchets to the best result; winning tier recorded
    entry = reg.get("voltaria.example")
    assert entry.expected_total == 30
    assert entry.health.last_tier == "embedded"


def test_last_tier_is_tried_first(tmp_path):
    reg = Registry(None)
    entry = voltaria_entry()
    entry.health.last_tier = "embedded"
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={},
        overrides={VOLTARIA_URL: fixture_path("next_data_site.html")},
        data_dir=tmp_path,
    )
    plan = [a.name for a in _pipeline(reg, ctx, tmp_path).plan(entry)]
    assert plan[0] == "embedded"
    # voltaria has no api endpoint registered - the api tier is not planned
    assert plan[1:] == ["static", "xhr", "wire"]


def test_win_recorded_after_api_fails_and_static_wins(tmp_path):
    """When api fails but static meets the expectation, static becomes the
    fast path - the api tier is not retried while static keeps delivering."""
    reg = Registry(None)
    entry = presswire_entry(
        domain="flaky.example",
        source_url="https://flaky.example/news",
        endpoint="https://flaky.example/api/gone?page={page}",
    )
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={},
        overrides={"https://flaky.example/news": fixture_path("static_site.html")},
        data_dir=tmp_path,
    )
    pipe = _pipeline(reg, ctx, tmp_path)
    first = pipe.run_domain(reg.get("flaky.example"))
    assert first.tier == "static"
    assert first.found == 15
    assert reg.get("flaky.example").health.consecutive_failures == 1
    # second run: winning tier (static) runs first and satisfies the
    # ratcheted expectation, so api is never retried
    second = pipe.run_domain(reg.get("flaky.example"))
    assert second.tier == "static"
    assert "api" not in second.tiers
    assert reg.get("flaky.example").health.consecutive_failures == 1


def test_demoted_after_three_consecutive_api_failures(tmp_path):
    """While the api tier keeps being attempted and keeps failing (no working
    fallback), it is auto-demoted after 3 consecutive failures."""
    reg = Registry(None)
    entry = presswire_entry(
        domain="flaky.example",
        source_url="https://flaky.example/news",  # no override: fetch fails
        endpoint="https://flaky.example/api/gone?page={page}",
    )
    reg.upsert(entry)
    ctx = make_ctx(mapping={}, overrides={}, data_dir=tmp_path)
    pipe = _pipeline(reg, ctx, tmp_path)
    for run in range(1, 4):
        result = pipe.run_domain(reg.get("flaky.example"))
        assert result.found == 0
        assert reg.get("flaky.example").health.consecutive_failures == run
    saved = reg.get("flaky.example")
    assert saved.mode == "static"
    assert saved.health.demoted is True
    assert "re-run probe" in saved.notes
    # demoted: api removed from the plan entirely
    plan = [a.name for a in pipe.plan(saved)]
    assert "api" not in plan
    after = pipe.run_domain(saved)
    assert "api" not in after.tiers


def test_static_pager_walks_hidden_pages(tmp_path):
    reg = Registry(None)
    entry = northmet_entry(
        company="Paged Company",
        domain="paged.example",
        source_url="https://paged.example/press",
        static_pager={"param": "page", "max_pages": 10},
    )
    reg.upsert(entry)
    ctx = make_ctx(
        mapping={},
        overrides={
            "https://paged.example/press": fixture_path("paged_home.html"),
            "https://paged.example/press?page=2": fixture_path("paged_page2.html"),
            "https://paged.example/press?page=3": fixture_path("paged_page2.html"),
        },
        data_dir=tmp_path,
    )
    result = _pipeline(reg, ctx, tmp_path).run_domain(reg.get("paged.example"))
    assert result.found == 6  # 3 on page 1 + 3 new on page 2; page 3 repeats -> stop


def test_all_tiers_empty_reports_error(tmp_path):
    reg = Registry(None)
    reg.upsert(northmet_entry(source_url="https://empty.example/press"))
    ctx = make_ctx(mapping={}, overrides={}, data_dir=tmp_path)
    result = _pipeline(reg, ctx, tmp_path).run_domain(reg.get("northmet.example"))
    assert result.found == 0
    assert "probe" in (result.error or "")
