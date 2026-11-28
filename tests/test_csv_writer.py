from crawler.models import PressRelease
from crawler.output.csv_writer import (
    CSV_COLUMNS,
    domain_csv_path,
    read_domain_csv,
    write_combined_csv,
    write_domain_csv,
    write_run_summary,
)


def _item(n, url=None, body=None, date=None):
    return PressRelease(
        company="Northmet AB",
        domain="northmet.example",
        title=f"Northmet release number {n}",
        url=url or f"https://northmet.example/press/release-{n}",
        published_at=date or f"2025-01-{n:02d}",
        body=body,
        source_tier="static",
    )


def test_write_and_read_roundtrip(tmp_path):
    write_domain_csv([_item(1), _item(2), _item(3)], tmp_path, "northmet.example")
    path = domain_csv_path(tmp_path, "northmet.example")
    assert path.exists()
    rows = read_domain_csv(path)
    assert len(rows) == 3
    assert set(rows[0].keys()) == set(CSV_COLUMNS)
    # newest first
    assert rows[0]["published_at"] >= rows[-1]["published_at"]


def test_merge_dedupes_by_url_and_keeps_richer(tmp_path):
    write_domain_csv([_item(1), _item(2)], tmp_path, "northmet.example")
    # re-run: one duplicate (now with body) + one new row
    write_domain_csv([_item(1, body="Full body text"), _item(3)], tmp_path, "northmet.example")
    rows = read_domain_csv(domain_csv_path(tmp_path, "northmet.example"))
    assert len(rows) == 3
    dup = next(r for r in rows if r["url"].endswith("release-1"))
    assert dup["body"] == "Full body text"


def test_merge_disabled_overwrites(tmp_path):
    write_domain_csv([_item(1), _item(2)], tmp_path, "northmet.example")
    write_domain_csv([_item(3)], tmp_path, "northmet.example", merge=False)
    rows = read_domain_csv(domain_csv_path(tmp_path, "northmet.example"))
    assert len(rows) == 1


def test_combined_csv_aggregates_domains(tmp_path):
    write_domain_csv([_item(1), _item(2)], tmp_path, "northmet.example")
    other = PressRelease(
        company="Voltaria AB", domain="voltaria.example",
        title="Voltaria expands capacity", url="https://voltaria.example/press/x",
        published_at="2025-02-02", source_tier="embedded",
    )
    write_domain_csv([other], tmp_path, "voltaria.example")
    combined = write_combined_csv(tmp_path)
    rows = read_domain_csv(combined)
    assert len(rows) == 3
    assert {r["domain"] for r in rows} == {"northmet.example", "voltaria.example"}


def test_run_summary_written(tmp_path):
    from crawler.models import CrawlResult

    results = [
        CrawlResult(domain="northmet.example", company="Northmet AB",
                    found=15, expected=15, tier="static", tiers={"static": 15}),
        CrawlResult(domain="voltaria.example", company="Voltaria AB",
                    found=30, expected=30, tier="embedded", tiers={"static": 0, "embedded": 30}),
    ]
    write_run_summary(results, tmp_path)
    rows = read_domain_csv(tmp_path / "csv" / "_run_summary.csv")
    assert len(rows) == 2
    assert rows[0]["found"] == "15"
