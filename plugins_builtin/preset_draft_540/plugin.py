"""Built-in preset_draft_540 export_preset plugin."""

from __future__ import annotations

from daddykaido.render.presets import BUILTIN_EXPORT_PRESETS, ExportPreset


def get_preset() -> ExportPreset:
    """Return the 'draft_540' ExportPreset specification."""
    return BUILTIN_EXPORT_PRESETS["draft_540"]
