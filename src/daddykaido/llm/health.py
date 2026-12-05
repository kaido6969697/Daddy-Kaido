"""Provider health tracking, rolling latency/success statistics, and HTTP/LLM error classification."""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any


class ErrorCategory(str, Enum):
    """Normalized LLM failure classifications driving Baddy's failover and cooldown policies."""

    RATE_LIMIT = "RATE_LIMIT"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    AUTH = "AUTH"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    SERVER = "SERVER"
    TIMEOUT = "TIMEOUT"
    NETWORK = "NETWORK"
    BAD_RESPONSE = "BAD_RESPONSE"


@dataclass
class ClassifiedFailure:
    """Structured diagnostic produced when a provider call fails."""

    category: ErrorCategory
    message: str
    status_code: int | None = None
    retry_after_seconds: float | None = None
    fix_hint: str = "Check provider status or let Baddy switch to another provider."


def next_utc_midnight_timestamp(now_ts: float | None = None) -> float:
    """Compute POSIX timestamp of the next 00:00:00 UTC boundary."""
    current = datetime.fromtimestamp(now_ts if now_ts is not None else time.time(), tz=timezone.utc)
    tomorrow = (current + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.timestamp()


def _parse_retry_after(headers: dict[str, str] | None) -> float | None:
    if not headers:
        return None
    lowered = {k.lower(): v for k, v in headers.items()}
    raw = lowered.get("retry-after") or lowered.get("x-ratelimit-reset-requests")
    if not raw:
        return None
    cleaned = raw.strip().rstrip("s")
    try:
        val = float(cleaned)
        return max(0.05, val)
    except ValueError:
        return None


def classify_http_error(
    status_code: int,
    body_text: str = "",
    headers: dict[str, str] | None = None,
) -> ClassifiedFailure:
    """Classify an HTTP status code + body into one of the 8 canonical ErrorCategory values."""
    lower_body = body_text.lower()
    retry_after = _parse_retry_after(headers)

    if status_code in (401, 403):
        return ClassifiedFailure(
            category=ErrorCategory.AUTH,
            message=f"Authentication rejected (HTTP {status_code}).",
            status_code=status_code,
            fix_hint="Replace or re-add the API key via 'daddykaido providers add-key'.",
        )
    if status_code == 404 or ("model" in lower_body and "not found" in lower_body):
        return ClassifiedFailure(
            category=ErrorCategory.MODEL_NOT_FOUND,
            message=f"Model or endpoint not found (HTTP {status_code}).",
            status_code=status_code,
            fix_hint="Try another model on this provider or verify models_hint.",
        )
    if status_code == 402 or (
        status_code == 429
        and any(tok in lower_body for tok in ("insufficient_quota", "quota exceeded", "billing", "credit balance", "daily limit"))
    ):
        return ClassifiedFailure(
            category=ErrorCategory.QUOTA_EXHAUSTED,
            message=f"Provider quota exhausted (HTTP {status_code}).",
            status_code=status_code,
            retry_after_seconds=retry_after,
            fix_hint="Wait for quota reset at UTC midnight or add another free provider key.",
        )
    if status_code == 429:
        return ClassifiedFailure(
            category=ErrorCategory.RATE_LIMIT,
            message=f"Rate limit hit (HTTP 429).",
            status_code=429,
            retry_after_seconds=retry_after,
            fix_hint="Allow Retry-After cooldown to elapse or enable Baddy failover.",
        )
    if 500 <= status_code <= 599:
        return ClassifiedFailure(
            category=ErrorCategory.SERVER,
            message=f"Upstream provider server error (HTTP {status_code}).",
            status_code=status_code,
            retry_after_seconds=retry_after,
            fix_hint="Transient server issue; Baddy automatically routes to the next provider.",
        )
    return ClassifiedFailure(
        category=ErrorCategory.BAD_RESPONSE,
        message=f"Unexpected HTTP {status_code}: {body_text[:160]}",
        status_code=status_code,
        fix_hint="Check request payload compatibility with this provider.",
    )


def validate_response_content(text: str, require_json: bool = False) -> ClassifiedFailure | None:
    """Verify non-empty output and valid JSON when require=['json'] was requested."""
    if not text or not text.strip():
        return ClassifiedFailure(
            category=ErrorCategory.BAD_RESPONSE,
            message="Provider returned empty completion text.",
            fix_hint="Retry on another model/provider.",
        )
    if require_json:
        candidate = text.strip()
        if candidate.startswith("```"):
            lines = [ln for ln in candidate.splitlines() if not ln.strip().startswith("```")]
            candidate = "\n".join(lines).strip()
        try:
            json.loads(candidate)
        except json.JSONDecodeError as exc:
            return ClassifiedFailure(
                category=ErrorCategory.BAD_RESPONSE,
                message=f"Provider returned invalid JSON when JSON was required: {exc.msg}",
                fix_hint="Use a model supporting structured JSON output.",
            )
    return None


@dataclass
class ProviderStats:
    """Rolling per-provider telemetry and cooldown state."""

    outcomes: deque[bool] = field(default_factory=lambda: deque(maxlen=50))
    latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=50))
    last_error: str | None = None
    last_error_category: ErrorCategory | None = None
    cooldown_until: float = 0.0
    auth_disabled_key_fingerprint: str | None = None
    remaining_requests_hint: int | None = None

    @property
    def success_rate(self) -> float:
        if not self.outcomes:
            return 1.0
        return sum(1 for ok in self.outcomes if ok) / len(self.outcomes)

    @property
    def average_latency_ms(self) -> float | None:
        if not self.latencies_ms:
            return None
        return sum(self.latencies_ms) / len(self.latencies_ms)


class HealthTracker:
    """Tracks rolling health, rate-limit headers, and cooldown windows across providers."""

    def __init__(self, quota_unknown_cooldown_s: float = 3600.0) -> None:
        self._stats: dict[str, ProviderStats] = {}
        self._quota_unknown_cooldown_s = quota_unknown_cooldown_s

    def stats_for(self, provider_id: str) -> ProviderStats:
        return self._stats.setdefault(provider_id, ProviderStats())

    def record_success(
        self,
        provider_id: str,
        latency_ms: float,
        headers: dict[str, str] | None = None,
    ) -> None:
        st = self.stats_for(provider_id)
        st.outcomes.append(True)
        st.latencies_ms.append(max(0.0, latency_ms))
        st.cooldown_until = 0.0
        st.auth_disabled_key_fingerprint = None
        self.observe_headers(provider_id, headers)

    def observe_headers(self, provider_id: str, headers: dict[str, str] | None) -> int | None:
        """Read x-ratelimit-remaining* headers so Baddy can proactively switch when <= 1."""
        if not headers:
            return None
        st = self.stats_for(provider_id)
        lowered = {k.lower(): v for k, v in headers.items()}
        for header_name in (
            "x-ratelimit-remaining",
            "x-ratelimit-remaining-requests",
            "ratelimit-remaining",
        ):
            if header_name in lowered:
                try:
                    rem = int(float(lowered[header_name].strip()))
                    st.remaining_requests_hint = rem
                    return rem
                except ValueError:
                    pass
        return st.remaining_requests_hint

    def record_failure(
        self,
        provider_id: str,
        failure: ClassifiedFailure,
        key_fingerprint: str = "",
        now_ts: float | None = None,
    ) -> float:
        """Record failure, compute cooldown_until timestamp, and return cooldown duration in seconds."""
        now = now_ts if now_ts is not None else time.time()
        st = self.stats_for(provider_id)
        st.outcomes.append(False)
        st.last_error = failure.message
        st.last_error_category = failure.category

        cooldown_s = 0.0
        if failure.category == ErrorCategory.AUTH:
            st.auth_disabled_key_fingerprint = key_fingerprint or "__nokey__"
        elif failure.category == ErrorCategory.RATE_LIMIT:
            cooldown_s = failure.retry_after_seconds if failure.retry_after_seconds is not None else 15.0
            st.cooldown_until = max(st.cooldown_until, now + cooldown_s)
        elif failure.category == ErrorCategory.QUOTA_EXHAUSTED:
            if failure.retry_after_seconds is not None:
                cooldown_s = failure.retry_after_seconds
                st.cooldown_until = max(st.cooldown_until, now + cooldown_s)
            else:
                midnight = next_utc_midnight_timestamp(now)
                cooldown_s = min(midnight - now, self._quota_unknown_cooldown_s) if midnight <= now else (midnight - now)
                st.cooldown_until = max(st.cooldown_until, now + cooldown_s)
        elif failure.category in (ErrorCategory.SERVER, ErrorCategory.TIMEOUT, ErrorCategory.NETWORK):
            cooldown_s = failure.retry_after_seconds if failure.retry_after_seconds is not None else 5.0
            st.cooldown_until = max(st.cooldown_until, now + cooldown_s)
        elif failure.category == ErrorCategory.BAD_RESPONSE:
            cooldown_s = 2.0
            st.cooldown_until = max(st.cooldown_until, now + cooldown_s)
        return cooldown_s

    def is_available(self, provider_id: str, key_fingerprint: str = "", now_ts: float | None = None) -> bool:
        """Return True if provider is neither auth-disabled for this key nor in active cooldown."""
        now = now_ts if now_ts is not None else time.time()
        st = self.stats_for(provider_id)
        if st.auth_disabled_key_fingerprint and st.auth_disabled_key_fingerprint == (key_fingerprint or "__nokey__"):
            return False
        return now >= st.cooldown_until

    def should_proactively_skip(self, provider_id: str) -> bool:
        """Return True when x-ratelimit-remaining was observed at <= 1."""
        st = self.stats_for(provider_id)
        return st.remaining_requests_hint is not None and st.remaining_requests_hint <= 1

    def snapshot(self, provider_id: str, now_ts: float | None = None) -> dict[str, Any]:
        now = now_ts if now_ts is not None else time.time()
        st = self.stats_for(provider_id)
        cooling = max(0.0, st.cooldown_until - now)
        return {
            "success_rate": round(st.success_rate, 3),
            "avg_latency_ms": round(st.average_latency_ms, 1) if st.average_latency_ms is not None else None,
            "last_error": st.last_error,
            "last_error_category": st.last_error_category.value if st.last_error_category else None,
            "cooldown_remaining_s": round(cooling, 2),
            "auth_disabled": bool(st.auth_disabled_key_fingerprint),
            "remaining_requests_hint": st.remaining_requests_hint,
        }
