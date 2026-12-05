"""Deterministic inspectors (frames, sharpness/exposure/crop, watermark/text, color/duplicates, captions, pacing, audio)."""

from __future__ import annotations

from daddykaido.qa.inspect.report import InspectionReport, run_deterministic_inspection

__all__ = ["InspectionReport", "run_deterministic_inspection"]
