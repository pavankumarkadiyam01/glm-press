"""Tier 0 - harvest embedded JSON (``__NEXT_DATA__``, ``window.__*``,
``<script type="application/json">``, JSON-LD) without any browser.

``find_item_arrays`` implements the design doc's heuristic: a JSON array of
dicts whose keys cover at least 2 of the 3 categories (title-ish, date-ish,
url-ish) is treated as a press-release list.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterator, Optional

from bs4 import BeautifulSoup

from ..models import MapperSpec, PressRelease
from ..utils.normalize import clean_text, normalize_date, normalize_url

_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I
)
_APP_JSON_RE = re.compile(
    r'<script[^>]+type="application/json"[^>]*>(.*?)</script>', re.S | re.I
)
_LD_JSON_RE = re.compile(
    r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I
)
_WINDOW_ASSIGN_RE = re.compile(r"window\.([A-Za-z0-9_.$]+)\s*=\s*([\{\[])")

TITLE_HINTS = ("title", "name", "heading", "rubrik", "subject")
DATE_HINTS = ("date", "published", "publishdate", "pubdate", "datetime",
              "created", "modified")
URL_HINTS = ("url", "link", "href", "permalink")
BODY_HINTS = ("body", "content", "excerpt", "summary", "preamble", "ingress",
              "description", "text")

_SUBKEYS = ("rendered", "value", "text", "label", "en", "sv")


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _pick(d: dict, hints: tuple) -> Optional[str]:
    """First matching (possibly one level nested) string value in ``d``.

    Hint matching is substring-on-normalized-key (per the design sketch):
    ``publishDate`` -> contains ``date``, ``date_gmt`` -> contains ``date``.
    """
    for key, value in d.items():
        nk = _norm_key(key)
        if not any(h in nk for h in hints):
            continue
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            for sub in _SUBKEYS:
                if isinstance(value.get(sub), str) and value[sub].strip():
                    return value[sub].strip()
        if isinstance(value, (int, float)):
            return str(value)
    return None


def _balanced(text: str, start: int) -> Optional[str]:
    """Extract the balanced JSON object/array starting at ``text[start]``."""
    if start >= len(text) or text[start] not in "{[":
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c in "{[":
                depth += 1
            elif c in "}]":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
    return None


def extract_json_candidates(html: str) -> list[Any]:
    """All parseable JSON blobs embedded in an HTML page (deduplicated)."""
    docs: list[Any] = []
    seen: set[str] = set()
    for rx in (_NEXT_DATA_RE, _APP_JSON_RE, _LD_JSON_RE, None):
        if rx is None:  # window.__* assignments
            for m in _WINDOW_ASSIGN_RE.finditer(html):
                fragment = _balanced(html, m.end(2) - 1)
                if fragment:
                    try:
                        docs.append(json.loads(fragment))
                    except (ValueError, TypeError):
                        pass
            continue
        for m in rx.finditer(html):
            try:
                docs.append(json.loads(m.group(1)))
            except (ValueError, TypeError):
                pass
    out: list[Any] = []
    for doc in docs:
        try:
            key = json.dumps(doc, sort_keys=True, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            key = str(doc)
        if key in seen:  # e.g. the same script matched by two regexes
            continue
        seen.add(key)
        out.append(doc)
    return out


def _looks_like_items(arr: list) -> bool:
    if len(arr) < 2 or not all(isinstance(x, dict) for x in arr[:5]):
        return False
    keys = {k.lower() for d in arr[:5] for k in d}
    has_title = any(any(h in k for h in TITLE_HINTS) for k in keys)
    has_date = any(any(h in k for h in DATE_HINTS) for k in keys)
    has_url = any(any(h in k for h in URL_HINTS) for k in keys)
    return int(has_title) + int(has_date) + int(has_url) >= 2


def find_item_arrays(node: Any) -> Iterator[list]:
    """Yield every array inside ``node`` that looks like a release list."""
    if isinstance(node, list):
        if _looks_like_items(node):
            yield node
        for value in node:
            yield from find_item_arrays(value)
    elif isinstance(node, dict):
        for value in node.values():
            yield from find_item_arrays(value)


def find_item_arrays_with_path(node: Any, path: str = "$") -> Iterator[tuple[str, list]]:
    """Same as ``find_item_arrays`` but also returns the JSONPath to the array
    (needed when the probe writes an ``item_path`` into the registry)."""
    if isinstance(node, list):
        if _looks_like_items(node):
            yield (path + "[*]" if path != "$" else "$[*]", node)
        for value in node:
            yield from find_item_arrays_with_path(value, path + "[*]")
    elif isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}" if path != "$" else f"$.{key}"
            yield from find_item_arrays_with_path(value, child)


def strip_html(text: str) -> str:
    return clean_text(BeautifulSoup(text, "html.parser").get_text(" ", strip=True))


def map_item_array(
    arr: list, company: str, domain: str, base_url: str = "", tier: str = "embedded"
) -> list[PressRelease]:
    """Guess-map an array of dicts to PressRelease items."""
    out: list[PressRelease] = []
    for d in arr:
        if not isinstance(d, dict):
            continue
        title = _pick(d, TITLE_HINTS)
        if not title or len(title) < 8:
            continue
        url = _pick(d, URL_HINTS)
        url = normalize_url(url, base_url) if url else ""
        date = _pick(d, DATE_HINTS)
        body = _pick(d, BODY_HINTS)
        out.append(
            PressRelease(
                company=company,
                domain=domain,
                title=clean_text(title),
                url=url,
                published_at=normalize_date(date) if date else None,
                body=strip_html(body) if body else None,
                source_tier=tier,
            )
        )
    return out


def guess_mapper(arr: list) -> MapperSpec:
    """Build an explicit registry mapper from the array's first good item."""
    d = next((x for x in arr if isinstance(x, dict)), {})

    def find(hints: tuple) -> Optional[str]:
        for key, value in d.items():
            nk = _norm_key(key)
            if not any(h in nk for h in hints):
                continue
            if isinstance(value, str) and value.strip():
                return f"$.{key}"
            if isinstance(value, dict):
                for sub in _SUBKEYS:
                    if isinstance(value.get(sub), str):
                        return f"$.{key}.{sub}"
        return None

    return MapperSpec(
        title=find(TITLE_HINTS) or "$.title",
        url=find(URL_HINTS),
        date=find(DATE_HINTS),
        body=find(BODY_HINTS),
    )


def harvest_items(
    html: str, company: str, domain: str, base_url: str = ""
) -> list[PressRelease]:
    """Best embedded-JSON item array on the page (longest wins)."""
    best: list[PressRelease] = []
    for doc in extract_json_candidates(html):
        for arr in find_item_arrays(doc):
            items = map_item_array(arr, company, domain, base_url)
            if len(items) > len(best):
                best = items
    return best
