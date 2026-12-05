"""Built-in basic_captions plugin returning real FFmpeg drawtext filter fragments."""

from __future__ import annotations


def _escape_drawtext(raw: str) -> str:
    """Escape characters with special meaning in FFmpeg drawtext filter graphs."""
    escaped = raw.replace("\\", "\\\\")
    escaped = escaped.replace(":", "\\:")
    escaped = escaped.replace("'", "\\'")
    escaped = escaped.replace("%", "\\%")
    escaped = escaped.replace("\n", " ")
    return escaped


def build_filter(
    text: str = "",
    start: float = 0.0,
    end: float = 2.0,
    fontsize: int = 68,
    fontcolor: str = "white",
    borderw: int = 4,
    y_ratio: float = 0.72,
) -> str:
    """Build an FFmpeg 'drawtext' filter fragment timed via enable='between(t,start,end)'."""
    safe_text = _escape_drawtext(str(text))
    t0 = max(0.0, float(start))
    t1 = max(t0 + 0.04, float(end))
    size = max(12, int(fontsize))
    stroke = max(0, int(borderw))
    yr = min(0.92, max(0.08, float(y_ratio)))
    color = "".join(ch for ch in str(fontcolor) if ch.isalnum() or ch == "#") or "white"
    return (
        f"drawtext=text='{safe_text}':fontsize={size}:fontcolor={color}:"
        f"borderw={stroke}:bordercolor=black:x=(w-text_w)/2:y=h*{yr:.2f}:"
        f"enable='between(t,{t0:.3f},{t1:.3f})'"
    )
