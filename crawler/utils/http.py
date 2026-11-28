"""Polite HTTP layer.

Every network fetch in the crawler goes through ``PoliteSession``:

- per-domain rate limiting (default 1 request / 2.5 s)
- retries with backoff on 5xx / 429 / network errors
- robots.txt respected (fetched once per domain, cached)
- every response archived to ``data/raw/<domain>/`` so parser bugs never
  require re-crawling (see ``_archive``).
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import requests
import urllib.robotparser as robotparser

USER_AGENT = "PressCrawler/1.0 (internal IR monitoring; robots.txt respected)"


class HttpError(RuntimeError):
    """A fetch could not be completed (network, status, or robots policy)."""


class PoliteSession:
    def __init__(
        self,
        data_dir: str | Path = "data",
        min_interval: float = 2.5,
        timeout: float = 30.0,
        retries: int = 2,
        archive: bool = True,
        check_robots: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.archive = archive
        self.check_robots = check_robots
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Accept-Language": "en,sv;q=0.8"}
        )
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, Optional[robotparser.RobotFileParser]] = {}

    # -- public ------------------------------------------------------------
    def get(self, url: str, *, archive: bool = True, **kwargs) -> requests.Response:
        return self._request("GET", url, archive=archive, **kwargs)

    def post(self, url: str, *, archive: bool = True, **kwargs) -> requests.Response:
        return self._request("POST", url, archive=archive, **kwargs)

    # -- internals -----------------------------------------------------------
    @staticmethod
    def _domain(url: str) -> str:
        return urlparse(url).netloc.lower()

    def _throttle(self, domain: str) -> None:
        now = time.monotonic()
        last = self._last_hit.get(domain)
        if last is not None:
            wait = self.min_interval - (now - last)
            if wait > 0:
                time.sleep(wait)
        self._last_hit[domain] = time.monotonic()

    def _robots_ok(self, url: str) -> bool:
        if not self.check_robots:
            return True
        domain = self._domain(url)
        if domain not in self._robots:
            rp: Optional[robotparser.RobotFileParser] = None
            try:
                resp = self.session.get(
                    f"https://{domain}/robots.txt", timeout=self.timeout
                )
                if resp.status_code == 200:
                    rp = robotparser.RobotFileParser()
                    rp.parse(resp.text.splitlines())
            except requests.RequestException:
                rp = None  # unreachable robots.txt -> treat as allow
            self._robots[domain] = rp
        rp = self._robots[domain]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def _request(self, method: str, url: str, *, archive: bool, **kwargs) -> requests.Response:
        if not self._robots_ok(url):
            raise HttpError(f"robots.txt disallows {url}")
        domain = self._domain(url)
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            self._throttle(domain)
            try:
                resp = self.session.request(method, url, timeout=self.timeout, **kwargs)
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_exc = HttpError(f"HTTP {resp.status_code} for {url}")
                    if attempt < self.retries:
                        time.sleep(2.0 * (attempt + 1))
                        continue
                    raise last_exc
                if archive and self.archive:
                    self._archive(domain, url, resp)
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.retries:
                    time.sleep(2.0 * (attempt + 1))
                    continue
        raise HttpError(f"{method} failed for {url}: {last_exc}")

    def _archive(self, domain: str, url: str, resp: requests.Response) -> None:
        if resp.status_code != 200 or not resp.content:
            return
        ctype = resp.headers.get("content-type", "")
        ext = "json" if "json" in ctype else "html"
        sha8 = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        folder = self.data_dir / "raw" / domain
        folder.mkdir(parents=True, exist_ok=True)
        name = folder / f"{ts}-{sha8}.{ext}"
        name.write_bytes(resp.content)
        with (folder / "index.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {"ts": ts, "url": url, "status": resp.status_code, "file": name.name}
                )
                + "\n"
            )
