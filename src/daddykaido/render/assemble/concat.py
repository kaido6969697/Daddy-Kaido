"""Lossless / frame-accurate segment concatenation via FFmpeg `-f concat -safe 0` demuxer with duration verification."""

from __future__ import annotations

import shutil
from pathlib import Path

from daddykaido.errors import RenderError
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.media.probe import probe_media
from daddykaido.render.escape import escape_concat_demuxer_path


def write_concat_manifest(segment_paths: list[Path], manifest_path: Path) -> Path:
    """Write a safe `-f concat -safe 0` file list using `escape_concat_demuxer_path`."""
    if not segment_paths:
        raise RenderError("Cannot build concat manifest for zero segments.")
    lines = [escape_concat_demuxer_path(p.resolve()) for p in segment_paths]
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path


def concat_video_segments(
    segment_paths: list[Path],
    output_path: Path,
    *,
    expected_duration: float,
    fps: float,
    work_dir: Path,
) -> tuple[Path, float]:
    """Concatenate identically-encoded segment MP4s via `-c copy` and verify probed duration within tolerance."""
    if not segment_paths:
        raise RenderError("No rendered segment MP4s provided for concatenation.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if len(segment_paths) == 1:
        shutil.copy2(segment_paths[0], output_path)
        info = probe_media(output_path)
        return output_path, info.duration

    manifest = write_concat_manifest(segment_paths, work_dir / "concat_list.txt")
    tmp_out = output_path.with_suffix(".concat.tmp.mp4")
    run_ffmpeg(
        [
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(manifest),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(tmp_out),
        ],
        timeout_seconds=180.0,
    )
    tmp_out.replace(output_path)
    info = probe_media(output_path)
    tol = max(2.5 / max(1.0, fps), 0.12)
    if expected_duration > 0 and abs(info.duration - expected_duration) > tol:
        raise RenderError(
            f"Concatenated video duration ({info.duration:.3f}s) drifted from expected ({expected_duration:.3f}s) beyond {tol:.3f}s.",
            fix_hint="Verify all intermediate segments share identical fps, codec, SAR, and pixel format.",
        )
    return output_path, info.duration
