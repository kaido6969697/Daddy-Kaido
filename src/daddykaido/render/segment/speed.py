"""Duration mismatch resolution for stock video clips (`normal` trim, `slowdown` >= 0.75x, `loop_crossfade`, `freeze_hold` <= 0.8s)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from daddykaido.project.models import snap_to_frame
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph, RawVal, StreamRef

SpeedStrategy = Literal["normal", "slowdown", "loop_crossfade", "freeze_hold"]


@dataclass(frozen=True)
class SpeedPlan:
    """Resolved duration-adaptation plan recorded in `SegmentSpec` and `render_report.json`."""

    strategy: SpeedStrategy
    speed_factor: float
    trim_in: float
    trim_duration: float
    freeze_tail_s: float = 0.0
    loop_count: int = 1
    crossfade_s: float = 0.0


def plan_video_speed(
    source_duration: float,
    target_duration: float,
    *,
    in_point: float = 0.0,
    fps: float = 30.0,
    min_slowdown: float = 0.75,
    max_freeze_hold_s: float = 0.8,
    loop_crossfade_s: float = 0.25,
    caps: FFmpegCapabilities | None = None,
) -> SpeedPlan:
    """Choose the cleanest duration strategy without ever slowing below `min_slowdown` or freezing > `max_freeze_hold_s`."""
    tgt = max(1.0 / fps, snap_to_frame(target_duration, fps))
    avail = max(1.0 / fps, float(source_duration) - max(0.0, float(in_point)))
    # Fall back to full source if requested in_point leaves too little footage
    start_pt = max(0.0, float(in_point)) if avail >= min(tgt, float(source_duration) * 0.5) else 0.0
    avail = max(1.0 / fps, float(source_duration) - start_pt)

    # Case 1: Source is at least as long as target -> exact trim at 1.0x
    if avail >= tgt - 1e-4:
        return SpeedPlan(
            strategy="normal",
            speed_factor=1.0,
            trim_in=snap_to_frame(start_pt, fps),
            trim_duration=tgt,
        )

    # Case 2: Gentle slowdown (>= min_slowdown, default 0.75x) covers target cleanly
    needed_speed = avail / tgt
    if needed_speed >= min_slowdown - 1e-4:
        clamped_speed = max(min_slowdown, min(1.0, needed_speed))
        return SpeedPlan(
            strategy="slowdown",
            speed_factor=round(clamped_speed, 5),
            trim_in=snap_to_frame(start_pt, fps),
            trim_duration=avail,
        )

    # Case 3: Slowdown to min_slowdown + short freeze-frame tail (<= max_freeze_hold_s) covers target
    stretched_avail = avail / min_slowdown
    rem_gap = tgt - stretched_avail
    can_tpad = caps is None or caps.has_filter("tpad")
    if can_tpad and 0.0 < rem_gap <= max_freeze_hold_s + 1e-4:
        return SpeedPlan(
            strategy="freeze_hold",
            speed_factor=min_slowdown,
            trim_in=snap_to_frame(start_pt, fps),
            trim_duration=avail,
            freeze_tail_s=round(rem_gap, 4),
        )

    # Case 4: Cross-dissolve loop (`xfade=transition=fade`) across N copies of the clip
    xf = min(loop_crossfade_s, max(0.06, avail * 0.22)) if (caps is None or caps.has_filter("xfade")) else 0.0
    eff_step = max(1.0 / fps, avail - xf)
    loops = max(2, int(math.ceil((tgt - xf) / eff_step)) + 1)
    loops = min(loops, 24)
    return SpeedPlan(
        strategy="loop_crossfade",
        speed_factor=1.0,
        trim_in=0.0,
        trim_duration=avail,
        loop_count=loops,
        crossfade_s=round(xf, 4),
    )


def append_video_speed_chain(
    graph: FilterGraph,
    stream: StreamRef,
    plan: SpeedPlan,
    *,
    target_duration: float,
    fps: float,
    caps: FFmpegCapabilities | None = None,
) -> StreamRef:
    """Append trim + speed/freeze/cross-dissolve loop filters so output duration == `target_duration`."""
    tgt = snap_to_frame(target_duration, fps)
    if plan.strategy == "normal":
        cur = graph.add("trim", stream, start=round(plan.trim_in, 4), duration=round(tgt, 4))
        return graph.add("setpts", cur, positional=[RawVal("PTS-STARTPTS")])

    if plan.strategy == "slowdown":
        cur = graph.add("trim", stream, start=round(plan.trim_in, 4), duration=round(plan.trim_duration, 4))
        inv = 1.0 / max(0.5, plan.speed_factor)
        cur = graph.add("setpts", cur, positional=[RawVal(f"{inv:.6f}*(PTS-STARTPTS)")])
        cur = graph.add("trim", cur, start=0, duration=round(tgt, 4))
        return graph.add("setpts", cur, positional=[RawVal("PTS-STARTPTS")])

    if plan.strategy == "freeze_hold":
        cur = graph.add("trim", stream, start=round(plan.trim_in, 4), duration=round(plan.trim_duration, 4))
        inv = 1.0 / max(0.5, plan.speed_factor)
        cur = graph.add("setpts", cur, positional=[RawVal(f"{inv:.6f}*(PTS-STARTPTS)")])
        cur = graph.add("tpad", cur, stop_mode="clone", stop_duration=round(plan.freeze_tail_s + 0.1, 4))
        cur = graph.add("trim", cur, start=0, duration=round(tgt, 4))
        return graph.add("setpts", cur, positional=[RawVal("PTS-STARTPTS")])

    # loop_crossfade: normalize clip duration & fps first, split N ways, chain xfade (or concat fallback)
    base = graph.add("trim", stream, start=round(plan.trim_in, 4), duration=round(plan.trim_duration, 4))
    base = graph.add("setpts", base, positional=[RawVal("PTS-STARTPTS")])
    base = graph.add("fps", base, fps=round(fps, 4))
    copies = graph.split(base, count=plan.loop_count)

    if plan.crossfade_s > 0.01 and (caps is None or caps.has_filter("xfade")):
        acc = copies[0]
        cum_dur = plan.trim_duration
        for nxt in copies[1:]:
            offset = max(0.0, cum_dur - plan.crossfade_s)
            acc = graph.add(
                "xfade",
                [acc, nxt],
                transition="fade",
                duration=round(plan.crossfade_s, 4),
                offset=round(offset, 4),
            )
            cum_dur = offset + plan.trim_duration
    else:
        acc = graph.add("concat", copies, n=len(copies), v=1, a=0)

    acc = graph.add("trim", acc, start=0, duration=round(tgt, 4))
    return graph.add("setpts", acc, positional=[RawVal("PTS-STARTPTS")])
