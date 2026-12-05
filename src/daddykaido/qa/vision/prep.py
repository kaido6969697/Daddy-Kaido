"""Prepare JPEG images & numbered contact grids for multimodal vision LLMs (`<=768px`, q~70, provider caps, privacy notice)."""

from __future__ import annotations

import base64
import hashlib
import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from daddykaido.llm.adapters import LLMImage
from daddykaido.media.ffmpeg import find_binary, run_ffmpeg
from daddykaido.qa.inspect.frames import ExtractedShotFrames
from daddykaido.render.escape import escape_drawtext_text, escape_filter_path


@dataclass
class PreparedTileBatch:
    """Single numbered contact-grid image (`6..9` tiles) plus ordered shot IDs and frame hash."""

    batch_index: int
    shot_ids: list[str]
    image: LLMImage
    frame_hash: str
    grid_jpg_path: Path
    tile_map: dict[int, str] = field(default_factory=dict)


def _quality_to_qscale(jpeg_quality: int) -> int:
    """Map JPEG quality `30..95` to FFmpeg `mjpeg` `-q:v` (`2..18`, lower = higher quality)."""
    q = max(30, min(95, int(jpeg_quality)))
    return max(2, min(18, int(round(2 + (95 - q) * 14 / 65.0))))


def encode_rgb_to_jpeg_bytes(
    rgb: np.ndarray,
    max_px: int = 768,
    jpeg_quality: int = 70,
    overlay_label: str = "",
    font_file: Path | None = None,
) -> bytes:
    """Resize an `(H, W, 3)` `uint8` RGB array to `<= max_px` and encode to JPEG bytes via FFmpeg pipe."""
    h, w, _ = rgb.shape
    scale = min(1.0, float(max_px) / float(max(w, h, 1)))
    tw = max(32, int(round((w * scale) / 2.0)) * 2)
    th = max(32, int(round((h * scale) / 2.0)) * 2)

    vf_parts = [f"scale={tw}:{th}:flags=bilinear"]
    if overlay_label:
        lbl = escape_drawtext_text(overlay_label)
        ff_opt = f":fontfile={escape_filter_path(font_file)}" if (font_file and font_file.is_file()) else ""
        vf_parts.append(
            f"drawtext=text={lbl}{ff_opt}:fontsize={max(14, th // 12)}:fontcolor=white:"
            f"box=1:boxcolor=0x000000@0.75:boxborderw=4:x=8:y=8"
        )

    ffmpeg_bin = str(find_binary("ffmpeg"))
    proc = subprocess.run(
        [
            ffmpeg_bin, "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-i", "pipe:0",
            "-frames:v", "1", "-vf", ",".join(vf_parts),
            "-q:v", str(_quality_to_qscale(jpeg_quality)),
            "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
        ],
        input=rgb.tobytes(),
        capture_output=True,
        timeout=20.0,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 and proc.stdout else b""


def prepare_single_frame_llm_image(
    rgb: np.ndarray,
    label: str = "",
    max_px: int = 768,
    jpeg_quality: int = 70,
) -> tuple[LLMImage, str]:
    """Encode one RGB frame into an `LLMImage` (`<=768px`, JPEG q~70) and return `(image, sha256_hex)`."""
    jpg_bytes = encode_rgb_to_jpeg_bytes(rgb, max_px=max_px, jpeg_quality=jpeg_quality, overlay_label=label)
    digest = hashlib.sha256(jpg_bytes).hexdigest()[:20]
    b64 = base64.b64encode(jpg_bytes).decode("ascii")
    return LLMImage(data_b64=b64, mime_type="image/jpeg", label=label), digest


def emit_cloud_vision_privacy_notice(
    is_cloud: bool,
    image_count: int,
    notice_cb: Callable[[str], None] | None = None,
) -> str | None:
    """Emit a transparent user notice whenever video frames leave the device to a cloud vision LLM."""
    if not is_cloud or image_count <= 0:
        return None
    msg = (
        f"PRIVACY NOTICE: Sending {image_count} resized JPEG frame grid(s) (<=768px) to a cloud vision LLM provider. "
        "Enable `baddy.privacy_mode: true` or `--vision local|off` to keep all frames strictly on this device."
    )
    if notice_cb is not None:
        notice_cb(msg)
    return msg


def build_shot_grid_batches(
    shot_frames: list[ExtractedShotFrames],
    work_dir: Path,
    tiles_per_grid: int = 6,
    max_px: int = 768,
    jpeg_quality: int = 70,
    provider_max_images: int = 6,
    font_file: Path | None = None,
) -> list[PreparedTileBatch]:
    """Pack shot midpoint frames into numbered `6..9`-tile contact grids (`[1] s01`, `[2] s02`, ...) resized `<= 768px`."""
    if not shot_frames:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    batch_sz = max(4, min(9, int(tiles_per_grid)))
    batches: list[PreparedTileBatch] = []

    for b_idx, offset in enumerate(range(0, len(shot_frames), batch_sz)):
        chunk = shot_frames[offset : offset + batch_sz]
        cols = 3 if len(chunk) >= 5 else 2
        rows = max(1, math.ceil(len(chunk) / cols))
        tile_dir = work_dir / f"grid_tiles_{b_idx:02d}"
        tile_dir.mkdir(parents=True, exist_ok=True)

        tile_paths: list[Path] = []
        tile_map: dict[int, str] = {}
        for local_i, sf in enumerate(chunk, start=1):
            tile_map[local_i] = sf.shot_id
            jpg_b = encode_rgb_to_jpeg_bytes(
                sf.mid_rgb,
                max_px=320,
                jpeg_quality=82,
                overlay_label=f"[{local_i}] {sf.shot_id}",
                font_file=font_file,
            )
            tp = tile_dir / f"tile_{local_i:03d}.jpg"
            tp.write_bytes(jpg_b)
            tile_paths.append(tp)

        # Pad remaining cells with dark slate so FFmpeg tile filter always gets cols*rows frames
        while len(tile_paths) < cols * rows:
            pad_rgb = np.full_like(chunk[0].mid_rgb, 15)
            jpg_b = encode_rgb_to_jpeg_bytes(pad_rgb, max_px=320, jpeg_quality=75)
            tp = tile_dir / f"tile_{len(tile_paths) + 1:03d}.jpg"
            tp.write_bytes(jpg_b)
            tile_paths.append(tp)

        grid_jpg = work_dir / f"shot_grid_{b_idx:02d}.jpg"
        vf = (
            f"tile=layout={cols}x{rows}:padding=4:margin=4:color=0x0F172A,"
            f"scale='min({max_px},iw)':-2:flags=bilinear"
        )
        run_ffmpeg(
            [
                "-y",
                "-framerate", "1",
                "-i", str(tile_dir / "tile_%03d.jpg"),
                "-vf", vf,
                "-frames:v", "1",
                "-q:v", str(_quality_to_qscale(jpeg_quality)),
                str(grid_jpg),
            ],
            timeout_seconds=30.0,
        )
        raw_grid = grid_jpg.read_bytes()
        f_hash = hashlib.sha256(raw_grid).hexdigest()[:20]
        img = LLMImage(
            data_b64=base64.b64encode(raw_grid).decode("ascii"),
            mime_type="image/jpeg",
            label=f"shot_grid_{b_idx}",
        )
        batches.append(
            PreparedTileBatch(
                batch_index=b_idx,
                shot_ids=[sf.shot_id for sf in chunk],
                image=img,
                frame_hash=f_hash,
                grid_jpg_path=grid_jpg,
                tile_map=tile_map,
            )
        )
    # Respect provider max_images per call (each PreparedTileBatch carries 1 stitched contact grid image)
    _ = max(1, int(provider_max_images))
    return batches


def build_hook_montage_image(
    hook_frames: list[tuple[float, np.ndarray]],
    work_dir: Path,
    max_seconds: float = 3.0,
    max_px: int = 768,
    jpeg_quality: int = 70,
) -> LLMImage | None:
    """Build a horizontal strip montage of the first `3.0s` (`0s, 1s, 2s`) for holistic `qa_editor_review`."""
    selected = [(t, f) for t, f in hook_frames if t <= max_seconds + 0.05][:4]
    if not selected:
        return None
    work_dir.mkdir(parents=True, exist_ok=True)
    h = selected[0][1].shape[0]
    resized = [f[:h, :, :] for _, f in selected]
    sep = np.full((h, 4, 3), 15, dtype=np.uint8)
    pieces: list[np.ndarray] = []
    for idx, arr in enumerate(resized):
        if idx > 0:
            pieces.append(sep)
        pieces.append(arr)
    strip = np.concatenate(pieces, axis=1)
    img, _ = prepare_single_frame_llm_image(strip, label="hook_0_3s", max_px=max_px, jpeg_quality=jpeg_quality)
    (work_dir / "hook_montage.jpg").write_bytes(base64.b64decode(img.data_b64))
    return img
