"""Built-in fade_transition plugin returning real FFmpeg fade filter fragments."""

from __future__ import annotations


def build_filter(
    side: str = "in",
    start_time: float = 0.0,
    duration: float = 0.5,
    color: str = "black",
) -> str:
    """Build an FFmpeg 'fade' video filter fragment."""
    direction = "in" if side not in ("in", "out") else side
    safe_start = max(0.0, float(start_time))
    safe_dur = max(0.03, float(duration))
    safe_color = "".join(ch for ch in str(color) if ch.isalnum() or ch == "#") or "black"
    return f"fade=t={direction}:st={safe_start:.3f}:d={safe_dur:.3f}:c={safe_color}"
