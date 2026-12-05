"""Visual contact sheet (`tile` filter), per-shot rendered thumbnails, and 540p final proxy for Phase 6 'Aankh'."""

from __future__ import annotations

import math
from pathlib import Path

from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.media.probe import probe_media
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import DrawtextVal, FilterGraph, PathVal
from daddykaido.render.plan import RenderPlan


def generate_shot_thumbnails(
    video_path: Path,
    plan: RenderPlan,
    thumbs_dir: Path,
) -> list[Path]:
    """Extract one representative JPEG thumbnail at the midpoint of every rendered shot."""
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    info = probe_media(video_path)
    total_d = max(0.1, info.duration)
    paths: list[Path] = []

    cursor = 0.0
    for seg in plan.segments:
        mid_t = min(max(0.0, total_d - 0.05), cursor + seg.render_duration * 0.5)
        cursor += seg.render_duration
        out_jpg = thumbs_dir / f"shot_{seg.index:04d}_{seg.shot_id}.jpg"
        run_ffmpeg(
            [
                "-y",
                "-ss",
                f"{mid_t:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=320:-2",
                "-q:v",
                "4",
                str(out_jpg),
            ],
            timeout_seconds=30.0,
        )
        paths.append(out_jpg)
    return paths


def generate_contact_sheet(
    video_path: Path,
    output_jpg: Path,
    *,
    cols: int = 4,
    rows: int = 5,
    thumb_width: int = 240,
    font_file: Path | None = None,
    caps: FFmpegCapabilities | None = None,
) -> Path | None:
    """Render an `N x M` timestamped visual contact sheet (`contact_sheet.jpg`) via FFmpeg `fps` + `tile`."""
    if caps is not None and not caps.has_filter("tile"):
        return None
    info = probe_media(video_path)
    dur = max(0.2, info.duration)
    total_cells = max(4, int(cols) * int(rows))
    sample_fps = max(0.05, total_cells / dur)

    g = FilterGraph()
    v = g.input_video(0)
    v = g.add("fps", v, fps=round(sample_fps, 4))
    v = g.add("scale", v, w=thumb_width, h=-2)
    if caps is None or caps.has_filter("drawtext"):
        dt_opts: dict[str, object] = {
            "text": DrawtextVal("f=%{n}"),
            "fontsize": max(11, thumb_width // 16),
            "fontcolor": "0xFFFFFF",
            "box": 1,
            "boxcolor": "0x000000@0.6",
            "x": "6",
            "y": "6",
        }
        if font_file is not None and font_file.is_file():
            dt_opts["fontfile"] = PathVal(font_file)
        v = g.add("drawtext", v, **dt_opts)
    v = g.add("tile", v, layout=f"{cols}x{rows}", padding=4, margin=4, color="0x0F172A")
    g.mark_output(v)

    output_jpg.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(video_path),
            "-filter_complex",
            g.compile(),
            *g.map_args(),
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(output_jpg),
        ],
        timeout_seconds=60.0,
    )
    return output_jpg if output_jpg.is_file() else None


def generate_540p_review_proxy(
    video_path: Path,
    output_mp4: Path,
) -> Path:
    """Generate a compact 540p H.264 + AAC review proxy of the finished MP4 for Phase 6 'Aankh'."""
    info = probe_media(video_path)
    w, h = info.width or 1080, info.height or 1920
    scale_expr = "scale=540:-2" if h >= w else "scale=-2:540"
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_mp4.with_suffix(".proxy.tmp.mp4")
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(video_path),
            "-vf",
            scale_expr,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(tmp),
        ],
        timeout_seconds=180.0,
    )
    tmp.replace(output_mp4)
    return output_mp4
