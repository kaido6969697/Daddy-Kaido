"""LLM call & character budget estimator, tracker, and graceful batch-size degrader."""

from __future__ import annotations

import math
from pydantic import BaseModel


class BudgetEstimateModel(BaseModel):
    """Pre-run estimate of LLM calls and prompt characters for a voiceover planning run."""

    voiceover_duration_s: float = 0.0
    beat_count: int = 0
    section_count: int = 0
    beats_per_batch: int = 6
    understand_calls: int = 1
    style_calls: int = 1
    strategy_calls: int = 1
    shot_batch_calls: int = 1
    critic_calls: int = 1
    estimated_total_calls: int = 5
    estimated_input_chars: int = 0
    max_calls_limit: int | None = None
    degraded_batching: bool = False
    summary_line: str = ""


class CallBudgetTracker:
    """Mutable run-scoped call budget tracker supporting graceful batch-size scaling and hard --max-calls enforcement."""

    def __init__(self, max_calls: int | None = None) -> None:
        self.max_calls = max_calls if (max_calls is not None and max_calls >= 0) else None
        self.calls_used: int = 0
        self.cache_hits: int = 0
        self.chars_sent: int = 0
        self.chars_received: int = 0

    @property
    def remaining(self) -> int | None:
        """Return remaining allowed network LLM calls, or None when unlimited."""
        if self.max_calls is None:
            return None
        return max(0, self.max_calls - self.calls_used)

    def can_spend(self, count: int = 1) -> bool:
        """Return True if at least `count` LLM calls remain within budget."""
        if self.max_calls is None:
            return True
        return (self.calls_used + count) <= self.max_calls

    def record_call(self, sent_chars: int, received_chars: int) -> None:
        """Record one live LLM call against the budget."""
        self.calls_used += 1
        self.chars_sent += max(0, sent_chars)
        self.chars_received += max(0, received_chars)

    def record_cache_hit(self) -> None:
        """Record a SQLite cache hit (does not consume live call budget)."""
        self.cache_hits += 1

    def choose_beats_per_batch(self, remaining_beats: int, reserve_for_critic: int = 1) -> int:
        """Choose batch size (default 6; widens up to 18 when remaining --max-calls is tight)."""
        if remaining_beats <= 0:
            return 6
        if self.remaining is None:
            return 6
        usable = max(0, self.remaining - reserve_for_critic)
        if usable <= 0:
            return max(6, remaining_beats)
        needed_at_six = math.ceil(remaining_beats / 6.0)
        if usable >= needed_at_six:
            return 6
        # Degrade gracefully: pack more beats per call so we still cover as much as possible before fallback
        scaled = math.ceil(remaining_beats / float(usable))
        return min(18, max(6, scaled))

    def snapshot(self) -> dict[str, int | None]:
        """Return JSON-friendly usage counters."""
        return {
            "max_calls": self.max_calls,
            "calls_used": self.calls_used,
            "remaining": self.remaining,
            "cache_hits": self.cache_hits,
            "chars_sent": self.chars_sent,
            "chars_received": self.chars_received,
        }


def estimate_brain_budget(
    voiceover_duration_s: float,
    beat_count: int,
    section_count: int,
    analysis_md_chars: int,
    max_calls: int | None = None,
    include_critic: bool = True,
) -> BudgetEstimateModel:
    """Estimate LLM calls and prompt characters before running Phase 3 (5-min VO -> ~15-25 calls)."""
    understand_calls = 1 if analysis_md_chars <= 7500 else (max(1, section_count) + 1)
    style_calls = 1
    strategy_calls = 1
    beats_per_batch = 6
    degraded = False

    shot_batches = max(1, math.ceil(max(1, beat_count) / float(beats_per_batch)))
    critic_calls = 1 if include_critic else 0
    fixed_overhead = understand_calls + style_calls + strategy_calls + critic_calls

    if max_calls is not None and max_calls > 0 and (fixed_overhead + shot_batches) > max_calls:
        degraded = True
        avail_for_shots = max(1, max_calls - min(max_calls - 1, 2))
        beats_per_batch = min(18, max(6, math.ceil(max(1, beat_count) / float(avail_for_shots))))
        shot_batches = max(1, math.ceil(max(1, beat_count) / float(beats_per_batch)))
        if fixed_overhead + shot_batches > max_calls:
            critic_calls = 0

    total_est = understand_calls + style_calls + strategy_calls + shot_batches + critic_calls
    est_chars = (
        understand_calls * (min(analysis_md_chars, 7500) + 2200)
        + style_calls * 2400
        + strategy_calls * 2800
        + shot_batches * 3600
        + critic_calls * 4200
    )
    limit_note = f" (limit={max_calls})" if max_calls is not None else ""
    deg_note = " [degraded larger batches + fallback enabled]" if degraded else ""
    summary = (
        f"Brain Budget Estimate: ~{total_est} LLM calls{limit_note}, ~{est_chars:,} input chars "
        f"({beat_count} beats @ {beats_per_batch}/batch across {voiceover_duration_s:.1f}s VO){deg_note}"
    )
    return BudgetEstimateModel(
        voiceover_duration_s=round(voiceover_duration_s, 2),
        beat_count=beat_count,
        section_count=section_count,
        beats_per_batch=beats_per_batch,
        understand_calls=understand_calls,
        style_calls=style_calls,
        strategy_calls=strategy_calls,
        shot_batch_calls=shot_batches,
        critic_calls=critic_calls,
        estimated_total_calls=total_est,
        estimated_input_chars=est_chars,
        max_calls_limit=max_calls,
        degraded_batching=degraded,
        summary_line=summary,
    )
