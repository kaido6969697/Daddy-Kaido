"""Programmatic motion-graphic shot generator (`text_card`, `number_counter`, `quote_card`, `abstract_loop`, `icon_scene`, `simple_diagram`, `location_card`/`map`, `missing_placeholder`).

Zero Pillow / OpenCV / Cairo — 100% FFmpeg `lavfi` (`color` + `drawbox` + `drawtext` + keyframed expressions).
"""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

from daddykaido.project.models import StyleBible
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.expr import Keyframe, compile_keyframes_ffmpeg
from daddykaido.render.filtergraph import DrawtextVal, FilterGraph, PathVal, RawVal, StreamRef
from daddykaido.render.plan import SegmentSpec

_NUM_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)")


def _hex_to_ff_color(hex_str: str, fallback: str = "0x111622") -> str:
    clean = (hex_str or "").strip().lstrip("#")
    if len(clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in clean):
        return f"0x{clean.upper()}"
    return fallback


def _pick_palette(style: StyleBible) -> tuple[str, str, str]:
    pal = list(style.palette or [])
    bg = _hex_to_ff_color(pal[0] if len(pal) >= 1 else "#0E131F", "0x0E131F")
    accent = _hex_to_ff_color(pal[1] if len(pal) >= 2 else "#FF5A36", "0xFF5A36")
    fg = _hex_to_ff_color(pal[2] if len(pal) >= 3 else "#F8FAFC", "0xF8FAFC")
    # Guard against near-white bg with white fg
    if bg.upper() in ("0XFFFFFF", "0XF8FAFC"):
        bg = "0x0E131F"
    if fg.upper() == bg.upper():
        fg = "0xFFFFFF"
    return bg, accent, fg


def _wrap_lines(raw: str, max_chars: int = 24, max_lines: int = 4) -> str:
    cleaned = raw.removeprefix("query:").strip() or "KEY INSIGHT"
    wrapped = textwrap.wrap(cleaned, width=max_chars) or [cleaned[:max_chars]]
    return "\n".join(wrapped[:max_lines])


def _add_dt(
    graph: FilterGraph,
    cur: StreamRef,
    text: str,
    *,
    fontsize: int,
    fontcolor: str,
    x: str,
    y: str,
    font_file: Path | None = None,
    alpha_expr: str | None = None,
) -> StreamRef:
    opts: dict[str, object] = {
        "text": DrawtextVal(text),
        "fontsize": max(12, int(fontsize)),
        "fontcolor": fontcolor,
        "x": x,
        "y": y,
        "line_spacing": max(4, fontsize // 5),
        "shadowcolor": "0x000000@0.55",
        "shadowx": 2,
        "shadowy": 2,
    }
    if font_file is not None and font_file.is_file():
        opts["fontfile"] = PathVal(font_file)
    if alpha_expr is not None:
        opts["alpha"] = alpha_expr
    return graph.add("drawtext", cur, **opts)


def build_generated_shot_graph(
    spec: SegmentSpec,
    *,
    width: int,
    height: int,
    fps: float,
    style: StyleBible,
    font_file: Path | None = None,
    caps: FFmpegCapabilities | None = None,
) -> FilterGraph:
    """Build a standalone `FilterGraph` rendering any `render_engine` shot type or missing-asset slate."""
    dur = max(1.0 / fps, float(spec.render_duration))
    bg, accent, fg = _pick_palette(style)
    if spec.source_kind == "missing_placeholder":
        bg, accent, fg = "0x2B090E", "0xEF4444", "0xFFFFFF"

    g = FilterGraph()
    # Non-black rich slate base so QC Gate #2 (blackdetect <= 0.2s) never false-positives on cards
    cur = g.add_source("color", kind="video", c=bg, s=f"{width}x{height}", r=round(fps, 4), d=round(dur, 4))
    cur = g.add("format", cur, pix_fmts="yuv420p")

    # Subtle ambient moving geometric accent band on all generated cards
    band_h = max(8, height // 18)
    drift_y = compile_keyframes_ffmpeg([Keyframe(0.0, height * 0.14, "ease_in_out"), Keyframe(dur, height * 0.20, "ease_in_out")])
    cur = g.add("drawbox", cur, x=0, y=drift_y, w=width, h=band_h, color=f"{accent}@0.18", t="fill")
    cur = g.add(
        "drawbox",
        cur,
        x=int(width * 0.08),
        y=int(height * 0.10),
        w=int(width * 0.84),
        h=int(height * 0.80),
        color=f"{fg}@0.12",
        t=max(2, width // 260),
    )

    can_dt = caps is None or caps.has_filter("drawtext")
    raw_label = (spec.on_screen_text or spec.narration_text or spec.shot_id).strip()
    fade_in = compile_keyframes_ffmpeg([Keyframe(0.0, 0.0, "ease_out"), Keyframe(min(0.30, dur * 0.4), 1.0, "linear")])
    slide_y = compile_keyframes_ffmpeg(
        [Keyframe(0.0, height * 0.48, "ease_out_back"), Keyframe(min(0.38, dur * 0.5), height * 0.42, "linear")]
    )

    stype = "missing_placeholder" if spec.source_kind == "missing_placeholder" else spec.shot_type
    base_fs = max(18, min(width, height) // 14)

    if stype == "missing_placeholder":
        cur = g.add("drawbox", cur, x=int(width * 0.12), y=int(height * 0.34), w=int(width * 0.76), h=int(height * 0.32), color=f"{accent}@0.30", t="fill")
        if can_dt:
            cur = _add_dt(g, cur, "MISSING ASSET", fontsize=base_fs, fontcolor=fg, x="(w-text_w)/2", y="h*0.41", font_file=font_file)
            cur = _add_dt(g, cur, f"SHOT {spec.shot_id}", fontsize=max(13, base_fs // 2), fontcolor=fg, x="(w-text_w)/2", y="h*0.53", font_file=font_file)

    elif stype == "number_counter":
        m = _NUM_RE.search(raw_label)
        target_num = float(m.group(1).replace(",", "")) if m else 100.0
        suffix = raw_label[m.end() :].strip()[:18] if m else ""
        prefix = raw_label[: m.start()].strip()[:18] if m else ""
        prog_w = compile_keyframes_ffmpeg([Keyframe(0.0, 4.0, "ease_out_expo"), Keyframe(dur * 0.8, width * 0.68, "linear")])
        cur = g.add("drawbox", cur, x=int(width * 0.16), y=int(height * 0.58), w=prog_w, h=max(6, height // 90), color=accent, t="fill")
        if can_dt:
            val_str = f"{int(target_num):,}" if abs(target_num - round(target_num)) < 1e-3 else f"{target_num:.1f}"
            headline = f"{prefix} {val_str}{suffix}".strip()
            cur = _add_dt(g, cur, headline, fontsize=int(base_fs * 1.45), fontcolor=accent, x="(w-text_w)/2", y=slide_y, font_file=font_file, alpha_expr=fade_in)
            sub = _wrap_lines(spec.narration_text or raw_label, max_chars=26, max_lines=2)
            cur = _add_dt(g, cur, sub, fontsize=max(13, int(base_fs * 0.55)), fontcolor=fg, x="(w-text_w)/2", y="h*0.64", font_file=font_file)

    elif stype == "quote_card":
        cur = g.add("drawbox", cur, x=int(width * 0.12), y=int(height * 0.30), w=max(6, width // 90), h=int(height * 0.36), color=accent, t="fill")
        if can_dt:
            q_txt = _wrap_lines(f'"{raw_label}"', max_chars=22, max_lines=4)
            cur = _add_dt(g, cur, q_txt, fontsize=int(base_fs * 0.85), fontcolor=fg, x="w*0.17", y=slide_y, font_file=font_file, alpha_expr=fade_in)

    elif stype == "abstract_loop":
        for idx in range(4):
            phase = 0.18 + idx * 0.17
            bx = compile_keyframes_ffmpeg([Keyframe(0.0, width * (0.1 + idx * 0.15), "ease_in_out"), Keyframe(dur, width * (0.35 + idx * 0.12), "ease_in_out")])
            cur = g.add("drawbox", cur, x=bx, y=int(height * phase), w=int(width * 0.36), h=int(height * 0.12), color=f"{accent}@0.28", t="fill")
        if can_dt and spec.on_screen_text:
            cur = _add_dt(g, cur, _wrap_lines(spec.on_screen_text, 20, 2), fontsize=base_fs, fontcolor=fg, x="(w-text_w)/2", y="(h-text_h)/2", font_file=font_file)

    elif stype == "simple_diagram":
        box_w, box_h = int(width * 0.22), int(height * 0.11)
        y_mid = int(height * 0.44)
        for idx, frac in enumerate((0.12, 0.39, 0.66)):
            appear_t = min(dur * 0.7, idx * (dur * 0.22))
            cur = g.add("drawbox", cur, x=int(width * frac), y=y_mid, w=box_w, h=box_h, color=f"{accent}@0.75", t="fill", enable=f"gte(t,{appear_t:.3f})")
        cur = g.add("drawbox", cur, x=int(width * 0.34), y=y_mid + box_h // 2, w=int(width * 0.32), h=max(4, height // 160), color=fg, t="fill")
        if can_dt:
            cur = _add_dt(g, cur, _wrap_lines(raw_label, 24, 2), fontsize=int(base_fs * 0.8), fontcolor=fg, x="(w-text_w)/2", y="h*0.26", font_file=font_file)

    elif stype in ("location_card", "map"):
        # Grid lines + animated map pin beacon
        for g_idx in range(1, 5):
            cur = g.add("drawbox", cur, x=0, y=int(height * g_idx / 5), w=width, h=2, color=f"{fg}@0.10", t="fill")
            cur = g.add("drawbox", cur, x=int(width * g_idx / 5), y=0, w=2, h=height, color=f"{fg}@0.10", t="fill")
        pulse = compile_keyframes_ffmpeg([Keyframe(0.0, width * 0.04, "ease_out"), Keyframe(dur, width * 0.14, "ease_out")])
        cur = g.add("drawbox", cur, x=f"(iw-({pulse}))/2", y=f"(ih*0.42)-({pulse})/2", w=pulse, h=pulse, color=f"{accent}@0.40", t="fill")
        cur = g.add("drawbox", cur, x=int(width * 0.47), y=int(height * 0.39), w=max(8, int(width * 0.06)), h=max(8, int(width * 0.06)), color=accent, t="fill")
        if can_dt:
            loc_txt = _wrap_lines(raw_label.upper(), 20, 2)
            cur = _add_dt(g, cur, loc_txt, fontsize=base_fs, fontcolor=fg, x="(w-text_w)/2", y="h*0.56", font_file=font_file, alpha_expr=fade_in)

    elif stype == "icon_scene":
        sz = max(16, int(min(width, height) * 0.18))
        cur = g.add("drawbox", cur, x=int((width - sz) / 2), y=int(height * 0.28), w=sz, h=sz, color=accent, t="fill")
        if can_dt:
            cur = _add_dt(g, cur, _wrap_lines(raw_label, 22, 3), fontsize=int(base_fs * 0.9), fontcolor=fg, x="(w-text_w)/2", y="h*0.54", font_file=font_file, alpha_expr=fade_in)

    else:
        # Default: text_card (bold kinetic typography + accent underline bar)
        bar_w = compile_keyframes_ffmpeg([Keyframe(0.0, 2.0, "ease_out_expo"), Keyframe(min(0.45, dur * 0.6), width * 0.44, "linear")])
        cur = g.add("drawbox", cur, x=int(width * 0.28), y=int(height * 0.60), w=bar_w, h=max(6, height // 110), color=accent, t="fill")
        if can_dt:
            card_txt = _wrap_lines(raw_label, max_chars=18 if width < height else 26, max_lines=3)
            cur = _add_dt(g, cur, card_txt, fontsize=int(base_fs * 1.05), fontcolor=fg, x="(w-text_w)/2", y=slide_y, font_file=font_file, alpha_expr=fade_in)

    cur = g.add("setsar", cur, sar="1")
    cur = g.add("fps", cur, fps=round(fps, 4))
    g.mark_output(cur)
    return g
