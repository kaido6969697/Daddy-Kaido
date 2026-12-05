"""Camera motion & sub-pixel jitter-free Ken Burns (`push_in`, `pull_out`, `pan_left`, `pan_right`, `drift`, `static`, `shake`).

Why `zoompan` jitters on stills & videos:
FFmpeg's `zoompan` quantizes crop coordinates to integer pixels at output resolution (`1x`), producing visible 1px stair-step wobble.
Our solution pre-scales to `2x` output resolution (`pre_w = 2*w`, `pre_h = 2*h`), applies frame-evaluated `scale(eval=frame)` + `crop`
with keyframed easing expressions in 2x space, and Lanczos-downscales back to `w x h` — achieving 0.5px sub-pixel smoothness on BOTH images and videos!
"""

from __future__ import annotations

from daddykaido.render.expr import Keyframe, compile_keyframes_ffmpeg
from daddykaido.render.filtergraph import FilterGraph, StreamRef

SUPPORTED_MOTIONS: tuple[str, ...] = (
    "push_in",
    "pull_out",
    "pan_left",
    "pan_right",
    "drift",
    "static",
    "shake",
)


def append_camera_motion(
    graph: FilterGraph,
    stream: StreamRef,
    *,
    motion: str,
    width: int,
    height: int,
    duration: float,
    intensity: float = 0.5,
    punch_in_scale: float = 1.0,
    oversample: int = 2,
) -> StreamRef:
    """Append sub-pixel smooth camera motion + optional emphasis `punch_in_scale` onto `stream`."""
    dur = max(0.05, float(duration))
    inten = max(0.0, min(1.0, float(intensity)))
    p_scale = max(1.0, float(punch_in_scale))

    if motion == "static" and p_scale <= 1.001:
        return stream

    # Keep oversample = 2x for <= 1080p, 2x capped at <= 4320p so 4K doesn't blow RAM on modest CPUs
    os_factor = 1 if max(width, height) >= 3840 else max(2, int(oversample))
    pre_w = (width * os_factor) - ((width * os_factor) % 2)
    pre_h = (height * os_factor) - ((height * os_factor) % 2)

    cur = graph.add("scale", stream, w=pre_w, h=pre_h, flags="lanczos")

    zoom_amp = 0.06 + 0.10 * inten  # 6% .. 16%
    pan_margin = 0.08 + 0.10 * inten  # 8% .. 18% extra canvas width/height

    if motion == "push_in":
        z_kfs = [
            Keyframe(0.0, 1.0 * p_scale, "ease_in_out"),
            Keyframe(dur, (1.0 + zoom_amp) * p_scale, "ease_in_out"),
        ]
        z_expr = compile_keyframes_ffmpeg(z_kfs)
        x_expr = f"(iw-{pre_w})/2"
        y_expr = f"(ih-{pre_h})/2"
    elif motion == "pull_out":
        z_kfs = [
            Keyframe(0.0, (1.0 + zoom_amp) * p_scale, "ease_in_out"),
            Keyframe(dur, 1.0 * p_scale, "ease_in_out"),
        ]
        z_expr = compile_keyframes_ffmpeg(z_kfs)
        x_expr = f"(iw-{pre_w})/2"
        y_expr = f"(ih-{pre_h})/2"
    elif motion in ("pan_left", "pan_right"):
        base_z = (1.0 + pan_margin) * p_scale
        z_expr = f"{base_z:.5f}"
        u_kfs = (
            [Keyframe(0.0, 1.0, "ease_in_out"), Keyframe(dur, 0.0, "ease_in_out")]
            if motion == "pan_left"
            else [Keyframe(0.0, 0.0, "ease_in_out"), Keyframe(dur, 1.0, "ease_in_out")]
        )
        u_expr = compile_keyframes_ffmpeg(u_kfs)
        x_expr = f"(iw-{pre_w})*({u_expr})"
        y_expr = f"(ih-{pre_h})/2"
    elif motion == "drift":
        z_kfs = [
            Keyframe(0.0, (1.0 + 0.03) * p_scale, "ease_in_out"),
            Keyframe(dur, (1.0 + 0.03 + 0.04 * inten) * p_scale, "ease_in_out"),
        ]
        u_kfs = [Keyframe(0.0, 0.35, "ease_in_out"), Keyframe(dur, 0.65, "ease_in_out")]
        z_expr = compile_keyframes_ffmpeg(z_kfs)
        u_expr = compile_keyframes_ffmpeg(u_kfs)
        x_expr = f"(iw-{pre_w})*({u_expr})"
        y_expr = f"(ih-{pre_h})*({u_expr})"
    elif motion == "shake":
        base_z = (1.06 + 0.04 * inten) * p_scale
        amp_px = max(2.0, pre_w * (0.008 + 0.014 * inten))
        z_expr = f"{base_z:.5f}"
        x_expr = f"clip((iw-{pre_w})/2+{amp_px:.2f}*sin(37*t)*exp(-2.2*t),0,iw-{pre_w})"
        y_expr = f"clip((ih-{pre_h})/2+{amp_px * 0.75:.2f}*cos(43*t)*exp(-2.2*t),0,ih-{pre_h})"
    else:
        # static + punch_in_scale > 1.0
        z_expr = f"{p_scale:.5f}"
        x_expr = f"(iw-{pre_w})/2"
        y_expr = f"(ih-{pre_h})/2"

    cur = graph.add(
        "scale",
        cur,
        w=f"trunc({pre_w}*({z_expr})/2)*2",
        h=f"trunc({pre_h}*({z_expr})/2)*2",
        eval="frame",
        flags="bicubic",
    )
    cur = graph.add("crop", cur, w=pre_w, h=pre_h, x=x_expr, y=y_expr)
    if os_factor > 1:
        cur = graph.add("scale", cur, w=width, h=height, flags="lanczos")
    cur = graph.add("setsar", cur, sar="1")
    return cur
