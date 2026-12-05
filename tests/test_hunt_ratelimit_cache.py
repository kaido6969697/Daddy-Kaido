"""Tests for Phase 4 SourceRateLimiter, SourceHTTPCache (>=24h Pixabay rule, 0 tokens on hit), and PoliteHTTPFetcher."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from daddykaido.errors import RateLimitError
from daddykaido.hunt.http import PoliteHTTPFetcher, build_user_agent, create_hunt_http_client
from daddykaido.hunt.httpcache import SourceHTTPCache, normalize_request_key
from daddykaido.hunt.models import SourceLimitSettings
from daddykaido.hunt.ratelimit import SourceRateLimiter
from daddykaido.storage.db import StorageDB


class FakeClock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.slept.append(delay)
        self.now += max(0.0, delay)


def test_token_bucket_rate_limiter_waits_when_exhausted(tmp_path: Path) -> None:
    clock = FakeClock()
    db = StorageDB(tmp_path / "dk.sqlite")
    limiter = SourceRateLimiter(
        limits={"pixabay": SourceLimitSettings(requests_per_window=2, window_seconds=60.0)},
        db=db,
        clock=clock,
        sleep_fn=clock.sleep,
    )

    async def _exercise() -> None:
        await limiter.acquire("pixabay")
        await limiter.acquire("pixabay")
        assert len(clock.slept) == 0
        await limiter.acquire("pixabay")
        assert len(clock.slept) == 1
        assert clock.slept[0] >= 29.9

    asyncio.run(_exercise())


def test_monthly_quota_persists_in_sqlite_and_blocks_at_cap(tmp_path: Path) -> None:
    clock = FakeClock()
    db = StorageDB(tmp_path / "dk.sqlite")
    limits = {"pexels": SourceLimitSettings(requests_per_window=200, window_seconds=3600.0, monthly_quota=3)}

    limiter1 = SourceRateLimiter(limits=limits, db=db, clock=clock, sleep_fn=clock.sleep)
    asyncio.run(limiter1.acquire("pexels"))
    asyncio.run(limiter1.acquire("pexels"))

    # Simulate process restart with new SourceRateLimiter reading SQLite
    limiter2 = SourceRateLimiter(limits=limits, db=db, clock=clock, sleep_fn=clock.sleep)
    asyncio.run(limiter2.acquire("pexels"))
    snap = limiter2.quota_snapshot("pexels")
    assert snap["monthly_used"] == 3
    assert snap["monthly_remaining"] == 0

    with pytest.raises(RateLimitError):
        asyncio.run(limiter2.acquire("pexels"))


def test_rate_limiter_respects_upstream_headers_and_429_backoff(tmp_path: Path) -> None:
    clock = FakeClock(now=1_700_001_000.0)
    limiter = SourceRateLimiter(
        limits={"pixabay": SourceLimitSettings(requests_per_window=100, window_seconds=60.0)},
        clock=clock,
        sleep_fn=clock.sleep,
    )
    backoff = limiter.record_response(
        "pixabay",
        status_code=200,
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "45"},
    )
    assert backoff == pytest.approx(45.0)
    snap = limiter.quota_snapshot("pixabay")
    assert snap["cooldown_remaining_s"] == pytest.approx(45.0)

    d0 = limiter.record_response("pixabay", status_code=429, headers={"Retry-After": "12"}, attempt=0)
    assert d0 >= 12.0
    d1 = limiter.record_response("pixabay", status_code=429, headers={}, attempt=2)
    assert d1 >= 4.0


def test_http_cache_enforces_pixabay_24h_minimum_and_strips_api_keys(tmp_path: Path) -> None:
    clock = FakeClock(now=50_000.0)
    db = StorageDB(tmp_path / "dk.sqlite")
    # Attempt to configure Pixabay TTL to 1 hour -> must clamp to >= 24h!
    cache = SourceHTTPCache(db, ttl_hours_by_source={"pixabay": 1.0, "nasa": 2.0}, clock=clock)
    assert cache.ttl_seconds_for("pixabay") == 24.0 * 3600.0
    assert cache.ttl_seconds_for("nasa") == 2.0 * 3600.0

    # Key normalization strips secret api_key so keys never leak into cache keys
    k1, r1 = normalize_request_key("pixabay", "https://pixabay.com/api/", {"key": "SECRET_A", "q": "gold", "per_page": 10})
    k2, r2 = normalize_request_key("pixabay", "https://pixabay.com/api/", {"per_page": 10, "q": "gold", "key": "SECRET_B"})
    assert k1 == k2 and r1 == r2
    assert "SECRET" not in r1

    cache.put("pixabay", "https://pixabay.com/api/", {"hits": [1, 2]}, params={"key": "SECRET_A", "q": "gold"})
    clock.now += 23.5 * 3600.0
    assert cache.get("pixabay", "https://pixabay.com/api/", {"key": "SECRET_B", "q": "gold"}) == {"hits": [1, 2]}
    clock.now += 1.0 * 3600.0
    assert cache.get("pixabay", "https://pixabay.com/api/", {"key": "SECRET_B", "q": "gold"}) is None


def test_polite_fetcher_sends_user_agent_caches_hits_with_zero_tokens_and_retries_429(tmp_path: Path) -> None:
    clock = FakeClock(now=10_000.0)
    db = StorageDB(tmp_path / "dk.sqlite")
    cache = SourceHTTPCache(db, clock=clock)
    limiter = SourceRateLimiter(
        limits={"pexels": SourceLimitSettings(requests_per_window=10, window_seconds=3600.0, monthly_quota=100)},
        db=db,
        clock=clock,
        sleep_fn=clock.sleep,
    )

    seen_uas: list[str] = []
    call_counter = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_uas.append(request.headers.get("User-Agent", ""))
        call_counter["n"] += 1
        if call_counter["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, json={"error": "rate limited"})
        return httpx.Response(200, headers={"X-Ratelimit-Remaining": "198"}, json={"videos": [{"id": 1}]})

    async def _run() -> None:
        transport = httpx.MockTransport(_handler)
        async with create_hunt_http_client(contact="ops@example.org", transport=transport) as client:
            fetcher = PoliteHTTPFetcher(client=client, limiter=limiter, cache=cache, sleep_fn=clock.sleep)
            data1 = await fetcher.get_json("pexels", "https://api.pexels.com/v1/videos/search", params={"query": "gold"})
            assert data1 == {"videos": [{"id": 1}]}
            assert call_counter["n"] == 2  # initial 429 + 1 retry
            used_after_miss = limiter.quota_snapshot("pexels")["monthly_used"]

            # Second identical call hits SQLite cache -> ZERO network calls & ZERO rate-limit tokens consumed
            data2 = await fetcher.get_json("pexels", "https://api.pexels.com/v1/videos/search", params={"query": "gold"})
            assert data2 == data1
            assert call_counter["n"] == 2
            assert fetcher.cache_hits == 1
            assert limiter.quota_snapshot("pexels")["monthly_used"] == used_after_miss

    asyncio.run(_run())
    assert seen_uas and seen_uas[0] == build_user_agent("ops@example.org")
    assert f"DaddyKaido/{__import__('daddykaido').__version__} (contact: ops@example.org)" == seen_uas[0]
