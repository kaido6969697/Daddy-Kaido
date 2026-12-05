"""Budget estimator and strict runtime enforcer for Phase 6 QA iterations, LLM calls, vision images, and wall-clock time."""

from __future__ import annotations

import math
import time
from typing import Callable

from pydantic import BaseModel, Field

from daddykaido.qa.config_models import QAConfig


class QABudgetEstimate(BaseModel):
    """Pre-flight estimate printed before starting `qa run`."""

    shot_count: int
    vision_enabled: bool
    grid_tiles_per_call: int
    estimated_calls_per_iter: int
    estimated_images_per_iter: int
    max_iters: int
    max_calls: int
    max_images: int
    max_minutes: float
    summary: str


class QABudgetTracker:
    """Enforces hard ceilings on iterations, LLM calls, vision images, and wall-clock minutes (never infinite-loops)."""

    def __init__(
        self,
        max_iters: int = 3,
        max_calls: int = 40,
        max_minutes: float = 20.0,
        max_images: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_iters = max(1, int(max_iters))
        self.max_calls = max(0, int(max_calls))
        self.max_minutes = max(0.01, float(max_minutes))
        self.max_images = max(0, int(max_images))
        self._clock = clock or time.monotonic
        self._started_ts = self._clock()
        self.iters_used: int = 0
        self.calls_used: int = 0
        self.images_used: int = 0
        self._iter_calls: int = 0
        self._iter_images: int = 0

    @classmethod
    def from_qa_config(
        cls,
        cfg: QAConfig,
        max_iters: int | None = None,
        max_calls: int | None = None,
        max_minutes: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> QABudgetTracker:
        return cls(
            max_iters=cfg.max_iters if max_iters is None else max_iters,
            max_calls=cfg.max_calls if max_calls is None else max_calls,
            max_minutes=cfg.max_minutes if max_minutes is None else max_minutes,
            max_images=cfg.max_images_per_run,
            clock=clock,
        )

    def estimate_run(self, shot_count: int, vision_enabled: bool, grid_tiles: int = 6) -> QABudgetEstimate:
        """Compute and format a clear pre-flight cost/time estimate before starting the QA loop."""
        tiles = max(1, int(grid_tiles))
        if vision_enabled and shot_count > 0:
            judge_batches = math.ceil(shot_count / tiles)
            calls_per_iter = judge_batches + 2  # batched shot judge + editor review + optional fix planner
            imgs_per_iter = judge_batches + 1  # contact grids + 1 hook montage
        else:
            calls_per_iter = 0
            imgs_per_iter = 0

        summary = (
            f"QA Budget Estimate: {shot_count} shot(s) | vision={'ON' if vision_enabled else 'OFF (deterministic)'} | "
            f"est ~{calls_per_iter} LLM call(s) & ~{imgs_per_iter} image(s)/iter | "
            f"hard caps: max_iters={self.max_iters}, max_calls={self.max_calls}, "
            f"max_images={self.max_images}, max_minutes={self.max_minutes:.1f}m."
        )
        return QABudgetEstimate(
            shot_count=shot_count,
            vision_enabled=vision_enabled,
            grid_tiles_per_call=tiles,
            estimated_calls_per_iter=calls_per_iter,
            estimated_images_per_iter=imgs_per_iter,
            max_iters=self.max_iters,
            max_calls=self.max_calls,
            max_images=self.max_images,
            max_minutes=self.max_minutes,
            summary=summary,
        )

    def elapsed_seconds(self) -> float:
        return max(0.0, self._clock() - self._started_ts)

    def elapsed_minutes(self) -> float:
        return self.elapsed_seconds() / 60.0

    def time_exhausted(self) -> bool:
        return self.elapsed_minutes() >= self.max_minutes

    def begin_iteration(self) -> bool:
        """Return True and advance `iters_used` if another iteration is within budget."""
        if self.iters_used >= self.max_iters or self.time_exhausted():
            return False
        self.iters_used += 1
        self._iter_calls = 0
        self._iter_images = 0
        return True

    def can_call(self, calls: int = 1, images: int = 0) -> bool:
        """Check whether `calls` and `images` fit inside remaining run and time budgets."""
        if self.time_exhausted():
            return False
        if (self.calls_used + calls) > self.max_calls:
            return False
        if images > 0 and (self.images_used + images) > self.max_images:
            return False
        return True

    def record_call(self, calls: int = 1, images: int = 0) -> None:
        """Increment run and per-iteration counters after an LLM invocation."""
        c = max(0, int(calls))
        im = max(0, int(images))
        self.calls_used += c
        self.images_used += im
        self._iter_calls += c
        self._iter_images += im

    @property
    def current_iter_calls(self) -> int:
        return self._iter_calls

    @property
    def current_iter_images(self) -> int:
        return self._iter_images

    def stop_reason(self) -> str | None:
        """Return human-readable stop reason if any hard cap is reached, else None."""
        if self.time_exhausted():
            return f"max_minutes reached ({self.elapsed_minutes():.2f}m >= {self.max_minutes:.2f}m)"
        if self.calls_used >= self.max_calls and self.max_calls > 0:
            return f"max_calls reached ({self.calls_used}/{self.max_calls})"
        if self.iters_used >= self.max_iters:
            return f"max_iters reached ({self.iters_used}/{self.max_iters})"
        return None
