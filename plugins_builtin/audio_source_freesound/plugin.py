"""Built-in audio_source_freesound Phase 5 audio source plugin."""

from __future__ import annotations


def describe_audio_source() -> dict[str, object]:
    """Return audio source capability & commercial-safety metadata."""
    return {
        "id": "freesound",
        "enabled_by_default": False,
        "commercial_safe": False,
    }
