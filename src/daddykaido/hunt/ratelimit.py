"""Async per-source token-bucket rate limiter with header awareness, 429 Retry-After backoff, and SQLite monthly quota persistence."""

from __future__ import annotations

import asyncio
import random
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable, Mapping

from daddykaido.errors import RateLimitError
from daddykaido.hunt.models import SourceLimitSettings, default_source_limits
from daddykaido.storage.db import StorageDB

ClockFn = Callable[[], float]
SleepFn = Callable[[float], Awaitable[None]]


def _month_key_from_ts(ts: float) -> str:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return f"{dt.year:04d}-{dt.month:02d}"


class TokenBucket:
    """Single-source token bucket + server header cooldown state."""

    def __init__(self, settings: SourceLimitSettings, now_ts: float) -> None:
        self.capacity = float(max(1, settings.requests_per_window))
        self.refill_per_sec = self.capacity / max(0.001, settings.window_seconds)
        self.tokens = self.capacity
        self.last_refill_ts = now_ts
        self.cooldown_until_ts = 0.0
        self.monthly_limit: int | None = settings.monthly_quota
        self.monthly_remaining: int | None = settings.monthly_quota
        self.month_key: str = _month_key_from_ts(now_ts)

    def refill(self, now_ts: float) -> None:
        elapsed = max(0.0, now_ts - self.last_refill_ts)
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_sec)
            self.last_refill_ts = now_ts
        curr_month = _month_key_from_ts(now_ts)
        if curr_month != self.month_key:
            self.month_key = curr_month
            self.monthly_remaining = self.monthly_limit


class SourceRateLimiter:
    """Polite async rate limiter per source with injectable clock/sleep, X-RateLimit parsing, and SQLite quota tracking."""

    def __init__(
        self,
        limits: dict[str, SourceLimitSettings] | None = None,
        db: StorageDB | None = None,
        clock: ClockFn = time.time,
        sleep_fn: SleepFn = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._limits = dict(default_source_limits())
        if limits:
            self._limits.update(limits)
        self._db = db
        self._clock = clock
        self._sleep = sleep_fn
        self._rng = rng or random.Random(42)
        self._buckets: dict[str, TokenBucket] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._load_persisted_quotas()

    def _load_persisted_quotas(self) -> None:
        if self._db is None:
            return
        now = self._clock()
        curr_month = _month_key_from_ts(now)
        with self._db.connection() as conn:
            rows = conn.execute("SELECT * FROM source_quotas").fetchall()
        for row in rows:
            src = str(row["source"])
            bucket = self._bucket_for(src)
            if str(row["month_key"]) == curr_month and row["monthly_remaining"] is not None:
                bucket.monthly_remaining = int(row["monthly_remaining"])
            if row["monthly_limit"] is not None:
                bucket.monthly_limit = int(row["monthly_limit"])
            reset_ts = float(row["window_reset_ts"] or 0.0)
            if reset_ts > now and row["window_remaining"] is not None and int(row["window_remaining"]) <= 0:
                bucket.cooldown_until_ts = max(bucket.cooldown_until_ts, reset_ts)

    def _persist_quota(self, source: str, bucket: TokenBucket, window_remaining: int | None = None) -> None:
        if self._db is None:
            return
        now = self._clock()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO source_quotas (source, month_key, monthly_limit, monthly_remaining, window_remaining, window_reset_ts, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    month_key=excluded.month_key,
                    monthly_limit=excluded.monthly_limit,
                    monthly_remaining=excluded.monthly_remaining,
                    window_remaining=COALESCE(excluded.window_remaining, source_quotas.window_remaining),
                    window_reset_ts=excluded.window_reset_ts,
                    updated_ts=excluded.updated_ts
                """,
                (
                    source,
                    bucket.month_key,
                    bucket.monthly_limit,
                    bucket.monthly_remaining,
                    window_remaining,
                    bucket.cooldown_until_ts,
                    now,
                ),
            )

    def _bucket_for(self, source: str) -> TokenBucket:
        src = source.lower().strip()
        if src not in self._buckets:
            cfg = self._limits.get(src) or SourceLimitSettings()
            self._buckets[src] = TokenBucket(cfg, self._clock())
        return self._buckets[src]

    def _lock_for(self, source: str) -> asyncio.Lock:
        src = source.lower().strip()
        if src not in self._locks:
            self._locks[src] = asyncio.Lock()
        return self._locks[src]

    async def acquire(self, source: str) -> None:
        """Wait politely until 1 request token is available and monthly quota is non-zero."""
        src = source.lower().strip()
        async with self._lock_for(src):
            while True:
                now = self._clock()
                bucket = self._bucket_for(src)
                bucket.refill(now)
                if bucket.monthly_remaining is not None and bucket.monthly_remaining <= 0:
                    raise RateLimitError(
                        f"Monthly API quota exhausted for '{src}' (0 remaining in {bucket.month_key}).",
                        fix_hint=f"Wait for monthly reset or disable '{src}' in config / 'daddykaido hub'.",
                    )
                if bucket.cooldown_until_ts > now:
                    wait_s = bucket.cooldown_until_ts - now
                    await self._sleep(wait_s)
                    continue
                if bucket.tokens >= 1.0:
                    bucket.tokens -= 1.0
                    if bucket.monthly_remaining is not None:
                        bucket.monthly_remaining = max(0, bucket.monthly_remaining - 1)
                    self._persist_quota(src, bucket)
                    return
                needed = (1.0 - bucket.tokens) / bucket.refill_per_sec
                await self._sleep(max(0.01, needed))

    def record_response(self, source: str, status_code: int, headers: Mapping[str, str], attempt: int = 0) -> float:
        """Inspect HTTP status + X-RateLimit / Retry-After headers; return required backoff seconds (0 if OK)."""
        src = source.lower().strip()
        bucket = self._bucket_for(src)
        now = self._clock()
        lower_hdrs = {k.lower(): v for k, v in headers.items()}

        # Pexels monthly headers: X-Ratelimit-Limit / X-Ratelimit-Remaining / X-Ratelimit-Reset
        # Pixabay window headers: X-RateLimit-Limit / X-RateLimit-Remaining / X-RateLimit-Reset
        rem_raw = lower_hdrs.get("x-ratelimit-remaining")
        lim_raw = lower_hdrs.get("x-ratelimit-limit")
        reset_raw = lower_hdrs.get("x-ratelimit-reset")

        win_rem: int | None = None
        if rem_raw is not None and rem_raw.strip().isdigit():
            rem_val = int(rem_raw.strip())
            if src == "pexels" or (lim_raw and lim_raw.strip().isdigit() and int(lim_raw.strip()) >= 5000):
                bucket.monthly_remaining = rem_val
                if lim_raw and lim_raw.strip().isdigit():
                    bucket.monthly_limit = int(lim_raw.strip())
            else:
                win_rem = rem_val
                bucket.tokens = float(min(bucket.capacity, rem_val))

        backoff_s = 0.0
        if status_code == 429 or win_rem == 0:
            retry_after = lower_hdrs.get("retry-after")
            if retry_after and retry_after.strip().replace(".", "", 1).isdigit():
                backoff_s = float(retry_after.strip())
            elif reset_raw and reset_raw.strip().replace(".", "", 1).isdigit():
                r_val = float(reset_raw.strip())
                # Some APIs send epoch timestamp (Pexels), others send delta seconds (Pixabay)
                backoff_s = max(1.0, (r_val - now) if r_val > 1_000_000_000 else r_val)
            elif status_code == 429:
                exp = min(60.0, (2.0 ** max(0, attempt)))
                jitter = self._rng.uniform(0.05, 0.35) * exp
                backoff_s = round(exp + jitter, 3)

            if backoff_s > 0:
                bucket.cooldown_until_ts = max(bucket.cooldown_until_ts, now + backoff_s)

        self._persist_quota(src, bucket, window_remaining=win_rem)
        return backoff_s

    def quota_snapshot(self, source: str) -> dict[str, int | float | str | None]:
        """Return current token & monthly quota status for UI / CLI inspection."""
        src = source.lower().strip()
        bucket = self._bucket_for(src)
        now = self._clock()
        bucket.refill(now)
        used = (bucket.monthly_limit - bucket.monthly_remaining) if (bucket.monthly_limit is not None and bucket.monthly_remaining is not None) else None
        return {
            "source": src,
            "month_key": bucket.month_key,
            "monthly_limit": bucket.monthly_limit,
            "monthly_remaining": bucket.monthly_remaining,
            "monthly_used": used,
            "window_tokens": round(bucket.tokens, 2),
            "cooldown_remaining_s": round(max(0.0, bucket.cooldown_until_ts - now), 2),
        }
