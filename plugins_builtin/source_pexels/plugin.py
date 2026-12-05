"""Built-in source plugin wrapper for PexelsSource."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.sources.pexels import PexelsSource


def create_source(**kwargs: Any) -> PexelsSource:
    """Create a PexelsSource instance."""
    return PexelsSource(**kwargs)
