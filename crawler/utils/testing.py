"""Offline fetcher for tests and the bundled demo.

``FakeHTTP`` implements the tiny surface of ``PoliteSession`` the adapters
use (``get``/``post`` returning an object with ``status_code``/``text``/
``headers``/``json()``), but serves responses from a local mapping instead
of the network.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Union

Content = Union[str, Path]


class FakeResponse:
    def __init__(
        self,
        text: str = "",
        status_code: int = 200,
        headers: Optional[dict] = None,
        url: str = "",
    ) -> None:
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = status_code
        self.headers = headers or {"content-type": "text/html"}
        self.url = url

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def json(self):
        return json.loads(self.text)


class FakeHTTP:
    """Map URLs to local content. Exact URL match wins, then substring.

    Values may be a ``Path`` to a file or a literal string body.
    Unmapped URLs return 404.
    """

    def __init__(self, mapping: Optional[dict[str, Content]] = None) -> None:
        self.mapping: dict[str, str] = {}
        self.hits: list[str] = []
        for url, content in (mapping or {}).items():
            self.add(url, content)

    def add(self, url: str, content: Content) -> None:
        if isinstance(content, Path):
            self.mapping[url] = content.read_text(encoding="utf-8")
        else:
            self.mapping[url] = str(content)

    def _lookup(self, url: str) -> Optional[str]:
        if url in self.mapping:
            return self.mapping[url]
        # longest substring key match
        for key in sorted(self.mapping, key=len, reverse=True):
            if key in url:
                return self.mapping[key]
        return None

    def get(self, url: str, *, archive: bool = True, **kwargs) -> FakeResponse:
        self.hits.append(url)
        body = self._lookup(url)
        if body is None:
            return FakeResponse(text="", status_code=404, url=url)
        ctype = "application/json" if url.split("?")[0].endswith(".json") else "text/html"
        if body.lstrip()[:1] in ("{", "["):
            ctype = "application/json"
        return FakeResponse(text=body, status_code=200, headers={"content-type": ctype}, url=url)

    def post(self, url: str, *, archive: bool = True, **kwargs) -> FakeResponse:
        return self.get(url, archive=archive, **kwargs)
