"""Hardware encoder runtime probe (`h264_nvenc`, `h264_qsv`, `h264_videotoolbox`, `h264_vaapi`) with automatic `libx264` fallback."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

from daddykaido.media.ffmpeg import find_binary
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.presets import ExportPreset

HW_H264_CANDIDATES: tuple[str, ...] = (
    "h264_videotoolbox",
    "h264_nvenc",
    "h264_qsv",
    "h264_vaapi",
)

HW_HEVC_CANDIDATES: tuple[str, ...] = (
    "hevc_videotoolbox",
    "hevc_nvenc",
)


@dataclass(frozen=True)
class SelectedEncoder:
    """Resolved video encoder name + CLI flag builder for intermediate or final encoding."""

    name: str
    is_hardware: bool

    def video_args(self, preset: ExportPreset, intermediate: bool = False) -> list[str]:
        """Build deterministic FFmpeg `-c:v ...` arguments matching the segment or final pass."""
        gop = str(preset.gop_frames())
        crf = 15 if intermediate and not preset.is_draft else preset.crf
        x_preset = "veryfast" if intermediate and not preset.is_draft else preset.x264_preset

        if self.name == "libx264":
            return [
                "-c:v",
                "libx264",
                "-preset",
                x_preset,
                "-crf",
                str(crf),
                "-profile:v",
                preset.profile,
                "-pix_fmt",
                preset.pix_fmt,
                "-g",
                gop,
                "-keyint_min",
                gop,
                "-sc_threshold",
                "0",
            ]
        if self.name == "libx265":
            return [
                "-c:v",
                "libx265",
                "-preset",
                x_preset,
                "-crf",
                str(crf + 3),
                "-pix_fmt",
                preset.pix_fmt,
                "-g",
                gop,
            ]
        if "nvenc" in self.name:
            return [
                "-c:v",
                self.name,
                "-preset",
                "p4",
                "-cq",
                str(crf),
                "-pix_fmt",
                preset.pix_fmt,
                "-g",
                gop,
            ]
        if "videotoolbox" in self.name:
            kbps = 12000 if preset.width >= 1920 else (6000 if preset.height >= 1920 else 2500)
            return ["-c:v", self.name, "-b:v", f"{kbps}k", "-pix_fmt", preset.pix_fmt, "-g", gop]
        return ["-c:v", self.name, "-pix_fmt", preset.pix_fmt, "-g", gop]


def probe_encoder_usable(encoder_name: str, ffmpeg_path: str | None = None) -> bool:
    """Run a 1-frame lavfi null-mux smoke test to verify hardware driver/device availability."""
    try:
        ff = ffmpeg_path or str(find_binary("ffmpeg"))
        cmd = [
            ff,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=128x128:r=10:d=0.1",
            "-frames:v",
            "1",
            "-c:v",
            encoder_name,
            "-pix_fmt",
            "yuv420p",
            "-f",
            "null",
            "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=6, check=False)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def select_video_encoder(
    caps: FFmpegCapabilities,
    preset: ExportPreset,
    prefer_hw: bool = False,
) -> SelectedEncoder:
    """Choose a working hardware encoder when requested & verified, else fall back cleanly to `libx264`."""
    if prefer_hw and not caps.is_termux:
        candidates = HW_HEVC_CANDIDATES if preset.video_codec == "hevc" else HW_H264_CANDIDATES
        for cand in candidates:
            if caps.has_encoder(cand) and probe_encoder_usable(cand, caps.ffmpeg_path or None):
                return SelectedEncoder(name=cand, is_hardware=True)

    if preset.video_codec == "hevc" and caps.has_encoder("libx265"):
        return SelectedEncoder(name="libx265", is_hardware=False)
    if caps.has_encoder("libx264"):
        return SelectedEncoder(name="libx264", is_hardware=False)
    return SelectedEncoder(name="mpeg4", is_hardware=False)
