"""StyleBible visual match scorer decoding small 32x32 RGB24 preview rasters via FFmpeg into NumPy (top-K candidates only)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
import numpy as np

from daddykaido.brain.style.bible import ExtendedStyleBible
from daddykaido.hunt.models import Candidate
from daddykaido.hunt.rank.phash import compute_dhash_file
from daddykaido.media.ffmpeg import find_binary


def _hex_to_rgb01(hex_str: str) -> np.ndarray:
    h = hex_str.strip().lstrip("#")
    if len(h) != 6:
        return np.array([0.5, 0.5, 0.5], dtype=np.float32)
    return np.array([int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0], dtype=np.float32)


def decode_rgb_preview_32(path: Path | str, size: int = 32, timeout_s: float = 15.0) -> np.ndarray | None:
    """Decode first frame of `path` into a `(size, size, 3)` float32 [0..1] RGB array via FFmpeg rawvideo pipe."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return None
    try:
        ffmpeg_bin = str(find_binary("ffmpeg"))
    except Exception:
        return None
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(target),
        "-frames:v",
        "1",
        "-vf",
        f"scale={size}:{size}:flags=bilinear,format=rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout_s, check=False)
    expected = size * size * 3
    if proc.returncode != 0 or len(proc.stdout) < expected:
        return None
    raw = np.frombuffer(proc.stdout[:expected], dtype=np.uint8).reshape((size, size, 3))
    return raw.astype(np.float32) / 255.0


def score_rgb_against_style(rgb: np.ndarray, style: ExtendedStyleBible | None) -> tuple[float, str]:
    """Compare mean brightness, contrast, saturation, and palette distance against ExtendedStyleBible -> `[0, 1]`."""
    if style is None:
        return (0.65, "style=0.65 (default neutral)")

    # Perceived luminance Y = 0.2126 R + 0.7152 G + 0.0722 B
    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    mean_b = float(np.mean(luma))
    std_c = float(np.std(luma))

    cmax = np.max(rgb, axis=2)
    cmin = np.min(rgb, axis=2)
    sat = np.where(cmax > 1e-4, (cmax - cmin) / np.maximum(cmax, 1e-4), 0.0)
    mean_s = float(np.mean(sat))

    # Map StyleBible color_grade targets to expected natural frame statistics
    target_b = float(np.clip(0.45 + style.color_grade.brightness, 0.15, 0.85))
    if "dark" in style.preset_name or "noir" in style.preset_name:
        target_b = min(target_b, 0.34)
    elif "bright" in style.preset_name or "clean" in style.preset_name:
        target_b = max(target_b, 0.56)

    target_c = float(np.clip(0.20 * style.color_grade.contrast, 0.08, 0.35))
    target_s = float(np.clip(0.42 * style.color_grade.saturation, 0.05, 0.85))

    b_sim = max(0.0, 1.0 - abs(mean_b - target_b) * 1.45)
    c_sim = max(0.0, 1.0 - abs(std_c - target_c) * 2.20)
    s_sim = max(0.0, 1.0 - abs(mean_s - target_s) * 1.35)

    # Palette distance: average minimum Euclidean RGB distance from pixels to style palette colors
    pal_vecs = np.stack([_hex_to_rgb01(hx) for hx in (style.palette or ["#111827", "#F9FAFB"])], axis=0)  # (P, 3)
    flat_px = rgb.reshape((-1, 3))  # (N, 3)
    dists = np.linalg.norm(flat_px[:, None, :] - pal_vecs[None, :, :], axis=2)  # (N, P)
    min_dist = float(np.mean(np.min(dists, axis=1)))
    pal_sim = max(0.0, 1.0 - (min_dist / 1.15))

    score = round(float(np.clip(0.32 * b_sim + 0.22 * c_sim + 0.21 * s_sim + 0.25 * pal_sim, 0.0, 1.0)), 4)
    return (score, f"style={score:.2f} (luma={mean_b:.2f}, sat={mean_s:.2f})")


async def ensure_preview_cached(
    candidate: Candidate,
    preview_dir: Path,
    client: httpx.AsyncClient | None = None,
) -> Path | None:
    """Fetch or copy a small preview image/clip for `candidate` into `preview_dir` (for top-K & Phase 6 Vision)."""
    if candidate.preview_local_path and Path(candidate.preview_local_path).is_file():
        return Path(candidate.preview_local_path)

    url = candidate.preview_url.strip()
    if not url:
        return None
    preview_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{candidate.source}:{candidate.source_id}:{url}".encode("utf-8")).hexdigest()[:16]
    parsed = urlparse(url)
    ext = Path(unquote(parsed.path)).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".mp4"):
        ext = ".jpg"
    dest = preview_dir / f"prev_{candidate.source}_{digest}{ext}"
    if dest.is_file() and dest.stat().st_size > 32:
        return dest

    if parsed.scheme == "file":
        src_file = Path(unquote(parsed.path))
        if src_file.is_file():
            shutil.copyfile(src_file, dest)
            return dest
        return None

    if parsed.scheme in ("http", "https") and client is not None:
        try:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.content and len(resp.content) <= 8 * 1024 * 1024:
                tmp = dest.with_suffix(dest.suffix + ".tmp")
                tmp.write_bytes(resp.content)
                tmp.replace(dest)
                return dest
        except Exception:
            return None
    return None


async def enrich_top_k_style_and_phash(
    candidates: list[Candidate],
    style: ExtendedStyleBible | None,
    preview_dir: Path,
    top_k: int = 4,
    client: httpx.AsyncClient | None = None,
) -> dict[str, tuple[float, str]]:
    """Fetch previews for AT MOST the top-K candidates, computing both StyleBible fit and 64-bit dHash."""
    scores: dict[str, tuple[float, str]] = {}
    for idx, cand in enumerate(candidates):
        key = f"{cand.source}:{cand.source_id}"
        if idx >= max(0, top_k):
            scores[key] = (0.55, "style=0.55 (unprobed beyond top-K)")
            continue
        local_prev = await ensure_preview_cached(cand, preview_dir=preview_dir, client=client)
        if local_prev is None:
            scores[key] = (0.55, "style=0.55 (no preview)")
            continue
        cand.preview_local_path = str(local_prev)
        if not cand.phash:
            try:
                cand.phash = compute_dhash_file(local_prev)
            except Exception:
                pass
        rgb = decode_rgb_preview_32(local_prev)
        if rgb is None:
            scores[key] = (0.55, "style=0.55 (decode skipped)")
        else:
            scores[key] = score_rgb_against_style(rgb, style)
    return scores
