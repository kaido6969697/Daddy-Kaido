"""FilterGraph builder for isolated stock-image and stock-video segments (fit, speed, motion, exposure, StyleBible grade)."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.media.probe import probe_media
from daddykaido.project.models import StyleBible
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph
from daddykaido.render.plan import SegmentSpec
from daddykaido.render.presets import ExportPreset
from daddykaido.render.segment.fit import append_fit_chain
from daddykaido.render.segment.generated import build_generated_shot_graph
from daddykaido.render.segment.grade import (
    append_color_grade,
    compute_exposure_brightness_delta,
    measure_clip_luma,
)
from daddykaido.render.segment.motion import append_camera_motion
from daddykaido.render.segment.speed import append_video_speed_chain, plan_video_speed


def build_segment_graph_and_inputs(
    spec: SegmentSpec,
    *,
    eff_fit: str,
    preset: ExportPreset,
    style: StyleBible,
    config: AppConfig,
    caps: FFmpegCapabilities,
    font_file: Path | None = None,
) -> tuple[FilterGraph, list[str], str]:
    """Build `(FilterGraph, input_cli_args, resolved_speed_strategy)` for a single `SegmentSpec`."""
    lut_dirs = [config.user_styles_dir]
    extra_vig = bool(config.render.polish.enabled and config.render.polish.subtle_vignette)

    if spec.source_kind in ("generated", "missing_placeholder"):
        graph = build_generated_shot_graph(
            spec,
            width=preset.width,
            height=preset.height,
            fps=preset.fps,
            style=style,
            font_file=font_file,
            caps=caps,
        )
        return graph, [], "generated"

    if spec.source_kind == "image":
        in_args = [
            "-loop",
            "1",
            "-framerate",
            str(round(preset.fps, 4)),
            "-t",
            f"{spec.render_duration:.4f}",
            "-i",
            str(Path(spec.asset_path).resolve()),
        ]
        graph = FilterGraph()
        v = graph.input_video(0)
        v = append_fit_chain(
            graph, v, target_width=preset.width, target_height=preset.height, target_fps=preset.fps, fit_mode=eff_fit, caps=caps  # type: ignore[arg-type]
        )
        v = append_camera_motion(
            graph,
            v,
            motion=spec.motion if spec.motion != "static" else "drift",
            width=preset.width,
            height=preset.height,
            duration=spec.render_duration,
            intensity=spec.motion_intensity,
            punch_in_scale=spec.punch_in_scale,
            oversample=1 if preset.is_draft else 2,
        )
        exp_delta = (
            compute_exposure_brightness_delta(measure_clip_luma(spec.asset_path, 0.0, caps), config.render.target_luma)
            if (config.render.normalize_exposure and not preset.is_draft)
            else 0.0
        )
        v = append_color_grade(
            graph, v, style, exposure_delta=exp_delta, extra_vignette=extra_vig, flash_start_frames=spec.flash_start_frames, fps=preset.fps, lut_dirs=lut_dirs, caps=caps
        )
        v = graph.add("trim", v, start=0, duration=round(spec.render_duration, 4))
        v = graph.add("setpts", v, positional=["PTS-STARTPTS"])
        graph.mark_output(v)
        return graph, in_args, "normal"

    src_p = Path(spec.asset_path).resolve()
    src_dur = spec.source_duration or max(1.0 / preset.fps, probe_media(src_p).duration)
    sp_plan = plan_video_speed(
        source_duration=float(src_dur),
        target_duration=spec.render_duration,
        in_point=spec.in_point,
        fps=preset.fps,
        min_slowdown=config.render.min_slowdown_factor,
        max_freeze_hold_s=config.render.max_freeze_hold_s,
        loop_crossfade_s=config.render.loop_crossfade_s,
        caps=caps,
    )
    graph = FilterGraph()
    v = graph.input_video(0)
    v = append_video_speed_chain(graph, v, sp_plan, target_duration=spec.render_duration, fps=preset.fps, caps=caps)
    v = append_fit_chain(
        graph, v, target_width=preset.width, target_height=preset.height, target_fps=preset.fps, fit_mode=eff_fit, caps=caps  # type: ignore[arg-type]
    )
    v = append_camera_motion(
        graph,
        v,
        motion=spec.motion,
        width=preset.width,
        height=preset.height,
        duration=spec.render_duration,
        intensity=spec.motion_intensity,
        punch_in_scale=spec.punch_in_scale,
        oversample=1 if preset.is_draft else 2,
    )
    exp_delta = (
        compute_exposure_brightness_delta(measure_clip_luma(src_p, sp_plan.trim_in, caps), config.render.target_luma)
        if (config.render.normalize_exposure and not preset.is_draft)
        else 0.0
    )
    v = append_color_grade(
        graph, v, style, exposure_delta=exp_delta, extra_vignette=extra_vig, flash_start_frames=spec.flash_start_frames, fps=preset.fps, lut_dirs=lut_dirs, caps=caps
    )
    graph.mark_output(v)
    return graph, ["-i", str(src_p)], sp_plan.strategy
