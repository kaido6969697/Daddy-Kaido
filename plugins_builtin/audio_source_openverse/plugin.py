"""Built-in audio_source_openverse Phase 5 audio source plugin."""

from __future__ import annotations


def describe_audio_source() -> dict[str, object]:
    """Return audio source capability & commercial-safety metadata."""
    return {
        "id": "openverse_audio",
        "enabled_by_default": True,
        "commercial_safe": True,
    }
