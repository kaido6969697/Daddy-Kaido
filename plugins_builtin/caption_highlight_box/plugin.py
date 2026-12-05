"""Built-in caption_highlight_box ASS v4+ caption style plugin."""

from __future__ import annotations

from daddykaido.render.captions.styles import CaptionStyleSpec, resolve_caption_style


def get_caption_style() -> CaptionStyleSpec:
    """Return the 'highlight_box' CaptionStyleSpec."""
    return resolve_caption_style("highlight_box")
