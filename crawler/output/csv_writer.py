"""CSV output.

File structure (raw archive and CSV output mirror each other per domain):

    data/
    ├── raw/<domain>/            # immutable raw snapshots per fetch
    │   ├── 20260127T101500Z-a1b2c3d4.html
    │   └── index.jsonl          # ts, url, status, file
    └── csv/
        ├── <domain>.csv         # one row per press release of that domain
        ├── all_press_releases.csv   # combined across all domains
        └── _run_summary.csv     # per-run QA: expected vs found vs tier

Every CSV has the identical column structure (CSV_COLUMNS). Writes are
utf-8-sig (Excel-friendly) with QUOTE_ALL, and merges with existing rows by
URL (richest copy wins) so re-runs never duplicate or lose data.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, Optional

from ..models import CrawlResult, PressRelease

CSV_COLUMNS = [
    "company",
    "domain",
    "title",
    "published_at",
    "url",
    "source_tier",
    "collected_at",
    "content_hash",
    "body",
]

_COMBINED_NAME = "all_press_releases.csv"
_SUMMARY_NAME = "_run_summary.csv"


def domain_csv_path(data_dir, domain: str) -> Path:
    return Path(data_dir) / "csv" / f"{domain}.csv"


def read_domain_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return [dict(row) for row in csv.DictReader(fh)]


def _row_key(row: dict) -> str:
    return row.get("url") or f"hash:{row.get('content_hash')}" or f"title:{row.get('title')}"


def _better(a: dict, b: dict) -> bool:
    """Is row ``a`` richer/newer than row ``b``?"""
    return (
        (1 if a.get("body") else 0, 1 if a.get("published_at") else 0, a.get("collected_at") or "")
        > (1 if b.get("body") else 0, 1 if b.get("published_at") else 0, b.get("collected_at") or "")
    )


def write_domain_csv(
    items: Iterable[PressRelease], data_dir, domain: str, merge: bool = True
) -> Path:
    path = domain_csv_path(data_dir, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_domain_csv(path) if (merge and path.exists()) else []
    merged: dict[str, dict] = {_row_key(r): r for r in existing}
    for item in items:
        row = {c: item.model_dump().get(c, "") for c in CSV_COLUMNS}
        key = _row_key(row)
        prev = merged.get(key)
        if prev is None or _better(row, prev):
            merged[key] = row
    ordered = sorted(merged.values(), key=lambda r: (r.get("published_at") or ""), reverse=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for row in ordered:
            writer.writerow(row)
    return path


def write_combined_csv(data_dir) -> Path:
    """Concatenate every per-domain CSV into all_press_releases.csv."""
    csv_dir = Path(data_dir) / "csv"
    path = csv_dir / _COMBINED_NAME
    rows: list[dict] = []
    if csv_dir.exists():
        for file in sorted(csv_dir.glob("*.csv")):
            if file.name in (_COMBINED_NAME, _SUMMARY_NAME):
                continue
            rows.extend(read_domain_csv(file))
    rows.sort(key=lambda r: (r.get("domain") or "", r.get("published_at") or ""), reverse=False)
    rows.sort(key=lambda r: (r.get("published_at") or ""), reverse=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in CSV_COLUMNS})
    return path


SUMMARY_COLUMNS = [
    "collected_at",
    "domain",
    "company",
    "expected",
    "found",
    "missed",
    "tier",
    "tiers",
]


def write_run_summary(results: Iterable[CrawlResult], data_dir, append: bool = True) -> Path:
    path = Path(data_dir) / "csv" / _SUMMARY_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    results = list(results)
    new_header = not (append and path.exists())
    with path.open("a", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=SUMMARY_COLUMNS, quoting=csv.QUOTE_ALL)
        if new_header:
            writer.writeheader()
        for r in results:
            writer.writerow(
                {
                    "collected_at": r.collected_at,
                    "domain": r.domain,
                    "company": r.company,
                    "expected": r.expected if r.expected is not None else "",
                    "found": r.found,
                    "missed": r.missed,
                    "tier": r.tier or "",
                    "tiers": ";".join(f"{k}:{v}" for k, v in r.tiers.items()),
                }
            )
    return path


def read_last_summary(data_dir) -> Optional[list[dict]]:
    """The most recent run block from _run_summary.csv (for `report`)."""
    path = Path(data_dir) / "csv" / _SUMMARY_NAME
    if not path.exists():
        return None
    rows = read_domain_csv(path)
    if not rows:
        return None
    last_ts = max(r.get("collected_at", "") for r in rows)
    return [r for r in rows if r.get("collected_at") == last_ts]
