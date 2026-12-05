"""Intermediate Representation (`RenderPlan`) describing every segment, transition, caption, overlay & audio cue BEFORE FFmpeg runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from daddykaido.brain.models import Shot, ShotPlan
from daddykaido.config import AppConfig
from daddykaido.project.models import Project, snap_to_frame
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.presets import ExportPreset, resolve_export_preset


class SegmentSpec(BaseModel):
    """Execution specification for a single timeline shot rendered to an isolated intermediate MP4."""

    index: int
    shot_id: str
    clip_id: str
    asset_id: str
    source_kind: Literal["video", "image", "generated", "missing_placeholder"]
    shot_type: str = "stock_video"
    asset_path: str = ""
    asset_sha256: str = ""
    source_duration: float | None = None
    source_width: int | None = None
    source_height: int | None = None
    timeline_start: float
    timeline_duration: float
    render_duration: float  # May include tail hold on final shot
    in_point: float = 0.0
    out_point: float | None = None
    speed_factor: float = 1.0
    speed_strategy: Literal["normal", "slowdown", "loop_crossfade", "freeze_hold", "generated"] = "normal"
    fit_mode: Literal["fill", "blur_bg"] = "fill"
    motion: str = "static"
    motion_intensity: float = 0.5
    punch_in_scale: float = 1.0
    flash_start_frames: int = 0
    on_screen_text: str | None = None
    narration_text: str = ""
    sfx_cue: str | None = None
    section_purpose: str = ""
    cache_key: str = ""


class TransitionSpec(BaseModel):
    """Overlap transition clip spec joining adjacent segments `from_shot_id` -> `to_shot_id`."""

    from_index: int
    to_index: int
    from_shot_id: str
    to_shot_id: str
    requested_type: str = "cut"
    resolved_xfade: str = "cut"
    duration: float = 0.0
    boundary_time: float = 0.0


class OverlaySpec(BaseModel):
    """Composited post-concat visual element (lower third, progress bar, icon badge, watermark)."""

    kind: Literal["lower_third", "icon_badge", "progress_bar", "watermark"]
    text: str = ""
    subtext: str = ""
    start: float = 0.0
    duration: float = 0.0
    position: str = "bottom_left"


class AudioTrackSpec(BaseModel):
    """Voiceover, music bed, and SFX event layout planned for Phase 5 audio mix + loudness master."""

    voice_path: str = ""
    voice_duration: float = 0.0
    music_mood: str = "documentary"
    music_path: str = ""
    music_source: str = "procedural"
    sfx_events: list[dict[str, Any]] = Field(default_factory=list)
    ducking_mode: Literal["sidechaincompress", "volume_curve", "none"] = "sidechaincompress"
    target_lufs: float = -14.0
    target_tp_db: float = -1.0


class CaptionPlanSpec(BaseModel):
    """Caption layout & font burning plan."""

    enabled: bool = True
    style_id: str = "bold_pop"
    renderer: Literal["ass", "drawtext", "none"] = "ass"
    font_family: str = "DejaVu Sans"
    fonts_dir: str = ""
    card_count: int = 0
    word_count: int = 0


class RenderPlan(BaseModel):
    """Complete deterministic `RenderPlan` IR inspectable via `daddykaido render plan <project>`."""

    project_id: str
    project_name: str
    preset: ExportPreset
    encoder_name: str = "libx264"
    total_timeline_duration: float
    expected_final_duration: float
    end_hold_seconds: float = 0.5
    allow_placeholders: bool = False
    range_filter: tuple[float, float] | None = None
    shot_filter: list[str] = Field(default_factory=list)
    segments: list[SegmentSpec] = Field(default_factory=list)
    transitions: list[TransitionSpec] = Field(default_factory=list)
    overlays: list[OverlaySpec] = Field(default_factory=list)
    captions: CaptionPlanSpec = Field(default_factory=CaptionPlanSpec)
    audio: AudioTrackSpec = Field(default_factory=AudioTrackSpec)
    polish_adjustments: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _infer_motion_from_clip(clip_kfs: list[Any], shot_obj: Shot | None) -> str:
    if shot_obj is not None and shot_obj.camera_motion:
        return str(shot_obj.camera_motion)
    x_vals = [float(k.value) for k in clip_kfs if getattr(k, "property", "") == "x"]
    if len(x_vals) >= 2 and x_vals[-1] != x_vals[0]:
        return "pan_left" if x_vals[-1] < x_vals[0] else "pan_right"
    s_vals = [float(k.value) for k in clip_kfs if getattr(k, "property", "") == "scale"]
    if len(s_vals) >= 2:
        diff = s_vals[-1] - s_vals[0]
        return "push_in" if diff > 0.04 else ("pull_out" if diff < -0.04 else ("drift" if abs(diff) > 0.005 else "static"))
    return "static"


def _load_optional_shot_map(project_dir: Path | None) -> dict[str, Shot]:
    if project_dir is None:
        return {}
    for candidate in (project_dir / "shot_plan.json", project_dir / "plan" / "shot_plan.json"):
        if candidate.is_file():
            try:
                sp = ShotPlan.model_validate_json(candidate.read_text(encoding="utf-8"))
                return {s.id: s for s in sp.shots}
            except Exception:
                return {}
    return {}


def build_render_plan(
    project: Project,
    config: AppConfig,
    caps: FFmpegCapabilities,
    *,
    preset_id: str | None = None,
    draft: bool = False,
    allow_placeholders: bool = False,
    time_range: tuple[float, float] | None = None,
    only_shots: list[str] | None = None,
    project_dir: Path | None = None,
    encoder_name: str = "libx264",
) -> RenderPlan:
    """Compile a `Project` + `RenderConfig` + `FFmpegCapabilities` into a pure-Python `RenderPlan`."""
    exp_cfg = project.export or {}
    chosen_preset_id = preset_id or str(exp_cfg.get("preset") or config.render.default_preset)
    preset = resolve_export_preset(
        chosen_preset_id,
        project_width=project.meta.width,
        project_height=project.meta.height,
        project_fps=project.meta.fps,
        draft=draft,
        weak_machine=config.render.weak_machine,
        is_termux=caps.is_termux,
    )
    shot_lookup = _load_optional_shot_map(project_dir)
    v_tracks = [t for t in project.tracks if t.kind == "video" and not t.muted and t.clips]
    primary_clips = sorted(v_tracks[0].clips, key=lambda c: c.start) if v_tracks else []

    shot_allow = set(only_shots) if only_shots else None
    segments: list[SegmentSpec] = []
    for raw_idx, clip in enumerate(primary_clips):
        asset = project.assets.get(clip.asset_id)
        shot_id = (asset.shot_id if asset and asset.shot_id else None) or clip.id.removeprefix("clip_")
        if shot_allow is not None and shot_id not in shot_allow and clip.id not in shot_allow:
            continue
        if time_range is not None:
            r0, r1 = time_range
            if (clip.start + clip.duration) <= r0 or clip.start >= r1:
                continue

        sh_meta = shot_lookup.get(shot_id)
        path_str = asset.path if asset else ""
        if path_str.startswith("pending://render_engine/"):
            parts = path_str.removeprefix("pending://render_engine/").split("/")
            shot_type = parts[0] if parts else (sh_meta.shot_type if sh_meta else "text_card")
            src_kind: Literal["video", "image", "generated", "missing_placeholder"] = "generated"
        elif asset and asset.status == "ready" and path_str and Path(path_str).is_file():
            shot_type = sh_meta.shot_type if sh_meta else ("stock_image" if asset.type == "image" else "stock_video")
            src_kind = "image" if asset.type == "image" else "video"
        else:
            shot_type = sh_meta.shot_type if sh_meta else "stock_video"
            src_kind = "missing_placeholder"

        fit_m = str(exp_cfg.get("fit_mode") or config.render.fit_mode)
        fit_lit: Literal["fill", "blur_bg"] = "blur_bg" if fit_m == "blur_bg" else "fill"
        dur = snap_to_frame(clip.duration, preset.fps)
        segments.append(
            SegmentSpec(
                index=len(segments),
                shot_id=shot_id,
                clip_id=clip.id,
                asset_id=clip.asset_id,
                source_kind=src_kind,
                shot_type=shot_type,
                asset_path=path_str,
                asset_sha256=(asset.sha256 or "") if asset else "",
                source_duration=asset.duration if asset else None,
                source_width=asset.width if asset else None,
                source_height=asset.height if asset else None,
                timeline_start=snap_to_frame(clip.start, preset.fps),
                timeline_duration=dur,
                render_duration=dur,
                in_point=clip.in_point,
                out_point=clip.out_point,
                speed_factor=clip.speed,
                speed_strategy="generated" if src_kind == "generated" else "normal",
                fit_mode=fit_lit,
                motion=_infer_motion_from_clip(clip.keyframes, sh_meta),
                motion_intensity=0.5,
                on_screen_text=(sh_meta.on_screen_text if sh_meta else None) or (asset.attribution if src_kind == "generated" and asset else None),
                narration_text=sh_meta.narration_text if sh_meta else "",
                sfx_cue=sh_meta.sfx_cue if sh_meta else None,
                section_purpose="",
            )
        )

    # Voice track discovery (check clip.asset_id on audio tracks + audio_clips)
    a_tracks = [t for t in project.tracks if t.kind == "audio" and not t.muted]
    voice_path, voice_dur = "", 0.0
    for at in a_tracks:
        for ac in [*at.clips, *at.audio_clips]:
            v_asset = project.assets.get(ac.asset_id)
            if v_asset and Path(v_asset.path).is_file():
                voice_path = str(Path(v_asset.path).resolve())
                voice_dur = float(ac.duration or v_asset.duration or 0.0)
                break
        if voice_path:
            break

    cap_tracks = [t for t in project.tracks if t.kind == "caption" and not t.muted and t.captions]
    cap_words = sum(len(b.words) if b.words else len(b.text.split()) for t in cap_tracks for b in t.captions)
    cap_renderer: Literal["ass", "drawtext", "none"] = (
        "none" if not cap_tracks else ("ass" if caps.has_filter("ass") else ("drawtext" if caps.has_filter("drawtext") else "none"))
    )

    is_partial = bool(time_range or only_shots)
    end_hold = 0.0 if is_partial or not config.render.polish.enabled else snap_to_frame(config.render.polish.end_hold_seconds, preset.fps)
    if segments and end_hold > 0:
        segments[-1].render_duration = snap_to_frame(segments[-1].timeline_duration + end_hold, preset.fps)

    tl_dur = snap_to_frame(sum(s.timeline_duration for s in segments), preset.fps)
    base_dur = snap_to_frame(max(tl_dur, voice_dur if not is_partial else 0.0), preset.fps)
    expected_final = snap_to_frame(base_dur + end_hold, preset.fps) if segments else 0.0
    duck_mode: Literal["sidechaincompress", "volume_curve", "none"] = (
        "none" if not voice_path else ("sidechaincompress" if caps.has_filter("sidechaincompress") else "volume_curve")
    )

    return RenderPlan(
        project_id=project.id,
        project_name=project.name,
        preset=preset,
        encoder_name=encoder_name,
        total_timeline_duration=tl_dur,
        expected_final_duration=expected_final,
        end_hold_seconds=end_hold,
        allow_placeholders=allow_placeholders,
        range_filter=time_range,
        shot_filter=list(only_shots or []),
        segments=segments,
        captions=CaptionPlanSpec(
            enabled=bool(cap_tracks),
            style_id=str(exp_cfg.get("caption_style") or project.style.caption_style or "bold_pop"),
            renderer=cap_renderer,
            font_family=(project.style.fonts[0] if project.style.fonts else "DejaVu Sans"),
            fonts_dir=str(config.render.fonts_dir),
            card_count=sum(len(t.captions) for t in cap_tracks),
            word_count=cap_words,
        ),
        audio=AudioTrackSpec(
            voice_path=voice_path,
            voice_duration=voice_dur,
            music_mood=project.style.music_mood or "documentary",
            ducking_mode=duck_mode,
            target_lufs=preset.target_lufs,
            target_tp_db=preset.target_tp_db,
        ),
        warnings=list(caps.warnings),
    )
