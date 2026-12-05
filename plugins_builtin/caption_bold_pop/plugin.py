"""Built-in caption_bold_pop ASS v4+ caption style plugin."""

from __future__ import annotations

from daddykaido.render.captions.styles import CaptionStyleSpec, resolve_caption_style


def get_caption_style() -> CaptionStyleSpec:
    """Return the 'bold_pop' CaptionStyleSpec."""
    return resolve_caption_style("bold_pop")
