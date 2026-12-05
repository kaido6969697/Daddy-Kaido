"""Built-in source plugin wrapper for NasaSource."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.sources.nasa import NasaSource


def create_source(**kwargs: Any) -> NasaSource:
    """Create a NasaSource instance."""
    return NasaSource(**kwargs)
