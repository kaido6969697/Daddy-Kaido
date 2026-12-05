"""Pydantic v2 configuration models for Phase 5 'Haath' (Render Engine)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class PolishRulesConfig(BaseModel):
    """Toggleable senior-editor finishing-pass rules applied in `assemble/polish.py`."""

    enabled: bool = True
    emphasis_punch_in: bool = True
    punch_in_scale: float = Field(default=1.05, ge=1.01, le=1.15)
    topic_shift_flash: bool = True
    flash_frames: int = Field(default=2, ge=1, le=6)
    prevent_duplicate_motion_direction: bool = True
    prevent_black_shot_start: bool = True
    end_hold_seconds: float = Field(default=0.5, ge=0.0, le=3.0)
    subtle_vignette: bool = False


class SafeZoneConfig(BaseModel):
    """Platform caption & overlay safe-zone margins as fractions of canvas height/width."""

    top_pct: float = Field(default=0.08, ge=0.0, le=0.35)
    bottom_pct: float = Field(default=0.18, ge=0.0, le=0.45)
    side_pct: float = Field(default=0.06, ge=0.0, le=0.25)


class AudioMasterConfig(BaseModel):
    """Voice chain, music/SFX ducking, and EBU R128 / ITU-R BS.1770 mastering targets."""

    voice_highpass_hz: float = Field(default=80.0, ge=20.0, le=250.0)
    music_base_db: float = Field(default=-16.0, ge=-40.0, le=0.0)
    duck_amount_db: float = Field(default=-12.0, ge=-28.0, le=-3.0)
    duck_attack_ms: float = Field(default=20.0, ge=2.0, le=250.0)
    duck_release_ms: float = Field(default=400.0, ge=50.0, le=2500.0)
    sfx_gain_db: float = Field(default=-12.0, ge=-32.0, le=0.0)
    min_sfx_spacing_s: float = Field(default=1.5, ge=0.2, le=10.0)
    target_lufs: float = Field(default=-14.0, ge=-30.0, le=-8.0)
    target_tp_db: float = Field(default=-1.0, ge=-6.0, le=-0.1)


class RenderConfig(BaseModel):
    """Phase 5 'Haath' render engine settings (cache, concurrency, fit, speed, captions, audio, polish)."""

    default_preset: str = "shorts_1080p"
    fit_mode: Literal["fill", "blur_bg"] = "fill"
    max_upscale_factor: float = Field(default=1.8, ge=1.0, le=4.0)
    min_slowdown_factor: float = Field(default=0.75, ge=0.5, le=1.0)
    max_freeze_hold_s: float = Field(default=0.8, ge=0.1, le=3.0)
    loop_crossfade_s: float = Field(default=0.25, ge=0.05, le=1.0)
    normalize_exposure: bool = True
    target_luma: float = Field(default=118.0, ge=40.0, le=210.0)
    cache_max_mb: int = Field(default=2048, ge=64, le=102400)
    jobs: int = Field(default=0, ge=0, le=64)  # 0 = max(1, cpu_count - 1)
    weak_machine: bool = False
    prefer_hw_encoder: bool = False
    fonts_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/fonts"))
    local_audio_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/audio_pack"))
    allow_own_unlicensed_local_audio: bool = False
    enable_freesound: bool = False
    safe_zones: SafeZoneConfig = Field(default_factory=SafeZoneConfig)
    polish: PolishRulesConfig = Field(default_factory=PolishRulesConfig)
    audio: AudioMasterConfig = Field(default_factory=AudioMasterConfig)

    @field_validator("fonts_dir", "local_audio_dir", mode="before")
    @classmethod
    def _expand_render_paths(cls, value: Any) -> Path:
        if isinstance(value, (str, Path)):
            return Path(value).expanduser()
        raise ValueError(f"Expected path, got {type(value).__name__}")
