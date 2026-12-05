"""Phase 5 broadcast & short-form caption layout, OFL font resolver, and ASS/drawtext renderer."""

from __future__ import annotations

from daddykaido.render.captions.ass import append_captions_to_graph, format_ass_timestamp, write_ass_file
from daddykaido.render.captions.fonts import contains_devanagari, install_ofl_font, list_fonts_status, resolve_best_font
from daddykaido.render.captions.layout import CaptionCard, TimedToken, layout_project_captions
from daddykaido.render.captions.styles import BUILTIN_CAPTION_STYLES, CaptionStyleSpec, resolve_caption_style

__all__ = [
    "BUILTIN_CAPTION_STYLES",
    "CaptionCard",
    "CaptionStyleSpec",
    "TimedToken",
    "append_captions_to_graph",
    "contains_devanagari",
    "format_ass_timestamp",
    "install_ofl_font",
    "layout_project_captions",
    "list_fonts_status",
    "resolve_best_font",
    "resolve_caption_style",
    "write_ass_file",
]
