"""SQLite HTTP response cache with per-source TTL (Pixabay >= 24h enforced; cached hits consume zero rate-limit tokens)."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from daddykaido.storage.db import StorageDB

SECRET_QUERY_PARAMS: frozenset[str] = frozenset({"key", "api_key", "apikey", "token", "access_token"})


def normalize_request_key(source: str, url: str, params: dict[str, Any] | None = None) -> tuple[str, str]:
    """Build a deterministic SHA-256 cache_key + redacted canonical URL (stripping API keys from URL/params)."""
    parts = urlsplit(url.strip())
    merged_pairs: list[tuple[str, str]] = []
    for k, v in parse_qsl(parts.query, keep_blank_values=False):
        if k.lower() not in SECRET_QUERY_PARAMS:
            merged_pairs.append((k, str(v)))
    if params:
        for k, v in params.items():
            if v is not None and k.lower() not in SECRET_QUERY_PARAMS:
                merged_pairs.append((str(k), str(v)))
    merged_pairs.sort(key=lambda pair: (pair[0], pair[1]))
    clean_query = urlencode(merged_pairs)
    redacted_url = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, clean_query, ""))
    digest = hashlib.sha256(f"{source.lower().strip()}|GET|{redacted_url}".encode("utf-8")).hexdigest()
    return digest, redacted_url


class SourceHTTPCache:
    """SQLite-backed HTTP JSON response cache enforcing >= 24h TTL on Pixabay and 24h default across sources."""

    def __init__(
        self,
        db: StorageDB,
        ttl_hours_by_source: dict[str, float] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = db
        self._ttls = {k.lower(): float(v) for k, v in (ttl_hours_by_source or {}).items()}
        self._clock = clock

    def ttl_seconds_for(self, source: str) -> float:
        """Return effective cache TTL in seconds (Pixabay is clamped to at least 24 hours per API terms)."""
        src = source.lower().strip()
        hours = self._ttls.get(src, 24.0)
        if src == "pixabay":
            hours = max(24.0, hours)
        return max(60.0, hours * 3600.0)

    def get(self, source: str, url: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Return cached JSON payload if unexpired, otherwise None (never touches network or rate limiter)."""
        cache_key, _ = normalize_request_key(source, url, params)
        now = self._clock()
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT body_json, expires_ts FROM http_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        if float(row["expires_ts"]) <= now:
            return None
        try:
            payload = json.loads(str(row["body_json"]))
            return payload if isinstance(payload, dict) else {"data": payload}
        except json.JSONDecodeError:
            return None

    def put(
        self,
        source: str,
        url: str,
        payload: dict[str, Any] | list[Any],
        params: dict[str, Any] | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> str:
        """Store a successful JSON response in SQLite without leaking secret headers or query keys."""
        cache_key, redacted_url = normalize_request_key(source, url, params)
        now = self._clock()
        expires = now + self.ttl_seconds_for(source)
        safe_headers = {
            k.lower(): str(v)
            for k, v in (headers or {}).items()
            if "auth" not in k.lower() and "cookie" not in k.lower() and "key" not in k.lower()
        }
        serialized = json.dumps(payload, ensure_ascii=False)
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO http_cache (cache_key, source, url, status_code, headers_json, body_json, fetched_ts, expires_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    status_code=excluded.status_code,
                    headers_json=excluded.headers_json,
                    body_json=excluded.body_json,
                    fetched_ts=excluded.fetched_ts,
                    expires_ts=excluded.expires_ts
                """,
                (
                    cache_key,
                    source.lower().strip(),
                    redacted_url,
                    status_code,
                    json.dumps(safe_headers),
                    serialized,
                    now,
                    expires,
                ),
            )
        return cache_key

    def purge_expired(self) -> int:
        """Delete expired cache entries and return count removed."""
        now = self._clock()
        with self._db.connection() as conn:
            cur = conn.execute("DELETE FROM http_cache WHERE expires_ts <= ?", (now,))
            return int(cur.rowcount or 0)
