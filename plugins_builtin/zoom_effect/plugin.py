"""Built-in zoom_effect plugin returning real FFmpeg zoompan filter fragments."""

from __future__ import annotations


def build_filter(
    start_zoom: float = 1.0,
    end_zoom: float = 1.15,
    duration: float = 3.0,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
) -> str:
    """Build a center-locked FFmpeg 'zoompan' filter expression."""
    total_frames = max(1, int(round(float(duration) * int(fps))))
    z0 = max(1.0, float(start_zoom))
    z1 = max(1.0, float(end_zoom))
    step = (z1 - z0) / total_frames
    w = max(16, int(width))
    h = max(16, int(height))
    z_expr = f"{z0:.4f}+{step:.6f}*on"
    return (
        f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d=1:s={w}x{h}:fps={int(fps)}"
    )
