"""Built-in transition_slide_left Phase 5 overlap transition plugin."""

from __future__ import annotations

from daddykaido.render.assemble.transitions import resolve_xfade_name
from daddykaido.render.caps import FFmpegCapabilities


def resolve_transition(caps: FFmpegCapabilities, duration: float = 0.22) -> dict[str, object]:
    """Resolve 'slide_left' against live FFmpeg xfade capabilities."""
    xf = resolve_xfade_name("slide_left", caps)
    return {"requested": "slide_left", "xfade": xf, "duration": 0.0 if xf == "cut" else float(duration)}
