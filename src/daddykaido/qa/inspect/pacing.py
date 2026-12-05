"""Deterministic editorial pacing & variety inspector: shot-length curve, first-3s hook cut rate, motion streaks, static stretch."""

from __future__ import annotations

from typing import Any

import numpy as np

from daddykaido.qa.config_models import QAInspectThresholdsConfig
from daddykaido.qa.models import Issue
from daddykaido.render.plan import RenderPlan


def inspect_pacing_and_variety(
    plan: RenderPlan,
    thresholds: QAInspectThresholdsConfig,
) -> tuple[list[Issue], dict[str, Any]]:
    """Inspect shot duration distribution, first-3s hook energy, motion streaks, and longest static stretch."""
    issues: list[Issue] = []
    segs = plan.segments
    if not segs:
        return [], {"shot_count": 0}

    is_short = plan.preset.height >= plan.preset.width
    min_avg, max_avg = thresholds.short_target_avg_shot_s if is_short else thresholds.long_target_avg_shot_s

    durs = np.array([max(0.05, float(s.timeline_duration)) for s in segs], dtype=np.float32)
    avg_dur = float(np.mean(durs))
    std_dur = float(np.std(durs))

    # 1) Average shot-length vs format target
    if avg_dur > max_avg:
        slowest = max(segs, key=lambda s: s.timeline_duration)
        issues.append(
            Issue(
                scope="global",
                shot_id=slowest.shot_id,
                type="pacing_too_slow",
                severity="major",
                evidence=f"Average shot length {avg_dur:.2f}s exceeds format target max {max_avg:.2f}s (slowest='{slowest.shot_id}' at {slowest.timeline_duration:.2f}s).",
                measured_value=round(avg_dur, 2),
                confidence=0.9,
                source="deterministic",
                suggested_fixes=["split_shot", "adjust_shot_duration"],
            )
        )
    elif len(segs) >= 3 and avg_dur < min_avg * 0.70:
        fastest = min(segs, key=lambda s: s.timeline_duration)
        issues.append(
            Issue(
                scope="global",
                shot_id=fastest.shot_id,
                type="pacing_too_fast",
                severity="minor",
                evidence=f"Average shot length {avg_dur:.2f}s is below comfortable minimum {min_avg * 0.70:.2f}s.",
                measured_value=round(avg_dur, 2),
                confidence=0.84,
                source="deterministic",
                suggested_fixes=["merge_shots", "adjust_shot_duration"],
            )
        )

    # 2) Hook cut rate in first 3 seconds (when total duration >= 4.0s)
    first_seg = segs[0]
    hook_window = thresholds.hook_pacing_s
    cuts_in_hook = sum(1 for s in segs[1:] if s.timeline_start < hook_window)
    if plan.total_timeline_duration >= 4.5 and first_seg.timeline_duration > hook_window and first_seg.motion == "static":
        issues.append(
            Issue(
                scope="shot",
                shot_id=first_seg.shot_id,
                type="weak_hook",
                severity="major",
                evidence=f"Opening shot '{first_seg.shot_id}' holds static for {first_seg.timeline_duration:.2f}s (> {hook_window:.1f}s hook window) with 0 cuts.",
                measured_value=round(first_seg.timeline_duration, 2),
                confidence=0.88,
                source="deterministic",
                suggested_fixes=["change_camera_motion", "split_shot"],
            )
        )

    # 3) Streaks of identical camera motion direction or identical shot_type
    max_motion_streak = 1
    cur_m_streak = 1
    streak_shot_id = segs[0].shot_id
    for i in range(1, len(segs)):
        if segs[i].motion == segs[i - 1].motion and segs[i].motion != "static":
            cur_m_streak += 1
            if cur_m_streak > max_motion_streak:
                max_motion_streak = cur_m_streak
                streak_shot_id = segs[i].shot_id
        else:
            cur_m_streak = 1

    if max_motion_streak >= thresholds.max_same_motion_streak:
        issues.append(
            Issue(
                scope="global",
                shot_id=streak_shot_id,
                type="repetitive_motion",
                severity="minor",
                evidence=f"{max_motion_streak} consecutive shots use identical camera motion direction around '{streak_shot_id}'.",
                measured_value=max_motion_streak,
                confidence=0.92,
                source="deterministic",
                suggested_fixes=["reorder_motion_directions", "change_camera_motion"],
            )
        )

    # 4) Longest continuous static stretch
    longest_static_s = 0.0
    cur_static_s = 0.0
    static_sid = segs[0].shot_id
    for s in segs:
        if s.motion == "static":
            cur_static_s += s.timeline_duration
            if cur_static_s > longest_static_s:
                longest_static_s = cur_static_s
                static_sid = s.shot_id
        else:
            cur_static_s = 0.0

    if longest_static_s > thresholds.max_static_stretch_s:
        issues.append(
            Issue(
                scope="shot",
                shot_id=static_sid,
                type="pacing_too_slow",
                severity="minor",
                evidence=f"Continuous static stretch lasts {longest_static_s:.2f}s (> {thresholds.max_static_stretch_s:.1f}s) ending at '{static_sid}'.",
                measured_value=round(longest_static_s, 2),
                confidence=0.88,
                source="deterministic",
                suggested_fixes=["change_camera_motion", "reorder_motion_directions"],
            )
        )

    return issues, {
        "shot_count": len(segs),
        "avg_shot_duration_s": round(avg_dur, 3),
        "std_shot_duration_s": round(std_dur, 3),
        "cuts_in_first_3s": cuts_in_hook,
        "max_motion_streak": max_motion_streak,
        "longest_static_stretch_s": round(longest_static_s, 3),
    }
