"""Built-in export presets (`shorts_1080p`, `youtube_1080p`, `youtube_4k`, `draft_540`) and Termux/weak-machine adaptation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from daddykaido.errors import RenderError


class ExportPreset(BaseModel):
    """Complete platform delivery specification for Phase 5 final mux and segment intermediates."""

    id: str
    name: str
    description: str = ""
    width: int = Field(..., ge=128, le=7680)
    height: int = Field(..., ge=128, le=7680)
    fps: float = Field(default=30.0, gt=0.0, le=240.0)
    video_codec: Literal["h264", "hevc"] = "h264"
    profile: str = "high"
    pix_fmt: str = "yuv420p"
    crf: int = Field(default=19, ge=0, le=51)
    x264_preset: str = "medium"
    gop_seconds: float = Field(default=2.0, gt=0.1, le=10.0)
    audio_codec: str = "aac"
    audio_bitrate_kbps: int = Field(default=192, ge=64, le=512)
    sample_rate: int = Field(default=48000, ge=16000, le=96000)
    channels: int = Field(default=2, ge=1, le=2)
    target_lufs: float = -14.0
    target_tp_db: float = -1.0
    faststart: bool = True
    is_draft: bool = False

    def gop_frames(self) -> int:
        return max(1, int(round(self.fps * self.gop_seconds)))

    def adapted_for_machine(self, weak_machine: bool = False, is_termux: bool = False) -> ExportPreset:
        """Apply Termux / low-RAM CPU-friendly tuning (`veryfast`, single-pass friendly settings)."""
        if not (weak_machine or is_termux):
            return self
        fast_preset = "ultrafast" if self.is_draft else "veryfast"
        updates: dict[str, object] = {"x264_preset": fast_preset}
        if is_termux and self.width > 1920 and not self.is_draft:
            # Avoid OOM on mobile SoCs when 4K wasn't explicitly forced on desktop
            updates["x264_preset"] = "ultrafast"
        return self.model_copy(update=updates)


BUILTIN_EXPORT_PRESETS: dict[str, ExportPreset] = {
    "shorts_1080p": ExportPreset(
        id="shorts_1080p",
        name="Vertical Shorts / Reels / TikTok 1080p",
        description="1080x1920 30fps H.264 High yuv420p CRF 19 +faststart, AAC 192k 48kHz, -14 LUFS / -1 dBTP.",
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        profile="high",
        pix_fmt="yuv420p",
        crf=19,
        x264_preset="medium",
        gop_seconds=2.0,
        audio_bitrate_kbps=192,
        sample_rate=48000,
        target_lufs=-14.0,
        target_tp_db=-1.0,
        faststart=True,
    ),
    "youtube_1080p": ExportPreset(
        id="youtube_1080p",
        name="YouTube Long-Form 1080p",
        description="1920x1080 30fps H.264 High yuv420p CRF 18 +faststart, AAC 192k 48kHz, -14 LUFS / -1 dBTP.",
        width=1920,
        height=1080,
        fps=30.0,
        video_codec="h264",
        profile="high",
        pix_fmt="yuv420p",
        crf=18,
        x264_preset="medium",
        gop_seconds=2.0,
        audio_bitrate_kbps=192,
        sample_rate=48000,
        target_lufs=-14.0,
        target_tp_db=-1.0,
        faststart=True,
    ),
    "youtube_4k": ExportPreset(
        id="youtube_4k",
        name="YouTube Master 4K UHD",
        description="3840x2160 30fps H.264/HEVC CRF 18 +faststart, AAC 256k 48kHz, -14 LUFS / -1 dBTP.",
        width=3840,
        height=2160,
        fps=30.0,
        video_codec="h264",
        profile="high",
        pix_fmt="yuv420p",
        crf=18,
        x264_preset="medium",
        gop_seconds=2.0,
        audio_bitrate_kbps=256,
        sample_rate=48000,
        target_lufs=-14.0,
        target_tp_db=-1.0,
        faststart=True,
    ),
    "draft_540": ExportPreset(
        id="draft_540",
        name="Fast Iteration Draft 540p",
        description="540x960 (or 960x540) ultrafast H.264 CRF 28 preview render (5-10x faster).",
        width=540,
        height=960,
        fps=30.0,
        video_codec="h264",
        profile="main",
        pix_fmt="yuv420p",
        crf=28,
        x264_preset="ultrafast",
        gop_seconds=2.0,
        audio_bitrate_kbps=128,
        sample_rate=48000,
        target_lufs=-14.0,
        target_tp_db=-1.0,
        faststart=True,
        is_draft=True,
    ),
}


def list_export_presets(extra: dict[str, ExportPreset] | None = None) -> list[ExportPreset]:
    """Return all built-in + plugin-registered export presets."""
    merged = dict(BUILTIN_EXPORT_PRESETS)
    if extra:
        merged.update(extra)
    return list(merged.values())


def resolve_export_preset(
    preset_id: str,
    project_width: int | None = None,
    project_height: int | None = None,
    project_fps: float | None = None,
    draft: bool = False,
    weak_machine: bool = False,
    is_termux: bool = False,
    extra: dict[str, ExportPreset] | None = None,
) -> ExportPreset:
    """Resolve an `ExportPreset` by ID, optionally adapting orientation for `draft_540` and machine limits."""
    merged = dict(BUILTIN_EXPORT_PRESETS)
    if extra:
        merged.update(extra)
    target_id = "draft_540" if draft and preset_id != "draft_540" else preset_id
    if target_id not in merged:
        raise RenderError(
            f"Unknown export preset '{target_id}'. Available: {', '.join(sorted(merged))}",
            fix_hint="Run 'daddykaido export presets' to inspect valid export preset IDs.",
        )
    preset = merged[target_id]
    # Keep draft_540 aligned with landscape projects if project is landscape
    if preset.is_draft and project_width and project_height and project_width > project_height:
        preset = preset.model_copy(update={"width": 960, "height": 540})
    elif preset.is_draft and project_width and project_height and project_width == project_height:
        preset = preset.model_copy(update={"width": 540, "height": 540})
    if project_fps and project_fps > 0:
        preset = preset.model_copy(update={"fps": float(project_fps)})
    return preset.adapted_for_machine(weak_machine=weak_machine, is_termux=is_termux)
