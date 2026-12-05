"""Built-in source plugin wrapper for OpenverseSource."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.sources.openverse import OpenverseSource


def create_source(**kwargs: Any) -> OpenverseSource:
    """Create a OpenverseSource instance."""
    return OpenverseSource(**kwargs)
