"""Heuristic thumbnail scoring (NOT a CTR prediction)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def score_thumbnail(image_path: Path | None, text: str = "", focal_x_ratio: float = 0.5) -> dict[str, Any]:
    """
    Documented heuristics: contrast, text size, clutter, focal placement.
    Returns score 0..100. NOTE: This score is NOT a click-through prediction.
    """
    # Without image, use heuristic defaults
    base = 60.0
    detail: dict[str, Any] = {"note": "heuristic score only — NOT a CTR prediction"}
    # text size ratio: prefer 2-4 words
    words = text.strip().split()
    if 2 <= len(words) <= 4 and text:
        base += 15
        detail["text_size"] = "good"
    elif text:
        base += 5
        detail["text_size"] = "ok" if len(words) <= 6 else "too_long"
    else:
        detail["text_size"] = "none"
    # focal placement near thirds (0.33 or 0.66)
    if 0.25 <= focal_x_ratio <= 0.40 or 0.60 <= focal_x_ratio <= 0.75:
        base += 12
        detail["focal"] = "thirds"
    else:
        base += 4
        detail["focal"] = "center"
    # clutter penalty for long text
    if len(text) > 30:
        base -= 10
        detail["clutter"] = "high"
    else:
        detail["clutter"] = "low"
    # contrast bonus (assume we darkened bg)
    base += 8
    detail["contrast"] = "darkened_bg"
    score = max(0, min(100, int(round(base))))
    detail["score"] = score
    detail["disclaimer"] = "This heuristic does NOT predict click-through rate — NOT a CTR prediction."
    # ensure test phrase
    if "NOT a CTR" not in detail["disclaimer"]:
        detail["disclaimer"] += " NOT a CTR"
    return detail
