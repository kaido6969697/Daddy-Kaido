"""Built-in source plugin wrapper for WikimediaSource."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.sources.wikimedia import WikimediaSource


def create_source(**kwargs: Any) -> WikimediaSource:
    """Create a WikimediaSource instance."""
    return WikimediaSource(**kwargs)
