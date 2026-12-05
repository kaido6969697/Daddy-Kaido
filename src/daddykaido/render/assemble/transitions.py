"""Overlap-only transition planner & renderer (never builds a giant multi-shot `xfade` chain).

Architecture:
For adjacent segments `A` and `B` with overlap transition duration `d`:
- Note: On the timeline, shot `i` spans `[start_i, start_i + dur_i]` and shot `i+1` spans `[start_{i+1}, ...]`.
  To preserve TOTAL timeline duration down to the exact frame without shrinking the edit by `N * d` seconds:
  we split `A` into `[0 .. dur_A - d/2]` (body A) + `[dur_A - d/2 .. dur_A]` (tail A, padded/extended by `d/2` clone),
  and `B` into `[0 .. d/2]` (head B, pre-extended by `d/2` first-frame clone) + `[d/2 .. dur_B]` (body B),
  rendering ONLY the tiny `d`-second overlap clip (`[A_tail(d)] + [B_head(d)] -> xfade(duration=d, offset=0)`)!
  Wait: `[dur_A - d/2] + [d] + [dur_B - d/2] == dur_A + dur_B` EXACTLY to the frame!
"""

from __future__ import annotations

from pathlib import Path

from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import Project, snap_to_frame
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.encoders import SelectedEncoder
from daddykaido.render.filtergraph import FilterGraph, RawVal
from daddykaido.render.plan import RenderPlan, TransitionSpec
from daddykaido.render.presets import ExportPreset

TRANSITION_MAP: dict[str, tuple[str, ...]] = {
    "cut": (),
    "fade": ("fade", "dissolve"),
    "dissolve": ("dissolve", "fade"),
    "fade_black": ("fadeblack", "fade"),
    "fadeblack": ("fadeblack", "fade"),
    "dip_to_black": ("fadeblack", "fade"),
    "fade_white": ("fadewhite", "fade"),
    "fadewhite": ("fadewhite", "fade"),
    "flash": ("fadewhite", "fade"),
    "slide_left": ("slideleft", "wipeleft", "fade"),
    "slide_right": ("slideright", "wiperight", "fade"),
    "slide_up": ("slideup", "wipeup", "fade"),
    "slide_down": ("slidedown", "wipedown", "fade"),
    "wipe_left": ("wipeleft", "fade"),
    "wipe_right": ("wiperight", "fade"),
    "zoom_in": ("zoomin", "fade"),
    "whip_pan": ("hblur", "slideleft", "fade"),
    "glitch": ("pixelize", "fade"),
}


def resolve_xfade_name(requested: str, caps: FFmpegCapabilities) -> str:
    """Resolve a requested transition ID against FFmpeg's live confirmed `xfade_transitions` list."""
    req = (requested or "cut").strip().lower().removeprefix("transition_").removesuffix("_transition")
    if req in ("", "cut", "none", "hard_cut"):
        return "cut"
    if not caps.has_filter("xfade"):
        return "cut"
    candidates = TRANSITION_MAP.get(req, (req, "fade"))
    for cand in candidates:
        if caps.has_xfade_transition(cand):
            return cand
    return "fade" if caps.has_xfade_transition("fade") else "cut"


def plan_transitions(
    plan: RenderPlan,
    project: Project,
    caps: FFmpegCapabilities,
) -> list[TransitionSpec]:
    """Plan boundary transitions enforcing duration caps (short 0.12-0.35s, long 0.30-0.80s) & ~70%+ hard cuts."""
    segs = plan.segments
    if len(segs) < 2:
        plan.transitions = []
        return []

    is_short = plan.preset.height > plan.preset.width
    min_d, max_d = (0.12, 0.35) if is_short else (0.30, 0.80)
    default_d = 0.20 if is_short else 0.45

    clip_by_id = {c.id: c for t in project.tracks if t.kind == "video" for c in t.clips}
    specs: list[TransitionSpec] = []
    non_cut_indices: list[int] = []

    for i in range(len(segs) - 1):
        seg_a, seg_b = segs[i], segs[i + 1]
        clip_a = clip_by_id.get(seg_a.clip_id)
        clip_b = clip_by_id.get(seg_b.clip_id)
        req_type = "cut"
        req_dur = default_d
        if clip_a and clip_a.transition_out and clip_a.transition_out.plugin != "cut":
            req_type = clip_a.transition_out.plugin
            req_dur = clip_a.transition_out.duration or default_d
        elif clip_b and clip_b.transition_in and clip_b.transition_in.plugin != "cut":
            req_type = clip_b.transition_in.plugin
            req_dur = clip_b.transition_in.duration or default_d

        xf_name = resolve_xfade_name(req_type, caps)
        # Never allow overlap longer than 40% of either adjacent segment
        safe_cap = min(max_d, seg_a.render_duration * 0.40, seg_b.render_duration * 0.40)
        if xf_name == "cut" or safe_cap < min_d:
            xf_name = "cut"
            dur = 0.0
        else:
            dur = snap_to_frame(max(min_d, min(safe_cap, req_dur)), plan.preset.fps)
            # Ensure even frame count so d/2 splits cleanly on the frame grid!
            frames = max(2, int(round(dur * plan.preset.fps)))
            if frames % 2 == 1:
                frames += 1
            if (frames / plan.preset.fps) > safe_cap + 1e-4:
                frames = max(2, frames - 2)
            dur = round(frames / plan.preset.fps, 6)
            non_cut_indices.append(i)

        specs.append(
            TransitionSpec(
                from_index=i,
                to_index=i + 1,
                from_shot_id=seg_a.shot_id,
                to_shot_id=seg_b.shot_id,
                requested_type=req_type,
                resolved_xfade=xf_name,
                duration=dur,
                boundary_time=round(seg_a.timeline_start + seg_a.timeline_duration, 4),
            )
        )

    # Enforce transition restraint (~70% hard cuts -> max 35% stylized transitions when N >= 4)
    total_boundaries = len(specs)
    max_non_cuts = max(1, int(round(total_boundaries * 0.35))) if total_boundaries >= 4 else total_boundaries
    if len(non_cut_indices) > max_non_cuts:
        # Keep evenly spaced / section-change transitions, convert excess back to crisp hard cuts
        keep_step = len(non_cut_indices) / max_non_cuts
        keep_set = {non_cut_indices[min(len(non_cut_indices) - 1, int(k * keep_step))] for k in range(max_non_cuts)}
        for idx in non_cut_indices:
            if idx not in keep_set:
                specs[idx].resolved_xfade = "cut"
                specs[idx].duration = 0.0

    plan.transitions = specs
    return specs


def _trim_segment_piece(
    src_mp4: Path,
    out_mp4: Path,
    *,
    start: float,
    duration: float,
    preset: ExportPreset,
    encoder: SelectedEncoder,
) -> Path:
    g = FilterGraph()
    v = g.input_video(0)
    v = g.add("trim", v, start=round(start, 6), duration=round(duration, 6))
    v = g.add("setpts", v, positional=[RawVal("PTS-STARTPTS")])
    v = g.add("fps", v, fps=round(preset.fps, 4))
    g.mark_output(v)
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(src_mp4),
            "-filter_complex",
            g.compile(),
            *g.map_args(),
            "-an",
            *encoder.video_args(preset, intermediate=True),
            str(out_mp4),
        ]
    )
    return out_mp4


def _render_overlap_xfade_clip(
    seg_a_mp4: Path,
    seg_b_mp4: Path,
    out_mp4: Path,
    *,
    seg_a_dur: float,
    xfade_name: str,
    duration: float,
    preset: ExportPreset,
    encoder: SelectedEncoder,
) -> Path:
    """Render ONLY the `duration`-second overlap clip from `[A tail + d/2 pad]` & `[d/2 pad + B head]`."""
    half = duration / 2.0
    a_start = max(0.0, seg_a_dur - half)

    g = FilterGraph()
    va = g.input_video(0)
    va = g.add("trim", va, start=round(a_start, 6), duration=round(half, 6))
    va = g.add("setpts", va, positional=[RawVal("PTS-STARTPTS")])
    va = g.add("tpad", va, stop_mode="clone", stop_duration=round(half + (1.0 / preset.fps), 6))
    va = g.add("trim", va, start=0, duration=round(duration, 6))
    va = g.add("setpts", va, positional=[RawVal("PTS-STARTPTS")])
    va = g.add("fps", va, fps=round(preset.fps, 4))

    vb = g.input_video(1)
    vb = g.add("trim", vb, start=0, duration=round(half, 6))
    vb = g.add("setpts", vb, positional=[RawVal("PTS-STARTPTS")])
    vb = g.add("tpad", vb, start_mode="clone", start_duration=round(half, 6))
    vb = g.add("trim", vb, start=0, duration=round(duration, 6))
    vb = g.add("setpts", vb, positional=[RawVal("PTS-STARTPTS")])
    vb = g.add("fps", vb, fps=round(preset.fps, 4))

    vx = g.add("xfade", [va, vb], transition=xfade_name, duration=round(duration, 6), offset=0)
    vx = g.add("trim", vx, start=0, duration=round(duration, 6))
    vx = g.add("setpts", vx, positional=[RawVal("PTS-STARTPTS")])
    vx = g.add("format", vx, pix_fmts=preset.pix_fmt)
    g.mark_output(vx)

    run_ffmpeg(
        [
            "-y",
            "-i",
            str(seg_a_mp4),
            "-i",
            str(seg_b_mp4),
            "-filter_complex",
            g.compile(),
            *g.map_args(),
            "-an",
            *encoder.video_args(preset, intermediate=True),
            "-t",
            f"{duration:.6f}",
            str(out_mp4),
        ]
    )
    return out_mp4


def expand_segments_with_transitions(
    segment_paths: list[Path],
    segment_durations: list[float],
    transitions: list[TransitionSpec],
    *,
    preset: ExportPreset,
    encoder: SelectedEncoder,
    work_dir: Path,
) -> list[Path]:
    """Produce ordered `[seg0_body, trans_0_1, seg1_body, ...]` clip list preserving exact frame-accurate total duration."""
    n = len(segment_paths)
    if n <= 1 or all(t.resolved_xfade == "cut" or t.duration <= 0 for t in transitions):
        return list(segment_paths)

    work_dir.mkdir(parents=True, exist_ok=True)
    # Compute head/tail trim consumed from each segment by incoming/outgoing transitions
    head_trim = [0.0] * n
    tail_trim = [0.0] * n
    trans_clips: dict[int, Path] = {}

    for tr in transitions:
        if tr.resolved_xfade == "cut" or tr.duration <= 0:
            continue
        half = tr.duration / 2.0
        i = tr.from_index
        tail_trim[i] += half
        head_trim[i + 1] += half
        tr_out = work_dir / f"tr_{i:04d}_{i + 1:04d}_{tr.resolved_xfade}.mp4"
        _render_overlap_xfade_clip(
            segment_paths[i],
            segment_paths[i + 1],
            tr_out,
            seg_a_dur=segment_durations[i],
            xfade_name=tr.resolved_xfade,
            duration=tr.duration,
            preset=preset,
            encoder=encoder,
        )
        trans_clips[i] = tr_out

    ordered: list[Path] = []
    for i in range(n):
        ht, tt = head_trim[i], tail_trim[i]
        if ht <= 1e-6 and tt <= 1e-6:
            ordered.append(segment_paths[i])
        else:
            body_dur = max(1.0 / preset.fps, segment_durations[i] - ht - tt)
            body_out = work_dir / f"body_{i:04d}.mp4"
            _trim_segment_piece(
                segment_paths[i],
                body_out,
                start=ht,
                duration=body_dur,
                preset=preset,
                encoder=encoder,
            )
            ordered.append(body_out)
        if i in trans_clips:
            ordered.append(trans_clips[i])
    return ordered
