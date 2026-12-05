"""SubStation Alpha v4+ (`.ass`) writer, `libass` filter integration, and `drawtext` fallback when `ass` is unavailable."""

from __future__ import annotations

from pathlib import Path

from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.captions.layout import CaptionCard, compute_safe_margins_px
from daddykaido.render.captions.styles import CaptionStyleSpec, hex_to_ass_bgr
from daddykaido.render.config_models import SafeZoneConfig
from daddykaido.render.escape import escape_ass_text
from daddykaido.render.filtergraph import DrawtextVal, FilterGraph, PathVal, StreamRef


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds (`>= 0`) into ASS `H:MM:SS.cc` centisecond notation."""
    clamped = max(0.0, float(seconds))
    total_cs = int(round(clamped * 100.0))
    hours = total_cs // 360000
    rem = total_cs % 360000
    mins = rem // 6000
    rem %= 6000
    secs = rem // 100
    cs = rem % 100
    return f"{hours}:{mins:02d}:{secs:02d}.{cs:02d}"


def _format_card_ass_dialogue(card: CaptionCard, style: CaptionStyleSpec) -> str:
    r"""Build the `.ass` Dialogue text body with active-word highlights, pop-in micro-animation, or `\kf` karaoke."""
    hl_bgr = hex_to_ass_bgr(style.highlight_hex, "00")
    pri_bgr = hex_to_ass_bgr(style.primary_hex, "00")
    prefix_tags = r"{\fscx92\fscy92\t(0,95,\fscx100\fscy100)}" if style.pop_in_animation else ""

    if style.karaoke_mode and card.tokens:
        # Emit \kf<centiseconds> per token while preserving line breaks matching card.lines
        line_map: dict[int, int] = {}
        tok_idx = 0
        for l_idx, line_str in enumerate(card.lines):
            consumed = ""
            while tok_idx < len(card.tokens) and len(consumed) < len(line_str):
                line_map[tok_idx] = l_idx
                consumed = f"{consumed} {card.tokens[tok_idx].display}".strip()
                tok_idx += 1
        parts: list[str] = []
        prev_line = 0
        cursor = card.start
        for idx, tok in enumerate(card.tokens):
            cur_line = line_map.get(idx, prev_line)
            if cur_line > prev_line:
                parts.append(r"\N")
                prev_line = cur_line
            elif idx > 0:
                parts.append(" ")
            dur_cs = max(8, int(round(max(0.08, tok.end - max(cursor, tok.start)) * 100.0)))
            cursor = max(cursor, tok.end)
            parts.append(rf"{{\kf{dur_cs}}}{escape_ass_text(tok.display)}")
        return prefix_tags + "".join(parts)

    # Standard / highlighted card: colorize emphasized tokens inline while preserving line breaks
    emph_displays = {t.display for t in card.tokens if t.emphasized}
    rendered_lines: list[str] = []
    for line in card.lines:
        if not emph_displays:
            rendered_lines.append(escape_ass_text(line))
            continue
        out_line = escape_ass_text(line)
        for emp in sorted(emph_displays, key=len, reverse=True):
            esc_emp = escape_ass_text(emp)
            if esc_emp in out_line:
                out_line = out_line.replace(esc_emp, rf"{{\c{hl_bgr}}}{esc_emp}{{\c{pri_bgr}}}")
        rendered_lines.append(out_line)
    return prefix_tags + r"\N".join(rendered_lines)


def write_ass_file(
    cards: list[CaptionCard],
    output_path: Path,
    *,
    width: int,
    height: int,
    style: CaptionStyleSpec,
    font_family: str,
    safe_zones: SafeZoneConfig,
    margin_v_override: int | None = None,
) -> Path:
    """Write a complete UTF-8 BOM-free `.ass` subtitle script respecting PlayResX/Y and safe zones."""
    ml, mr, _mt, mb = compute_safe_margins_px(width, height, safe_zones)
    if margin_v_override is not None:
        mb = int(margin_v_override)
    scale_ref = min(width, height) / 1080.0
    is_landscape = width > height
    base_fs = int(round(height * (style.font_size_ratio * (1.35 if is_landscape else 1.0))))
    font_size = max(16, base_fs)
    outline_px = max(1.5, round(style.outline_px_1080 * scale_ref, 2))
    shadow_px = max(0.0, round(style.shadow_px_1080 * scale_ref, 2))

    pri = hex_to_ass_bgr(style.primary_hex, "00")
    sec = hex_to_ass_bgr(style.secondary_hex, "00")
    out_c = hex_to_ass_bgr(style.outline_hex, "00")
    back_c = hex_to_ass_bgr(style.back_hex, style.back_alpha_hex)
    bold_flag = -1 if style.bold else 0

    lines: list[str] = [
        "[Script Info]",
        "Title: DaddyKaido Phase 5 Captions",
        "ScriptType: v4.00+",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_family},{font_size},{pri},{sec},{out_c},{back_c},"
        f"{bold_flag},0,0,0,100,100,0,0,{style.border_style},{outline_px},{shadow_px},"
        f"{style.alignment},{ml},{mr},{mb},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for card in cards:
        if card.end <= card.start + 0.01:
            continue
        t0 = format_ass_timestamp(card.start)
        t1 = format_ass_timestamp(card.end)
        body = _format_card_ass_dialogue(card, style)
        lines.append(f"Dialogue: 0,{t0},{t1},Default,,0,0,0,,{body}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def append_captions_to_graph(
    graph: FilterGraph,
    stream: StreamRef,
    cards: list[CaptionCard],
    *,
    ass_path: Path,
    width: int,
    height: int,
    style: CaptionStyleSpec,
    safe_zones: SafeZoneConfig,
    font_file: Path | None,
    fonts_dir: Path | None,
    caps: FFmpegCapabilities,
) -> tuple[StreamRef, str]:
    """Burn captions via `ass` (preferred) or `drawtext` fallback when `libass` is missing from FFmpeg."""
    if not cards:
        return stream, "none"

    if caps.has_filter("ass"):
        opts: dict[str, object] = {"filename": PathVal(ass_path)}
        if fonts_dir is not None and fonts_dir.is_dir():
            opts["fontsdir"] = PathVal(fonts_dir)
        return graph.add("ass", stream, **opts), "ass"

    if caps.has_filter("drawtext"):
        _ml, _mr, _mt, mb = compute_safe_margins_px(width, height, safe_zones)
        fs = max(16, int(round(height * style.font_size_ratio)))
        cur = stream
        for card in cards:
            txt = "\n".join(card.lines)
            dt_opts: dict[str, object] = {
                "text": DrawtextVal(txt),
                "fontsize": fs,
                "fontcolor": "0xFFFFFF",
                "borderw": max(2, fs // 10),
                "bordercolor": "0x000000",
                "x": "(w-text_w)/2",
                "y": f"h-text_h-{mb}",
                "enable": f"between(t,{card.start:.3f},{card.end:.3f})",
            }
            if font_file is not None and font_file.is_file():
                dt_opts["fontfile"] = PathVal(font_file)
            cur = graph.add("drawtext", cur, **dt_opts)
        return cur, "drawtext"

    return stream, "none"
