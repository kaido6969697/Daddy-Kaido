"""Built-in effect_number_counter Phase 5 effect plugin."""

from __future__ import annotations


def describe_effect(intensity: float = 0.5) -> dict[str, object]:
    """Return structured effect descriptor consumed by Phase 5 Segment/Overlay builders."""
    return {"effect": "number_counter", "intensity": max(0.0, min(1.0, float(intensity)))}
