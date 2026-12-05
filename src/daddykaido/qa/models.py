"""Pydantic v2 contracts and closed taxonomies for Phase 6 'Aankhein' (QA & Visual Critic)."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

QA_SCHEMA_VERSION = "1.0"

IssueScope = Literal["shot", "global", "audio", "caption"]
IssueSeverity = Literal["blocker", "major", "minor"]
IssueSource = Literal["deterministic", "vision", "editor_review"]

IssueType = Literal[
    "irrelevant_visual",
    "era_mismatch",
    "low_quality_blur",
    "exposure_problem",
    "watermark_or_logo",
    "brand_or_text_in_frame",
    "nsfw_or_graphic",
    "color_jump",
    "near_duplicate",
    "repetitive_motion",
    "weak_hook",
    "pacing_too_slow",
    "pacing_too_fast",
    "caption_overlap",
    "caption_low_contrast",
    "caption_unsafe_zone",
    "music_masks_voice",
    "loudness_off",
    "sync_drift",
    "black_or_freeze",
    "asset_too_short",
    "wrong_mood",
]

ISSUE_TYPES: tuple[str, ...] = (
    "irrelevant_visual", "era_mismatch", "low_quality_blur", "exposure_problem",
    "watermark_or_logo", "brand_or_text_in_frame", "nsfw_or_graphic", "color_jump",
    "near_duplicate", "repetitive_motion", "weak_hook", "pacing_too_slow",
    "pacing_too_fast", "caption_overlap", "caption_low_contrast", "caption_unsafe_zone",
    "music_masks_voice", "loudness_off", "sync_drift", "black_or_freeze",
    "asset_too_short", "wrong_mood",
)

FixActionName = Literal[
    "rehunt_shot",
    "swap_to_backup_asset",
    "trim_asset_segment",
    "change_shot_type",
    "adjust_shot_duration",
    "merge_shots",
    "split_shot",
    "change_camera_motion",
    "change_transition",
    "adjust_grade",
    "change_caption_style",
    "move_caption",
    "adjust_music_gain",
    "adjust_sfx_density",
    "replace_with_generated",
    "reorder_motion_directions",
]

CLOSED_ACTION_VOCABULARY: frozenset[str] = frozenset(
    {
        "rehunt_shot", "swap_to_backup_asset", "trim_asset_segment", "change_shot_type",
        "adjust_shot_duration", "merge_shots", "split_shot", "change_camera_motion",
        "change_transition", "adjust_grade", "change_caption_style", "move_caption",
        "adjust_music_gain", "adjust_sfx_density", "replace_with_generated",
        "reorder_motion_directions",
    }
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_untrusted_text(raw: str | None, max_chars: int = 240) -> str:
    """Strip control characters, collapse whitespace, neutralize fence markers, and cap untrusted text length."""
    if not raw:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", str(raw))
    cleaned = cleaned.replace("```", "'''").replace("<|", "[").replace("|>", "]")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_chars:
        return cleaned[: max(1, max_chars - 3)] + "..."
    return cleaned


class FixAction(BaseModel):
    """Single validated fix proposal drawn strictly from the closed action vocabulary."""

    schema_version: str = QA_SCHEMA_VERSION
    id: str = Field(default_factory=lambda: f"fix_{uuid.uuid4().hex[:8]}")
    action: FixActionName
    target: str = "global"
    params: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""
    expected_gain: float = Field(default=2.0, ge=0.0, le=50.0)
    cost_tier: Literal["free", "rerender", "rehunt"] = "rerender"
    source_issue_id: str = ""


class Issue(BaseModel):
    """Detected quality, editorial, technical, caption, or audio issue."""

    schema_version: str = QA_SCHEMA_VERSION
    id: str = Field(default_factory=lambda: f"iss_{uuid.uuid4().hex[:8]}")
    scope: IssueScope = "shot"
    shot_id: str | None = None
    type: IssueType
    severity: IssueSeverity = "major"
    evidence: str
    measured_value: float | str | dict[str, Any] | None = None
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    source: IssueSource = "deterministic"
    thumbnail_path: str = ""
    suggested_fixes: list[FixActionName] = Field(default_factory=list)


class ShotVerdict(BaseModel):
    """Multimodal vision judge verdict for a single timeline shot."""

    schema_version: str = QA_SCHEMA_VERSION
    shot_id: str
    visible_description: str = Field(min_length=1)
    relevance: float = Field(ge=0.0, le=5.0)
    quality: float = Field(ge=0.0, le=5.0)
    mood_match: float = Field(ge=0.0, le=5.0)
    risk_flags: list[str] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    suggested_queries: list[str] = Field(default_factory=list)
    judge_model: str = ""
    judge_provider: str = ""
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    needs_human_review: bool = False
    contradiction_note: str = ""


class ScoreComponent(BaseModel):
    """Weighted sub-score in VideoScore."""

    name: str
    raw_0_to_100: float = Field(ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=100.0)
    effective_weight: float = Field(ge=0.0, le=100.0)
    assessed: bool = True
    notes: list[str] = Field(default_factory=list)


class VideoScore(BaseModel):
    """Composite 0-100 video quality & editorial score with deterministic renormalization support."""

    schema_version: str = QA_SCHEMA_VERSION
    total: float = Field(ge=0.0, le=100.0)
    vision_assessed: bool = False
    breakdown: dict[str, ScoreComponent] = Field(default_factory=dict)
    shot_scores: dict[str, float] = Field(default_factory=dict)
    blocker_count: int = 0
    major_count: int = 0
    minor_count: int = 0
    notes: list[str] = Field(default_factory=list)


class QAIteration(BaseModel):
    """Telemetry and audit record for one iteration of the Phase 6 QA auto-re-edit loop."""

    schema_version: str = QA_SCHEMA_VERSION
    index: int = Field(ge=0)
    snapshot_version: str
    score_before: VideoScore
    score_after: VideoScore
    issues_found: list[Issue] = Field(default_factory=list)
    fixes_applied: list[FixAction] = Field(default_factory=list)
    fixes_rejected: list[dict[str, Any]] = Field(default_factory=list)
    dirty_shots: list[str] = Field(default_factory=list)
    rolled_back: bool = False
    rollback_reason: str = ""
    calls_used: int = 0
    images_sent: int = 0
    duration_s: float = 0.0
