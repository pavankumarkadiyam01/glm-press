"""The per-domain registry (``config/registry.json``).

The registry is the crawler's runtime config: for each domain it records how
to fetch that site (mode, endpoint template, pagination, mapper), the QA
expectation (``expected_total``) and runtime health. The discovery probe
writes it; ``crawl`` reads and updates it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .models import RegistryEntry, utc_now_iso

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_PATH = REPO_ROOT / "config" / "registry.json"
DEFAULT_SEED_PATH = REPO_ROOT / "config" / "domains.yaml"

# After N consecutive API-tier failures the domain is auto-demoted to the
# static/browser path and flagged for re-discovery (guardrail: an undocumented
# API is not a contract; never let a drifted endpoint write empty results).
DEMOTE_AFTER_FAILURES = 3


class Registry:
    def __init__(self, path: Optional[Path] = DEFAULT_REGISTRY_PATH) -> None:
        self.path = Path(path) if path is not None else None
        self.entries: dict[str, RegistryEntry] = {}
        if self.path is not None:
            self.load()

    # -- persistence -------------------------------------------------------
    def load(self) -> None:
        self.entries = {}
        if self.path is None or not self.path.exists():
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        for item in raw.get("domains", []):
            entry = RegistryEntry(**item)
            self.entries[entry.domain] = entry

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated": utc_now_iso(),
            "domains": [e.model_dump() for e in self.sorted_entries()],
        }
        self.path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    # -- access --------------------------------------------------------------
    def sorted_entries(self) -> list[RegistryEntry]:
        return sorted(self.entries.values(), key=lambda e: e.domain)

    def get(self, domain: str) -> Optional[RegistryEntry]:
        return self.entries.get(domain)

    def upsert(self, entry: RegistryEntry) -> RegistryEntry:
        self.entries[entry.domain] = entry
        return entry

    # -- health bookkeeping ----------------------------------------------------
    def record_success(self, domain: str, tier: str, found: int) -> None:
        """Record a successful crawl result. Note: this deliberately does NOT
        reset the API failure counter - API failures demote independently of
        whether the fallback tiers keep the domain alive."""
        entry = self.entries.get(domain)
        if entry is None:
            return
        now = utc_now_iso()
        entry.health.last_tier = tier
        entry.health.last_found = found
        entry.health.last_success = now
        entry.health.last_checked = now

    def record_api_success(self, domain: str) -> None:
        """The API tier delivered - clear its failure counter."""
        entry = self.entries.get(domain)
        if entry is None:
            return
        entry.health.consecutive_failures = 0
        entry.health.demoted = False

    def record_api_failure(self, domain: str, reason: str) -> None:
        entry = self.entries.get(domain)
        if entry is None:
            return
        entry.health.consecutive_failures += 1
        entry.health.last_checked = utc_now_iso()
        if (
            entry.mode == "api"
            and entry.health.consecutive_failures >= DEMOTE_AFTER_FAILURES
        ):
            entry.mode = "static"
            entry.health.demoted = True
            note = f"api demoted after {entry.health.consecutive_failures} failures ({reason[:80]}) - re-run probe"
            entry.notes = f"{entry.notes} | {note}" if entry.notes else note

    # -- seeding ---------------------------------------------------------------
    def sync_from_seed(self, seed_path: Path = DEFAULT_SEED_PATH) -> list[str]:
        """Add domains found in the seed yaml that are missing from the
        registry. Existing entries are never overwritten. Returns the
        newly added domains."""
        import yaml

        added: list[str] = []
        seed = yaml.safe_load(seed_path.read_text(encoding="utf-8")) or {}
        for item in seed.get("domains", []):
            domain = item.get("domain")
            if not domain or domain in self.entries:
                continue
            status = str(item.get("audit_status", "")).lower()
            audit_class = str(item.get("audit_class", "tbd")).lower()
            if status == "solved":
                mode = "static"
            elif audit_class == "a":
                mode = "browser"
            else:
                mode = "unknown"
            fields = {k: v for k, v in item.items()
                      if k in RegistryEntry.model_fields}
            fields["mode"] = mode
            notes = fields.pop("notes", "") or ""
            audit_note = (
                f"seed: class {audit_class}, audit missed {item.get('audit_missed', '?')}"
            )
            fields["notes"] = f"{audit_note} | {notes}".strip(" |")
            self.upsert(RegistryEntry(**fields))
            added.append(domain)
        return added
