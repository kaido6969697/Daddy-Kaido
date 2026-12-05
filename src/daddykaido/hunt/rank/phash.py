"""Perceptual 64-bit dHash via FFmpeg rawvideo gray8 pipe into NumPy (zero Pillow / OpenCV dependency)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from daddykaido.errors import MediaError
from daddykaido.media.ffmpeg import find_binary


def decode_gray_raster(path: Path | str, width: int = 9, height: int = 8, timeout_s: float = 15.0) -> np.ndarray:
    """Decode the first frame of an image or video into a `(height, width)` uint8 grayscale NumPy array via FFmpeg."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        raise MediaError(f"Preview file not found for dHash: '{target}'.")

    ffmpeg_bin = str(find_binary("ffmpeg"))
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(target),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:{height}:flags=bilinear,format=gray",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout_s, check=False)
    expected = width * height
    if proc.returncode != 0 or len(proc.stdout) < expected:
        raise MediaError(
            f"FFmpeg gray decode failed on '{target}' (got {len(proc.stdout)}/{expected} bytes).",
            fix_hint="Verify the preview image/video frame is valid.",
        )
    arr = np.frombuffer(proc.stdout[:expected], dtype=np.uint8).reshape((height, width))
    return arr


def compute_dhash_from_gray(gray_9x8: np.ndarray) -> str:
    """Compute a 64-bit horizontal gradient difference hash (16-char lowercase hex) from an 8x9 grayscale array."""
    if gray_9x8.shape != (8, 9):
        raise ValueError(f"Expected (8, 9) array for 64-bit dHash, got {gray_9x8.shape}")
    diff = gray_9x8[:, 1:] > gray_9x8[:, :-1]  # shape (8, 8) booleans
    bits = diff.flatten()
    val = 0
    for bit in bits:
        val = (val << 1) | (1 if bool(bit) else 0)
    return f"{val:016x}"


def compute_dhash_file(path: Path | str) -> str:
    """Decode `path` via FFmpeg into a 9x8 gray raster and return its 16-hex-char 64-bit dHash."""
    gray = decode_gray_raster(path, width=9, height=8)
    return compute_dhash_from_gray(gray)


def hamming_distance_hex(hash_a: str, hash_b: str) -> int:
    """Compute bit-level Hamming distance (0..64) between two 64-bit hex dHashes."""
    a = hash_a.strip().lower()
    b = hash_b.strip().lower()
    if len(a) != 16 or len(b) != 16:
        return 64
    try:
        xor_val = int(a, 16) ^ int(b, 16)
    except ValueError:
        return 64
    return xor_val.bit_count()


def is_near_duplicate(hash_a: str, hash_b: str, max_distance: int = 10) -> bool:
    """Return True when two dHashes are within `max_distance` bits of each other."""
    if not hash_a or not hash_b:
        return False
    return hamming_distance_hex(hash_a, hash_b) <= max_distance
