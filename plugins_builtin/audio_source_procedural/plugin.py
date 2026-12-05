"""Built-in audio_source_procedural Phase 5 audio source plugin."""

from __future__ import annotations


def describe_audio_source() -> dict[str, object]:
    """Return audio source capability & commercial-safety metadata."""
    return {
        "id": "procedural",
        "enabled_by_default": True,
        "commercial_safe": True,
    }
