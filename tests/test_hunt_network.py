"""Optional live network smoke tests for Phase 4 sources (marked `network` and skipped by default)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from daddykaido.hunt.http import PoliteHTTPFetcher, create_hunt_http_client
from daddykaido.hunt.httpcache import SourceHTTPCache
from daddykaido.hunt.models import SourceLimitSettings
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.ratelimit import SourceRateLimiter
from daddykaido.hunt.sources import NasaSource, WikimediaSource
from daddykaido.storage.db import StorageDB


@pytest.mark.network
def test_live_nasa_and_wikimedia_search_smoke(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "net.sqlite")
    limits = {
        "nasa": SourceLimitSettings(requests_per_window=5, window_seconds=60.0),
        "wikimedia": SourceLimitSettings(requests_per_window=5, window_seconds=60.0),
    }

    async def _run() -> None:
        async with create_hunt_http_client(contact="network-test@daddykaido.local") as client:
            fetcher = PoliteHTTPFetcher(client=client, limiter=SourceRateLimiter(limits, db=db), cache=SourceHTTPCache(db))
            nasa = NasaSource(fetcher=fetcher, policy=LicensePolicy("strict"))
            wiki = WikimediaSource(fetcher=fetcher, policy=LicensePolicy("strict"))
            n_res = await nasa.search("apollo moon", kind="image", per_page=3)
            w_res = await wiki.search("Colosseum", kind="image", per_page=3)
            assert len(n_res) >= 1
            assert len(w_res) >= 1

    asyncio.run(_run())
