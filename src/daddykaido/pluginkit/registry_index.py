"""Static registry index format for plugin search/install."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Registry JSON schema: {"plugins": [{"name":..., "type":..., "version":..., "description":..., "url":...}]}


def load_index(path_or_url: str | Path) -> dict[str, Any]:
    s = str(path_or_url)
    if s.startswith("http://") or s.startswith("https://"):
        import httpx
        r = httpx.get(s, timeout=15.0)
        r.raise_for_status()
        return r.json()
    p = Path(s)
    return json.loads(p.read_text(encoding="utf-8"))


def search_index(index: dict[str, Any], query: str) -> list[dict[str, Any]]:
    q = query.lower()
    out = []
    for pl in index.get("plugins", []):
        if q in str(pl.get("name","")).lower() or q in str(pl.get("description","")).lower():
            out.append(pl)
    return out


def default_index_path() -> str | None:
    # default none per spec (configurable index URL)
    return None
