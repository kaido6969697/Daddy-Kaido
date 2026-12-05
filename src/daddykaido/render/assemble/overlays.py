"""Post-concat composited visual overlays: lower thirds, icon badges, top/bottom progress bar, and optional watermark."""

from __future__ import annotations

from pathlib import Path

from daddykaido.project.models import Project, StyleBible
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.expr import Keyframe, compile_keyframes_ffmpeg
from daddykaido.render.filtergraph import DrawtextVal, FilterGraph, PathVal, StreamRef
from daddykaido.render.plan import OverlaySpec, RenderPlan


def _accent_hex(style: StyleBible) -> str:
    pal = list(style.palette or [])
    raw = (pal[1] if len(pal) >= 2 else "#FF5A36").lstrip("#")
    return f"0x{raw.upper()}" if len(raw) == 6 else "0xFF5A36"


def plan_overlays(plan: RenderPlan, project: Project) -> list[OverlaySpec]:
    """Derive overlays from `project.export` settings and chapter markers."""
    exp = project.export or {}
    specs: list[OverlaySpec] = []

    if exp.get("progress_bar", False) and plan.expected_final_duration > 1.0:
        specs.append(
            OverlaySpec(
                kind="progress_bar",
                start=0.0,
                duration=plan.expected_final_duration,
                position=str(exp.get("progress_bar_position", "top")),
            )
        )

    wm_text = str(exp.get("watermark_text") or "").strip()
    if wm_text:
        specs.append(
            OverlaySpec(
                kind="watermark",
                text=wm_text,
                start=0.0,
                duration=plan.expected_final_duration,
                position=str(exp.get("watermark_position", "top_right")),
            )
        )

    for lt in exp.get("lower_thirds") or []:
        if isinstance(lt, dict) and lt.get("text"):
            specs.append(
                OverlaySpec(
                    kind="lower_third",
                    text=str(lt["text"]),
                    subtext=str(lt.get("subtext") or ""),
                    start=float(lt.get("start", 0.5)),
                    duration=float(lt.get("duration", 2.5)),
                    position="bottom_left",
                )
            )

    plan.overlays = specs
    return specs


def append_overlays_to_graph(
    graph: FilterGraph,
    stream: StreamRef,
    overlays: list[OverlaySpec],
    *,
    width: int,
    height: int,
    total_duration: float,
    style: StyleBible,
    font_file: Path | None = None,
    caps: FFmpegCapabilities | None = None,
) -> StreamRef:
    """Append keyframed `drawbox` / `drawtext` overlay nodes onto the assembled video stream."""
    cur = stream
    accent = _accent_hex(style)
    can_dt = caps is None or caps.has_filter("drawtext")
    can_db = caps is None or caps.has_filter("drawbox")

    for ov in overlays:
        t0 = max(0.0, ov.start)
        t1 = min(total_duration, t0 + max(0.2, ov.duration))
        enable_win = f"between(t,{t0:.3f},{t1:.3f})"

        if ov.kind == "progress_bar" and can_db and total_duration > 0.2:
            bar_h = max(4, height // 180)
            bar_y = 0 if ov.position == "top" else (height - bar_h)
            w_expr = compile_keyframes_ffmpeg([Keyframe(0.0, 2.0, "linear"), Keyframe(total_duration, float(width), "linear")])
            cur = graph.add("drawbox", cur, x=0, y=bar_y, w=w_expr, h=bar_h, color=accent, t="fill")

        elif ov.kind == "watermark" and can_dt and ov.text:
            fs = max(12, min(width, height) // 34)
            x_pos = f"w-text_w-{int(width * 0.05)}" if "right" in ov.position else f"{int(width * 0.05)}"
            y_pos = f"{int(height * 0.04)}" if "top" in ov.position else f"h-text_h-{int(height * 0.05)}"
            dt_opts: dict[str, object] = {
                "text": DrawtextVal(ov.text),
                "fontsize": fs,
                "fontcolor": "0xFFFFFF@0.55",
                "x": x_pos,
                "y": y_pos,
            }
            if font_file is not None and font_file.is_file():
                dt_opts["fontfile"] = PathVal(font_file)
            cur = graph.add("drawtext", cur, **dt_opts)

        elif ov.kind == "lower_third":
            box_x_target = int(width * 0.07)
            slide_x = compile_keyframes_ffmpeg(
                [
                    Keyframe(t0, -width * 0.5, "ease_out_cubic"),
                    Keyframe(min(t1, t0 + 0.28), float(box_x_target), "linear"),
                ]
            )
            box_y = int(height * 0.72)
            box_w = int(width * 0.62)
            box_h = max(28, int(height * 0.08))
            if can_db:
                cur = graph.add(
                    "drawbox",
                    cur,
                    x=slide_x,
                    y=box_y,
                    w=box_w,
                    h=box_h,
                    color="0x0F172A@0.85",
                    t="fill",
                    enable=enable_win,
                )
                cur = graph.add(
                    "drawbox",
                    cur,
                    x=slide_x,
                    y=box_y,
                    w=max(4, width // 140),
                    h=box_h,
                    color=accent,
                    t="fill",
                    enable=enable_win,
                )
            if can_dt and ov.text:
                fs = max(14, int(box_h * 0.44))
                dt_opts = {
                    "text": DrawtextVal(ov.text),
                    "fontsize": fs,
                    "fontcolor": "0xFFFFFF",
                    "x": f"({slide_x})+{max(10, width // 70)}",
                    "y": f"{box_y + max(4, box_h // 5)}",
                    "enable": enable_win,
                }
                if font_file is not None and font_file.is_file():
                    dt_opts["fontfile"] = PathVal(font_file)
                cur = graph.add("drawtext", cur, **dt_opts)

        elif ov.kind == "icon_badge" and can_db:
            sz = max(14, min(width, height) // 14)
            cur = graph.add(
                "drawbox",
                cur,
                x=int(width * 0.08),
                y=int(height * 0.12),
                w=sz,
                h=sz,
                color=accent,
                t="fill",
                enable=enable_win,
            )

    return cur
