"""Skill-guided senior-editor finishing pass (`assemble/polish.py`): deterministic, inspectable, toggleable rules."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.project.models import Marker, Project, snap_to_frame
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.plan import RenderPlan
from daddykaido.render.segment.grade import measure_clip_luma

_ALTERNATE_MOTION: dict[str, str] = {
    "push_in": "pull_out",
    "pull_out": "push_in",
    "pan_left": "pan_right",
    "pan_right": "pan_left",
    "drift": "push_in",
    "shake": "push_in",
    "static": "drift",
}


def _collect_emphasis_windows(project: Project) -> list[tuple[float, float]]:
    windows: list[tuple[float, float]] = []
    for m in project.markers:
        if m.type == "emphasis" or "emphasis" in m.label.lower() or "hook" in m.label.lower():
            windows.append((m.time - 0.15, m.time + 0.35))
    for t in project.tracks:
        if t.kind == "caption":
            for blk in t.captions:
                if blk.highlight_words:
                    hl = {w.lower() for w in blk.highlight_words}
                    for cw in blk.words:
                        if cw.word.strip(".,!?;:\"'").lower() in hl:
                            windows.append((cw.start, cw.end))
    return windows


def _collect_topic_shift_times(project: Project) -> list[float]:
    shifts: list[float] = []
    for m in project.markers:
        if m.type == "chapter" and m.time > 0.4:
            shifts.append(m.time)
    return sorted(set(round(t, 2) for t in shifts))


def apply_polish_pass(
    plan: RenderPlan,
    project: Project,
    config: AppConfig,
    caps: FFmpegCapabilities | None = None,
) -> list[str]:
    """Mutate `plan.segments` in-place with deterministic senior-editor finishing rules and log every change."""
    rules = config.render.polish
    logs: list[str] = []
    if not rules.enabled or not plan.segments:
        plan.polish_adjustments = logs
        return logs

    # Rule 1: Never allow two adjacent shots to share the exact same directional camera motion
    if rules.prevent_duplicate_motion_direction:
        for i in range(1, len(plan.segments)):
            prev_m = plan.segments[i - 1].motion
            cur_m = plan.segments[i].motion
            if cur_m != "static" and cur_m == prev_m:
                alt = _ALTERNATE_MOTION.get(cur_m, "drift")
                plan.segments[i].motion = alt
                logs.append(f"shot[{i}] '{plan.segments[i].shot_id}': alternated duplicate motion '{cur_m}' -> '{alt}'")

    # Rule 2: Subtle 4-6% punch-in on emphasis words / emphasis markers
    if rules.emphasis_punch_in:
        emph_wins = _collect_emphasis_windows(project)
        for seg in plan.segments:
            seg_end = seg.timeline_start + seg.timeline_duration
            hit = any(not (w1 < seg.timeline_start or w0 > seg_end) for (w0, w1) in emph_wins)
            if hit:
                seg.punch_in_scale = round(float(rules.punch_in_scale), 3)
                logs.append(f"shot[{seg.index}] '{seg.shot_id}': applied emphasis punch-in ({seg.punch_in_scale:.2f}x)")

    # Rule 3: Brief 2-3 frame white exposure flash on major topic shifts (chapter markers)
    if rules.topic_shift_flash:
        shift_times = _collect_topic_shift_times(project)
        for seg in plan.segments:
            if seg.index == 0:
                continue
            if any(abs(seg.timeline_start - st) <= 0.35 for st in shift_times):
                seg.flash_start_frames = int(rules.flash_frames)
                logs.append(
                    f"shot[{seg.index}] '{seg.shot_id}': added {seg.flash_start_frames}-frame topic-shift flash at {seg.timeline_start:.2f}s"
                )

    # Rule 4: Never start a video segment on a black fade-in frame — advance in_point past initial dark frames
    if rules.prevent_black_shot_start and not plan.preset.is_draft:
        for seg in plan.segments:
            if seg.source_kind == "video" and seg.asset_path and Path(seg.asset_path).is_file():
                y0 = measure_clip_luma(seg.asset_path, seg.in_point, caps)
                if y0 is not None and y0 < 18.0:
                    avail = (seg.source_duration or 0.0) - seg.in_point
                    bump = min(0.45, max(0.0, avail - seg.render_duration))
                    if bump >= (1.0 / plan.preset.fps):
                        seg.in_point = snap_to_frame(seg.in_point + bump, plan.preset.fps)
                        logs.append(
                            f"shot[{seg.index}] '{seg.shot_id}': advanced in_point by +{bump:.2f}s to skip dark start (luma={y0:.1f})"
                        )

    # Rule 5: End hold (0.5s frame hold on final shot so video never cuts mid-breath)
    if rules.end_hold_seconds > 0 and plan.end_hold_seconds > 0:
        logs.append(f"final_shot '{plan.segments[-1].shot_id}': holding last frame +{plan.end_hold_seconds:.2f}s")

    # Rule 6: Optional subtle vignette logged when active
    if rules.subtle_vignette:
        logs.append("global_grade: subtle finishing vignette enabled")

    plan.polish_adjustments = logs
    return logs
