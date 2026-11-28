import json

from crawler.registry import Registry

from conftest import northmet_entry


def test_save_load_roundtrip(tmp_path):
    path = tmp_path / "registry.json"
    reg = Registry(path)
    assert reg.entries == {}
    reg.upsert(northmet_entry())
    reg.upsert(northmet_entry().__class__(
        company="X", domain="x.example", source_url="https://x.example/"
    ))
    reg.save()
    reg2 = Registry(path)
    assert set(reg2.entries) == {"northmet.example", "x.example"}
    assert reg2.entries["northmet.example"].company == "Northmet AB"


def test_record_success_sets_last_tier(tmp_path):
    reg = Registry(None)
    reg.upsert(northmet_entry())
    reg.record_success("northmet.example", "static", 15)
    entry = reg.get("northmet.example")
    assert entry.health.last_tier == "static"
    assert entry.health.last_found == 15
    assert entry.health.consecutive_failures == 0


def test_api_failure_demotes_after_three(tmp_path):
    reg = Registry(None)
    reg.upsert(northmet_entry(mode="api", endpoint="https://northmet.example/api/news?page={page}"))
    for _ in range(3):
        reg.record_api_failure("northmet.example", "HTTP 404 endpoint gone")
    entry = reg.get("northmet.example")
    assert entry.mode == "static"
    assert entry.health.demoted is True
    assert "re-run probe" in entry.notes


def test_api_failure_below_threshold_keeps_mode(tmp_path):
    reg = Registry(None)
    reg.upsert(northmet_entry(mode="api", endpoint="https://northmet.example/api/news?page={page}"))
    reg.record_api_failure("northmet.example", "HTTP 500")
    entry = reg.get("northmet.example")
    assert entry.mode == "api"
    assert entry.health.demoted is False


def test_seed_sync_adds_missing_domains(tmp_path):
    seed = tmp_path / "domains.yaml"
    seed.write_text(
        "\n".join(
            [
                "domains:",
                "  - company: New Co",
                "    domain: new.example",
                "    source_url: https://new.example/press",
                "    audit_class: B",
                "    audit_status: failing",
                "    audit_missed: 7",
                "  - company: Solved Co",
                "    domain: solved.example",
                "    source_url: https://solved.example/press",
                "    audit_class: ok",
                "    audit_status: solved",
            ]
        ),
        encoding="utf-8",
    )
    reg = Registry(None)
    added = reg.sync_from_seed(seed)
    assert added == ["new.example", "solved.example"]
    assert reg.get("new.example").mode == "unknown"
    assert reg.get("solved.example").mode == "static"
    # never overwrites existing entries
    reg2 = Registry(None)
    reg2.upsert(northmet_entry(mode="browser"))
    assert reg2.sync_from_seed(seed) == ["new.example", "solved.example"]
    assert reg2.get("northmet.example").mode == "browser"


def test_registry_file_has_json_shape(tmp_path):
    path = tmp_path / "registry.json"
    reg = Registry(path)
    reg.upsert(northmet_entry())
    reg.save()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert isinstance(data["domains"], list)
