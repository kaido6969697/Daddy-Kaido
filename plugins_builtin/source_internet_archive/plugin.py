"""Built-in source plugin wrapper for InternetArchiveSource."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.sources.internet_archive import InternetArchiveSource


def create_source(**kwargs: Any) -> InternetArchiveSource:
    """Create an InternetArchiveSource instance."""
    return InternetArchiveSource(**kwargs)
