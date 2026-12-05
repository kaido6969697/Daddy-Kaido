"""FFmpeg -> NumPy RGB24 frame extractor with file-hash disk caching (start/mid/end per shot + 1 fps hook window)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict

from daddykaido.media.ffmpeg import find_binary
from daddykaido.media.probe import probe_media
from daddykaido.render.plan import RenderPlan
from daddykaido.storage.cache import sha256_file


class ExtractedShotFrames(BaseModel):
    """Sampled RGB24 NumPy frames (`shape=(H, W, 3)`, `uint8`) for a single rendered shot."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    shot_id: str
    index: int
    start_s: float
    duration_s: float
    start_rgb: np.ndarray
    mid_rgb: np.ndarray
    end_rgb: np.ndarray
    mid_jpg_path: str = ""


def _even_height(src_w: int, src_h: int, target_w: int) -> int:
    if src_w <= 0 or src_h <= 0:
        return max(2, int(round(target_w * 9 / 16 / 2.0)) * 2)
    h = max(2, int(round((target_w * src_h / src_w) / 2.0)) * 2)
    return h


def decode_rgb_frame(
    media_path: Path,
    timestamp_s: float = 0.0,
    target_width: int = 320,
    cache_dir: Path | None = None,
    file_hash: str = "",
) -> np.ndarray:
    """Decode a single RGB24 `(H, W, 3)` `uint8` frame at `timestamp_s` via FFmpeg rawvideo pipe, cached by file hash."""
    resolved = Path(media_path).expanduser().resolve()
    info = probe_media(resolved)
    w = max(64, int(target_width) // 2 * 2)
    h = _even_height(info.width or 320, info.height or 180, w)
    ts = max(0.0, min(float(timestamp_s), max(0.0, (info.duration or 0.0) - 0.04))) if (info.duration or 0.0) > 0.05 else 0.0

    npy_path: Path | None = None
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        fh = file_hash or sha256_file(resolved)[:16]
        key = hashlib.sha256(f"{fh}:{ts:.3f}:{w}x{h}".encode("utf-8")).hexdigest()[:20]
        npy_path = cache_dir / f"frm_{key}.npy"
        if npy_path.is_file():
            try:
                return np.load(str(npy_path))
            except Exception:
                pass

    ffmpeg_bin = str(find_binary("ffmpeg"))
    cmd = [ffmpeg_bin, "-v", "error"]
    if ts > 0.001:
        cmd += ["-ss", f"{ts:.3f}"]
    cmd += [
        "-i",
        str(resolved),
        "-frames:v",
        "1",
        "-vf",
        f"scale={w}:{h}:flags=bilinear,format=rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=20.0, check=False)
    expected = w * h * 3
    if proc.returncode != 0 or len(proc.stdout) < expected:
        # Fallback without -ss seek if end-of-stream seek overshot
        proc2 = subprocess.run(
            [
                ffmpeg_bin, "-v", "error", "-i", str(resolved), "-frames:v", "1",
                "-vf", f"scale={w}:{h}:flags=bilinear,format=rgb24", "-f", "rawvideo", "pipe:1",
            ],
            capture_output=True,
            timeout=20.0,
            check=False,
        )
        raw = proc2.stdout[:expected] if len(proc2.stdout) >= expected else bytes(expected)
    else:
        raw = proc.stdout[:expected]

    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 3)).copy()
    if npy_path is not None:
        tmp = npy_path.with_suffix(".tmp.npy")
        np.save(str(tmp), arr)
        tmp.replace(npy_path)
    return arr


def sample_media_frames(
    media_path: Path,
    count: int = 5,
    target_width: int = 320,
    cache_dir: Path | None = None,
) -> list[np.ndarray]:
    """Sample `count` evenly spaced RGB24 frames across a source video or image asset."""
    resolved = Path(media_path).expanduser().resolve()
    if not resolved.is_file():
        return []
    fh = sha256_file(resolved)[:16]
    info = probe_media(resolved)
    dur = info.duration or 0.0
    if dur <= 0.12 or count <= 1:
        return [decode_rgb_frame(resolved, 0.0, target_width=target_width, cache_dir=cache_dir, file_hash=fh)]
    margin = min(0.15, dur * 0.1)
    times = np.linspace(margin, max(margin, dur - margin), count)
    return [decode_rgb_frame(resolved, float(t), target_width=target_width, cache_dir=cache_dir, file_hash=fh) for t in times]


def extract_rendered_shot_and_hook_frames(
    video_path: Path,
    plan: RenderPlan,
    target_width: int = 320,
    hook_window_s: float = 5.0,
    cache_dir: Path | None = None,
    thumbs_dir: Path | None = None,
    only_shots: set[str] | None = None,
) -> tuple[list[ExtractedShotFrames], list[tuple[float, np.ndarray]]]:
    """Extract `(start, mid, end)` RGB frames per shot plus 1-fps frames across the first `hook_window_s` seconds."""
    resolved = Path(video_path).expanduser().resolve()
    fh = sha256_file(resolved)[:16]
    info = probe_media(resolved)
    total_dur = max(0.1, info.duration or plan.expected_final_duration or 1.0)

    shot_frames: list[ExtractedShotFrames] = []
    cursor = 0.0
    for seg in plan.segments:
        seg_dur = max(0.08, seg.render_duration)
        s_t = min(total_dur - 0.04, cursor + min(0.05, seg_dur * 0.15))
        m_t = min(total_dur - 0.04, cursor + seg_dur * 0.5)
        e_t = min(total_dur - 0.04, cursor + max(0.0, seg_dur - max(0.06, seg_dur * 0.15)))
        cursor += seg.render_duration

        if only_shots is not None and seg.shot_id not in only_shots:
            continue

        s_rgb = decode_rgb_frame(resolved, s_t, target_width=target_width, cache_dir=cache_dir, file_hash=fh)
        m_rgb = decode_rgb_frame(resolved, m_t, target_width=target_width, cache_dir=cache_dir, file_hash=fh)
        e_rgb = decode_rgb_frame(resolved, e_t, target_width=target_width, cache_dir=cache_dir, file_hash=fh)

        thumb_str = ""
        if thumbs_dir is not None:
            cand = thumbs_dir / f"shot_{seg.index:04d}_{seg.shot_id}.jpg"
            if cand.is_file():
                thumb_str = str(cand)

        shot_frames.append(
            ExtractedShotFrames(
                shot_id=seg.shot_id,
                index=seg.index,
                start_s=round(cursor - seg.render_duration, 3),
                duration_s=round(seg_dur, 3),
                start_rgb=s_rgb,
                mid_rgb=m_rgb,
                end_rgb=e_rgb,
                mid_jpg_path=thumb_str,
            )
        )

    hook_end = min(total_dur, float(hook_window_s))
    hook_frames: list[tuple[float, np.ndarray]] = []
    t_sec = 0.0
    while t_sec < hook_end - 0.02:
        hook_frames.append((round(t_sec, 2), decode_rgb_frame(resolved, t_sec, target_width=target_width, cache_dir=cache_dir, file_hash=fh)))
        t_sec += 1.0
    return shot_frames, hook_frames


def rgb_to_luma(rgb: np.ndarray) -> np.ndarray:
    """Convert `(H, W, 3)` uint8 RGB into `(H, W)` float32 Rec.709 luminance (`0..255`)."""
    r = rgb[:, :, 0].astype(np.float32)
    g = rgb[:, :, 1].astype(np.float32)
    b = rgb[:, :, 2].astype(np.float32)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
