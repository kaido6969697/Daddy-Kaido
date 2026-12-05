"""Polite shared httpx.AsyncClient factory + cached, rate-limited JSON GET helper for Phase 4 sources."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from daddykaido import __version__
from daddykaido.errors import RateLimitError, SourceError
from daddykaido.hunt.httpcache import SourceHTTPCache
from daddykaido.hunt.ratelimit import SourceRateLimiter


def build_user_agent(contact: str = "opensource@daddykaido.local") -> str:
    """Build descriptive User-Agent header mandated by Wikimedia & polite API etiquette."""
    clean_contact = contact.strip() or "opensource@daddykaido.local"
    return f"DaddyKaido/{__version__} (contact: {clean_contact})"


def create_hunt_http_client(
    contact: str = "opensource@daddykaido.local",
    timeout_seconds: float = 25.0,
    max_connections: int = 12,
    max_keepalive: int = 6,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Create a configured httpx.AsyncClient with descriptive User-Agent, timeouts, and connection bounds."""
    headers = {
        "User-Agent": build_user_agent(contact),
        "Accept": "application/json, */*;q=0.8",
    }
    limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_keepalive)
    timeout = httpx.Timeout(timeout_seconds, connect=min(10.0, timeout_seconds))
    return httpx.AsyncClient(
        headers=headers,
        limits=limits,
        timeout=timeout,
        follow_redirects=True,
        transport=transport,
    )


class PoliteHTTPFetcher:
    """Executes GET JSON requests checking 24h SQLite cache BEFORE touching rate-limiters or network."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        limiter: SourceRateLimiter | None = None,
        cache: SourceHTTPCache | None = None,
        max_retries: int = 2,
        sleep_fn: Any = None,
    ) -> None:
        self.client = client
        self.limiter = limiter or SourceRateLimiter()
        self.cache = cache
        self.max_retries = max(0, max_retries)
        self._sleep = sleep_fn or asyncio.sleep
        self.network_calls: int = 0
        self.cache_hits: int = 0

    async def get_json(
        self,
        source: str,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        bypass_cache: bool = False,
    ) -> dict[str, Any]:
        """Fetch JSON politely: (1) check SQLite cache, (2) acquire token, (3) GET with 429/5xx retry."""
        src = source.lower().strip()
        if not bypass_cache and self.cache is not None:
            cached = self.cache.get(src, url, params)
            if cached is not None:
                self.cache_hits += 1
                return cached

        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.acquire(src)
            self.network_calls += 1
            try:
                resp = await self.client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_err = exc
                if attempt < self.max_retries:
                    await self._sleep(0.4 * (2**attempt))
                    continue
                raise SourceError(
                    f"Network error contacting '{src}': {type(exc).__name__}",
                    fix_hint=f"Check internet connectivity or run 'daddykaido sources test {src}'.",
                ) from exc

            backoff = self.limiter.record_response(src, resp.status_code, resp.headers, attempt=attempt)
            if resp.status_code == 429:
                if attempt < self.max_retries:
                    await self._sleep(max(0.05, min(backoff, 5.0)))
                    continue
                raise RateLimitError(
                    f"Source '{src}' returned HTTP 429 (rate limited).",
                    fix_hint=f"Wait {backoff:.1f}s or rely on cached library assets.",
                )
            if resp.status_code in (401, 403):
                raise SourceError(
                    f"Authentication rejected by '{src}' (HTTP {resp.status_code}).",
                    fix_hint=f"Set a valid API key via 'daddykaido sources keys add {src}'.",
                )
            if resp.status_code >= 500:
                if attempt < self.max_retries:
                    await self._sleep(0.4 * (2**attempt))
                    continue
                raise SourceError(
                    f"Source '{src}' server error (HTTP {resp.status_code}).",
                    fix_hint="Retry shortly or use alternate enabled asset sources.",
                )
            if resp.status_code >= 400:
                raise SourceError(
                    f"Source '{src}' rejected request (HTTP {resp.status_code}).",
                    fix_hint="Inspect query parameters or source status via 'daddykaido sources list'.",
                )

            try:
                payload = resp.json()
            except ValueError as exc:
                raise SourceError(
                    f"Source '{src}' returned invalid JSON payload.",
                    fix_hint=f"Verify '{src}' API endpoint health.",
                ) from exc

            normalized: dict[str, Any] = payload if isinstance(payload, dict) else {"items": payload}
            if self.cache is not None:
                self.cache.put(src, url, normalized, params=params, status_code=resp.status_code, headers=dict(resp.headers))
            return normalized

        raise SourceError(f"Exhausted retries contacting '{src}': {last_err}")
