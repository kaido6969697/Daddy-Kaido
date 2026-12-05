"""Built-in caption_karaoke_sweep ASS v4+ caption style plugin."""

from __future__ import annotations

from daddykaido.render.captions.styles import CaptionStyleSpec, resolve_caption_style


def get_caption_style() -> CaptionStyleSpec:
    """Return the 'karaoke_sweep' CaptionStyleSpec."""
    return resolve_caption_style("karaoke_sweep")
