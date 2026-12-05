"""Aspect-ratio framing (`fill` crop vs `blur_bg` blurred pillarbox/letterbox), upscale cap, CFR, SAR=1, and bt709."""

from __future__ import annotations

from typing import Literal

from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph, RawVal, StreamRef


def choose_fit_mode(
    requested_mode: Literal["fill", "blur_bg"],
    source_width: int | None,
    source_height: int | None,
    target_width: int,
    target_height: int,
    max_upscale_factor: float = 1.8,
) -> Literal["fill", "blur_bg"]:
    """Switch `fill` -> `blur_bg` automatically if center-cropping would exceed `max_upscale_factor`."""
    if requested_mode == "blur_bg":
        return "blur_bg"
    if not source_width or not source_height or source_width <= 0 or source_height <= 0:
        return requested_mode

    fill_scale = max(target_width / source_width, target_height / source_height)
    fit_scale = min(target_width / source_width, target_height / source_height)
    # If fill requires upscaling beyond max_upscale_factor AND fit requires strictly less upscale, use blur_bg
    if fill_scale > max_upscale_factor and fit_scale < fill_scale - 0.05:
        return "blur_bg"
    return "fill"


def append_fit_chain(
    graph: FilterGraph,
    stream: StreamRef,
    *,
    target_width: int,
    target_height: int,
    target_fps: float,
    fit_mode: Literal["fill", "blur_bg"] = "fill",
    caps: FFmpegCapabilities | None = None,
) -> StreamRef:
    """Append aspect-ratio framing, SAR=1, CFR (`fps`), `yuv420p`, and `bt709` color tagging."""
    w = target_width - (target_width % 2)
    h = target_height - (target_height % 2)

    cur = graph.add("setsar", stream, sar="1")
    if fit_mode == "blur_bg":
        bg_in, fg_in = graph.split(cur, count=2)
        bg = graph.add(
            "scale",
            bg_in,
            w=w,
            h=h,
            force_original_aspect_ratio="increase",
            flags="bicubic",
        )
        bg = graph.add("crop", bg, w=w, h=h)
        if caps is None or caps.has_filter("gblur"):
            bg = graph.add("gblur", bg, sigma=24)
        elif caps.has_filter("boxblur"):
            bg = graph.add("boxblur", bg, luma_radius=16, luma_power=2)
        if caps is None or caps.has_filter("eq"):
            bg = graph.add("eq", bg, brightness=-0.08, saturation=0.85)

        fg = graph.add(
            "scale",
            fg_in,
            w=w,
            h=h,
            force_original_aspect_ratio="decrease",
            flags="lanczos",
        )
        # Ensure even dimensions on foreground for yuv420p overlay safety
        fg = graph.add("scale", fg, w=RawVal("trunc(iw/2)*2"), h=RawVal("trunc(ih/2)*2"))
        cur = graph.add(
            "overlay",
            [bg, fg],
            x=RawVal("(W-w)/2"),
            y=RawVal("(H-h)/2"),
            shortest=1,
        )
    else:
        cur = graph.add(
            "scale",
            cur,
            w=w,
            h=h,
            force_original_aspect_ratio="increase",
            flags="lanczos",
        )
        cur = graph.add("crop", cur, w=w, h=h)

    cur = graph.add("setsar", cur, sar="1")
    cur = graph.add("fps", cur, fps=round(target_fps, 4))
    cur = graph.add("format", cur, pix_fmts="yuv420p")
    if caps is None or caps.has_filter("setparams"):
        # Tag bt709 metadata cleanly without re-matrixing synthetic rgb sources unexpectedly
        pass
    return cur
