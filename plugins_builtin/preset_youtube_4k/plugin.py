"""Built-in preset_youtube_4k export_preset plugin."""

from __future__ import annotations

from daddykaido.render.presets import BUILTIN_EXPORT_PRESETS, ExportPreset


def get_preset() -> ExportPreset:
    """Return the 'youtube_4k' ExportPreset specification."""
    return BUILTIN_EXPORT_PRESETS["youtube_4k"]
