"""Data models for the press-release crawler.

Two model families:

- ``PressRelease``  - the normalized unit the CSV writer emits.
- ``RegistryEntry`` - one domain's runtime config: mode, endpoint template,
  pagination, field mapper, expected total, health.

Everything is plain JSON-serializable (pydantic v2) so the registry can be
kept in git and hand-edited when needed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator

from .utils.normalize import content_hash


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PressRelease(BaseModel):
    """One normalized press-release row (the CSV unit)."""

    company: str
    domain: str
    title: str
    url: str = ""
    published_at: Optional[str] = None  # ISO date (YYYY-MM-DD) when known
    body: Optional[str] = None
    source_tier: str = "static"  # api|static|embedded|xhr|browser|browser-dom|rss|sitemap
    collected_at: str = Field(default_factory=utc_now_iso)
    content_hash: Optional[str] = None

    @model_validator(mode="after")
    def _fill_hash(self) -> "PressRelease":
        if not self.content_hash:
            self.content_hash = content_hash(self.title, self.published_at)
        return self


class PaginationSpec(BaseModel):
    """How to walk an API endpoint (or a server-side pager)."""

    type: str = "page-number"  # page-number | none
    page_param: str = "page"
    start: int = 1
    stop: str = "empty-array"  # empty-array | total-pages
    per_page: int = 100  # page size hint; a short page means "last page"
    max_pages: int = 600  # hard safety cap
    total_pages_path: Optional[str] = None  # JSONPath to total-pages field


class MapperSpec(BaseModel):
    """JSONPath field mapping from a raw API item to a PressRelease."""

    title: str = "$.title"
    url: Optional[str] = "$.url"
    date: Optional[str] = "$.date"
    body: Optional[str] = None


class HealthState(BaseModel):
    """Runtime health of a domain entry; drives demotion + fast-pathing."""

    consecutive_failures: int = 0
    last_success: Optional[str] = None
    last_checked: Optional[str] = None
    last_tier: Optional[str] = None
    last_found: Optional[int] = None
    demoted: bool = False


class RegistryEntry(BaseModel):
    """Everything the crawler knows about one domain."""

    domain: str
    company: str
    source_url: str
    mode: str = "unknown"  # api | static | browser | unknown
    endpoint: Optional[str] = None  # template, may contain {page}
    method: str = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    params_template: dict[str, str] = Field(default_factory=dict)
    body_template: Optional[str] = None  # for POST endpoints
    pagination: PaginationSpec = Field(default_factory=PaginationSpec)
    item_path: str = "$.items[*]"
    mapper: MapperSpec = Field(default_factory=MapperSpec)
    expected_total: Optional[int] = None  # ratcheted QA assertion (Missed column)
    static_pager: Optional[dict[str, Any]] = None  # server-side pager, e.g. {"param": "page", "max_pages": 600}
    wire_service: Optional[str] = None  # cision | globenewswire | mfn
    rss_url: Optional[str] = None
    notes: str = ""
    health: HealthState = Field(default_factory=HealthState)

    @property
    def api_ready(self) -> bool:
        return bool(self.endpoint) and self.mode == "api"


class CrawlResult(BaseModel):
    """Outcome of one pipeline run for one domain."""

    domain: str
    company: str
    found: int = 0
    expected: Optional[int] = None
    missed: int = 0
    tier: Optional[str] = None
    error: Optional[str] = None
    tiers: dict[str, int] = Field(default_factory=dict)  # tier -> item count
    collected_at: str = Field(default_factory=utc_now_iso)
