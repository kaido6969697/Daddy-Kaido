"""Built-in caption_minimal_lower ASS v4+ caption style plugin."""

from __future__ import annotations

from daddykaido.render.captions.styles import CaptionStyleSpec, resolve_caption_style


def get_caption_style() -> CaptionStyleSpec:
    """Return the 'minimal_lower' CaptionStyleSpec."""
    return resolve_caption_style("minimal_lower")
