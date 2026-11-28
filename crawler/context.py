"""Shared crawl context: fetcher + per-run caches handed to every adapter."""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

from .utils.http import HttpError, PoliteSession


class CrawlContext:
    """Everything an adapter needs: a polite HTTP layer (or an offline fake),
    the data directory, a per-URL HTML cache and local file overrides used by
    tests and the bundled offline demo."""

    def __init__(
        self,
        http: Optional[PoliteSession] = None,
        data_dir: Union[str, Path] = "data",
        local_overrides: Optional[dict[str, Union[str, Path]]] = None,
        use_network: bool = True,
    ) -> None:
        self.http = http or PoliteSession(data_dir=data_dir)
        self.data_dir = Path(data_dir)
        self.use_network = use_network
        self._html_cache: dict[str, str] = {}
        self.xhr_endpoints: list[dict] = []  # filled by the browser tier / probe
        overrides: dict[str, Path] = {}
        for url, value in (local_overrides or {}).items():
            overrides[url] = Path(value) if not isinstance(value, Path) else value
        self.local_overrides = overrides

    def fetch_html(self, url: str, archive: bool = True) -> str:
        """Fetch (and cache) an HTML page. Local overrides win over network."""
        if url in self._html_cache:
            return self._html_cache[url]
        if url in self.local_overrides:
            text = self.local_overrides[url].read_text(encoding="utf-8")
            self._html_cache[url] = text
            return text
        if not self.use_network:
            raise HttpError(f"network disabled and no local override for {url}")
        resp = self.http.get(url, archive=archive)
        if resp.status_code != 200:
            raise HttpError(f"HTTP {resp.status_code} for {url}")
        text = resp.text
        self._html_cache[url] = text
        return text
