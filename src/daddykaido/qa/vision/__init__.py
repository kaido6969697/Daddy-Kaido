"""Multimodal vision judge, second-opinion consistency, holistic editor review, and provider calibration."""

from __future__ import annotations

from daddykaido.qa.vision.calibrate import CalibrationResult, run_vision_calibration
from daddykaido.qa.vision.consistency import resolve_borderline_verdicts
from daddykaido.qa.vision.editor_review import EditorReviewOutput, run_editor_review
from daddykaido.qa.vision.judge import judge_shots_with_vision
from daddykaido.qa.vision.prep import PreparedTileBatch, build_hook_montage_image, build_shot_grid_batches

__all__ = [
    "CalibrationResult",
    "EditorReviewOutput",
    "PreparedTileBatch",
    "build_hook_montage_image",
    "build_shot_grid_batches",
    "judge_shots_with_vision",
    "resolve_borderline_verdicts",
    "run_editor_review",
    "run_vision_calibration",
]
