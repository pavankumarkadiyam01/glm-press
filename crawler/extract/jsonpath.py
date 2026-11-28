"""Tiny JSONPath subset used by the registry: ``$.a.b[*]``, ``$.a[0]``,
``$[*]`` and plain ``$.a.b`` paths. Keeping this in-house avoids a fragile
dependency and is fully covered by unit tests."""
from __future__ import annotations

import re
from typing import Any, Iterator, Optional

_TOKEN_RE = re.compile(r"\.([^\.\[\]]+)|\[(\*|\d+)\]")


def _tokens(path: str) -> Iterator[tuple[Optional[str], Optional[str]]]:
    p = path.strip()
    if p.startswith("$"):
        p = p[1:]
    for m in _TOKEN_RE.finditer(p):
        yield m.group(1), m.group(2)


def resolve(doc: Any, path: str) -> list[Any]:
    """Return all values in ``doc`` matching ``path`` (empty list = no match)."""
    nodes = [doc]
    for key, index in _tokens(path):
        nxt: list[Any] = []
        for node in nodes:
            if key is not None:
                if isinstance(node, dict) and key in node:
                    nxt.append(node[key])
            else:
                if isinstance(node, list):
                    if index == "*":
                        nxt.extend(node)
                    else:
                        i = int(index)
                        if i < len(node):
                            nxt.append(node[i])
        if not nxt:
            return []
        nodes = nxt
    return nodes


def first(doc: Any, path: str) -> Any:
    values = resolve(doc, path)
    return values[0] if values else None
