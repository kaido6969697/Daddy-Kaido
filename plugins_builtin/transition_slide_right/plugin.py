"""Built-in transition_slide_right Phase 5 overlap transition plugin."""

from __future__ import annotations

from daddykaido.render.assemble.transitions import resolve_xfade_name
from daddykaido.render.caps import FFmpegCapabilities


def resolve_transition(caps: FFmpegCapabilities, duration: float = 0.22) -> dict[str, object]:
    """Resolve 'slide_right' against live FFmpeg xfade capabilities."""
    xf = resolve_xfade_name("slide_right", caps)
    return {"requested": "slide_right", "xfade": xf, "duration": 0.0 if xf == "cut" else float(duration)}
