"""Typed media file prober powered by ffprobe JSON output (with automatic `ffmpeg -i` stderr fallback)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from daddykaido.errors import MediaError
from daddykaido.media.ffmpeg import ffmpeg_install_hint, find_binary

_FF_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_FF_VIDEO_RE = re.compile(r"Stream #.*Video:\s*([a-zA-Z0-9_]+).*?,\s*(\d{2,5})x(\d{2,5})\b")
_FF_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_FF_AUDIO_RE = re.compile(r"Stream #.*Audio:\s*([a-zA-Z0-9_]+)")


class MediaProbeResult(BaseModel):
    """Typed media file metadata extracted via ffprobe (or `ffmpeg -i` fallback)."""

    path: str
    duration: float = 0.0
    fps: float = 0.0
    width: int = 0
    height: int = 0
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_channels: int = 0
    has_video: bool = False
    has_audio: bool = False

    @property
    def resolution(self) -> tuple[int, int]:
        return (self.width, self.height)


def _parse_rational_fps(raw_rate: str) -> float:
    if not raw_rate or raw_rate in ("0/0", "N/A"):
        return 0.0
    if "/" in raw_rate:
        num_s, den_s = raw_rate.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            return round(num / den, 4) if den != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(raw_rate), 4)
    except ValueError:
        return 0.0


def _probe_via_ffmpeg_stderr(target: Path, timeout_seconds: float = 30.0) -> MediaProbeResult:
    """Fallback prober using `ffmpeg -hide_banner -i <file>` when standalone `ffprobe` is absent."""
    ffmpeg_bin = find_binary("ffmpeg")
    try:
        proc = subprocess.run(
            [str(ffmpeg_bin), "-hide_banner", "-i", str(target)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_seconds, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"ffmpeg probe timed out on '{target}'.", fix_hint="Verify the media file is not corrupted.") from exc
    except OSError as exc:
        raise MediaError(f"Failed to launch ffmpeg: {exc}", fix_hint=ffmpeg_install_hint()) from exc

    stderr = proc.stderr or ""
    if "Invalid data found when processing input" in stderr or ("Stream #" not in stderr):
        raise MediaError(
            f"Media probe failed on '{target}': invalid or unrecognized container.",
            fix_hint="Verify the file is a valid audio/video/image container.",
        )

    duration = 0.0
    dur_m = _FF_DURATION_RE.search(stderr)
    if dur_m:
        duration = round(int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + float(dur_m.group(3)), 4)

    has_video, has_audio = False, False
    width = height = audio_channels = 0
    fps = 0.0
    vcodec: str | None = None
    acodec: str | None = None

    vid_m = _FF_VIDEO_RE.search(stderr)
    if vid_m:
        has_video = True
        vcodec = vid_m.group(1)
        width, height = int(vid_m.group(2)), int(vid_m.group(3))
        for line in stderr.splitlines():
            if "Video:" in line:
                fps_m = _FF_FPS_RE.search(line)
                if fps_m:
                    fps = round(float(fps_m.group(1)), 4)
                break

    aud_m = _FF_AUDIO_RE.search(stderr)
    if aud_m:
        has_audio = True
        acodec = aud_m.group(1)
        audio_channels = 1 if "mono" in stderr.lower() else 2

    return MediaProbeResult(
        path=str(target), duration=duration, fps=fps, width=width, height=height,
        video_codec=vcodec, audio_codec=acodec, audio_channels=audio_channels,
        has_video=has_video, has_audio=has_audio,
    )


def probe_media(path: Path | str, timeout_seconds: float = 30.0) -> MediaProbeResult:
    """Probe a media file with `ffprobe` (or `ffmpeg -i` fallback) and return a typed `MediaProbeResult`."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        raise MediaError(
            f"Media file not found for probing: '{target}'.",
            fix_hint="Check the asset file path on disk.",
        )

    try:
        ffprobe_bin = find_binary("ffprobe")
    except MediaError:
        return _probe_via_ffmpeg_stderr(target, timeout_seconds=timeout_seconds)

    cmd = [
        str(ffprobe_bin), "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(target),
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout_seconds, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"ffprobe timed out on '{target}'.", fix_hint="Verify the media file is not corrupted.") from exc
    except OSError as exc:
        raise MediaError(f"Failed to launch ffprobe: {exc}", fix_hint=ffmpeg_install_hint()) from exc

    if proc.returncode != 0:
        raise MediaError(
            f"ffprobe failed on '{target}': {proc.stderr.strip()}",
            fix_hint="Verify the file is a valid audio/video/image container.",
        )

    try:
        payload: dict[str, Any] = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError(f"Invalid JSON returned by ffprobe: {exc.msg}") from exc

    fmt = payload.get("format") or {}
    streams = payload.get("streams") or []
    duration = max(0.0, float(fmt["duration"])) if fmt.get("duration") is not None else 0.0

    width = height = audio_channels = 0
    fps = 0.0
    video_codec: str | None = None
    audio_codec: str | None = None
    has_video = has_audio = False

    for stream in streams:
        if not isinstance(stream, dict):
            continue
        ctype = stream.get("codec_type")
        if ctype == "video" and not has_video:
            has_video = True
            video_codec = stream.get("codec_name")
            width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
            fps = _parse_rational_fps(str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/0"))
            if duration == 0.0 and stream.get("duration"):
                duration = max(0.0, float(stream["duration"]))
        elif ctype == "audio" and not has_audio:
            has_audio = True
            audio_codec = stream.get("codec_name")
            audio_channels = int(stream.get("channels") or 0)
            if duration == 0.0 and stream.get("duration"):
                duration = max(0.0, float(stream["duration"]))

    return MediaProbeResult(
        path=str(target), duration=round(duration, 4), fps=fps, width=width, height=height,
        video_codec=video_codec, audio_codec=audio_codec, audio_channels=audio_channels,
        has_video=has_video, has_audio=has_audio,
    )
