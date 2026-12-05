"""Built-in source plugin wrapper for PixabaySource."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.sources.pixabay import PixabaySource


def create_source(**kwargs: Any) -> PixabaySource:
    """Create a PixabaySource instance."""
    return PixabaySource(**kwargs)
