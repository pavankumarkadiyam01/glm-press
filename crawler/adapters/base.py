"""Adapter contract shared by all pipeline tiers.

An adapter either returns a (possibly empty) list of ``PressRelease`` items,
or raises ``AdapterError`` when the tier is unusable (endpoint drifted, a
dependency is missing, robots.txt blocks the URL). Empty results are a
legitimate signal for the pipeline to escalate; ``AdapterError`` marks a
tier as broken.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from ..models import PressRelease, RegistryEntry

if TYPE_CHECKING:  # pragma: no cover
    from ..context import CrawlContext


class AdapterError(Exception):
    """The tier cannot deliver items (drift, missing dependency, blocked)."""


class Adapter(ABC):
    name: str = "base"

    @abstractmethod
    def run(self, entry: RegistryEntry, ctx: "CrawlContext") -> list[PressRelease]:
        raise NotImplementedError
