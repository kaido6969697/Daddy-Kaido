"""Built-in preset_shorts_1080p export_preset plugin."""

from __future__ import annotations

from daddykaido.render.presets import BUILTIN_EXPORT_PRESETS, ExportPreset


def get_preset() -> ExportPreset:
    """Return the 'shorts_1080p' ExportPreset specification."""
    return BUILTIN_EXPORT_PRESETS["shorts_1080p"]
