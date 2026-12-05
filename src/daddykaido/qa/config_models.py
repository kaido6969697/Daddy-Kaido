"""Configuration models and documented defaults for Phase 6 'Aankhein' (QA & Visual Critic)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class QAScoreWeightsConfig(BaseModel):
    """Configurable component weights summing to 100 for VideoScore."""

    technical_qc: float = Field(default=20.0, ge=0.0, le=100.0)
    visual_relevance: float = Field(default=25.0, ge=0.0, le=100.0)
    visual_quality: float = Field(default=15.0, ge=0.0, le=100.0)
    pacing_and_variety: float = Field(default=15.0, ge=0.0, le=100.0)
    hook: float = Field(default=10.0, ge=0.0, le=100.0)
    captions: float = Field(default=5.0, ge=0.0, le=100.0)
    audio: float = Field(default=10.0, ge=0.0, le=100.0)


class QAInspectThresholdsConfig(BaseModel):
    """Thresholds for Phase 6 deterministic video, caption, pacing, and audio inspectors."""

    frame_sample_width: int = Field(default=320, ge=160, le=640)
    hook_window_s: float = Field(default=5.0, gt=1.0, le=15.0)
    hook_pacing_s: float = Field(default=3.0, gt=0.5, le=10.0)
    min_sharpness_laplacian: float = Field(default=28.0, gt=1.0)
    min_mean_luma: float = Field(default=24.0, ge=0.0, le=255.0)
    max_mean_luma: float = Field(default=232.0, ge=0.0, le=255.0)
    max_clipped_fraction: float = Field(default=0.18, gt=0.0, le=1.0)
    min_flat_std: float = Field(default=6.0, ge=0.0)
    max_upscale_ratio: float = Field(default=1.8, gt=1.0, le=4.0)
    watermark_temporal_std_max: float = Field(default=8.5, gt=0.1)
    watermark_edge_density_min: float = Field(default=0.22, gt=0.01, le=1.0)
    text_band_edge_min: float = Field(default=0.30, gt=0.01, le=1.0)
    color_jump_rgb_delta_max: float = Field(default=95.0, gt=10.0)
    near_duplicate_hamming_max: int = Field(default=8, ge=0, le=32)
    min_caption_contrast_ratio: float = Field(default=3.5, gt=1.0, le=21.0)
    short_target_avg_shot_s: tuple[float, float] = (1.2, 3.8)
    long_target_avg_shot_s: tuple[float, float] = (2.5, 6.5)
    max_same_motion_streak: int = Field(default=3, ge=2, le=10)
    max_static_stretch_s: float = Field(default=6.5, gt=1.0, le=30.0)
    min_voice_to_music_margin_db: float = Field(default=12.0, ge=3.0, le=30.0)


class QAConfig(BaseModel):
    """Top-level Phase 6 'Aankhein' QA loop, vision, guard, and budget settings."""

    vision_mode: Literal["auto", "off", "local"] = "auto"
    target_score: float = Field(default=85.0, ge=10.0, le=100.0)
    max_iters: int = Field(default=3, ge=1, le=20)
    max_calls: int = Field(default=40, ge=0, le=500)
    max_minutes: float = Field(default=20.0, gt=0.1, le=240.0)
    max_images_per_run: int = Field(default=60, ge=0, le=500)
    max_changed_fraction: float = Field(default=0.25, gt=0.0, le=1.0)
    non_regression_shot_drop_max: float = Field(default=8.0, ge=1.0, le=50.0)
    plateau_min_gain: float = Field(default=2.0, ge=0.1, le=20.0)
    borderline_score_band: tuple[float, float] = (2.3, 3.4)
    vision_max_px: int = Field(default=768, ge=256, le=1536)
    vision_jpeg_quality: int = Field(default=70, ge=30, le=95)
    vision_grid_tiles: int = Field(default=6, ge=4, le=9)
    weights: QAScoreWeightsConfig = Field(default_factory=QAScoreWeightsConfig)
    thresholds: QAInspectThresholdsConfig = Field(default_factory=QAInspectThresholdsConfig)
