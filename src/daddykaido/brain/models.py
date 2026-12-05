"""Pydantic v2 contracts for Phase 3 'Dimaag' (Brain): StoryBlueprint, Shot, ShotPlan, Critic, and Score."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

BRAIN_SCHEMA_VERSION = "1.0"

ShotType = Literal[
    "stock_video",
    "stock_image",
    "archive_photo",
    "map",
    "location_card",
    "text_card",
    "number_counter",
    "quote_card",
    "simple_diagram",
    "abstract_loop",
    "icon_scene",
]
ProducedBy = Literal["asset_hunter", "render_engine"]
CameraMotion = Literal["push_in", "pull_out", "pan_left", "pan_right", "static", "drift", "shake"]
VideoFormat = Literal["short", "long"]
Orientation = Literal["portrait", "landscape", "square"]

ASSET_HUNTER_SHOT_TYPES: set[str] = {"stock_video", "stock_image", "archive_photo"}
RENDER_ENGINE_SHOT_TYPES: set[str] = {
    "map",
    "location_card",
    "text_card",
    "number_counter",
    "quote_card",
    "simple_diagram",
    "abstract_loop",
    "icon_scene",
}


def _short_brain_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def infer_produced_by(shot_type: str) -> ProducedBy:
    """Return canonical producer ('asset_hunter' vs 'render_engine') for a ShotType."""
    return "asset_hunter" if shot_type in ASSET_HUNTER_SHOT_TYPES else "render_engine"


class EmotionalArcPoint(BaseModel):
    """Single emotional shift along the voiceover timeline."""

    time: float = Field(default=0.0, ge=0.0)
    feeling: str = "curious"
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)


class BlueprintSection(BaseModel):
    """Narrative section summary inside a StoryBlueprint."""

    id: str = Field(default_factory=lambda: _short_brain_id("bsec"))
    start: float = Field(default=0.0, ge=0.0)
    end: float = Field(default=1.0, ge=0.0)
    purpose: str = "setup"
    key_message: str = ""


class KeyEntity(BaseModel):
    """Named person, place, object, or date extracted from narration."""

    name: str
    kind: Literal["person", "place", "object", "date", "organization"] = "object"
    first_time: float = Field(default=0.0, ge=0.0)


class StoryBlueprint(BaseModel):
    """Global story understanding artifact produced before visual planning."""

    schema_version: str = BRAIN_SCHEMA_VERSION
    logline: str
    niche: str = "general"
    audience: str = "general viewers"
    tone: str = "engaging"
    language_of_narration: str = "en"
    emotional_arc: list[EmotionalArcPoint] = Field(default_factory=list)
    hook_analysis: str = ""
    sections: list[BlueprintSection] = Field(default_factory=list)
    key_entities: list[KeyEntity] = Field(default_factory=list)
    key_numbers_and_facts: list[str] = Field(default_factory=list)
    claims_needing_visual_proof: list[str] = Field(default_factory=list)
    retention_risks: list[str] = Field(default_factory=list)


class SectionStrategy(BaseModel):
    """Visual treatment strategy for one narrative section."""

    section_id: str
    visual_approach: str = "concrete B-roll with kinetic proof cards"
    pacing_target_s: float = Field(default=2.5, gt=0.4)
    intensity: float = Field(default=0.6, ge=0.0, le=1.0)
    hook_handling: str = "standard"
    preferred_shot_types: list[ShotType] = Field(default_factory=lambda: ["stock_video", "text_card"])


class VisualStrategyPlan(BaseModel):
    """Collection of per-section visual strategies."""

    strategies: list[SectionStrategy] = Field(default_factory=list)


class ShotQueries(BaseModel):
    """English search queries, ranked alternates, negative terms, and target framing."""

    primary: str = "cinematic abstract light background"
    alternates: list[str] = Field(default_factory=list)
    negative_keywords: list[str] = Field(
        default_factory=lambda: ["watermark", "blurry", "text overlay", "cartoon"]
    )
    orientation: Orientation = "portrait"


class FallbackStep(BaseModel):
    """Single fallback instruction if Phase 4 cannot find the primary shot."""

    shot_type: ShotType = "stock_image"
    query: str = ""
    produced_by: ProducedBy = "asset_hunter"

    @model_validator(mode="after")
    def _sync_producer(self) -> FallbackStep:
        self.produced_by = infer_produced_by(self.shot_type)
        return self


class Shot(BaseModel):
    """Single planned visual shot locked to voiceover timing and cut candidates."""

    id: str = Field(default_factory=lambda: _short_brain_id("shot"))
    beat_id: str = ""
    start: float = Field(default=0.0, ge=0.0)
    end: float = Field(default=2.0, gt=0.0)
    duration: float = Field(default=2.0, gt=0.0)
    narration_text: str = ""
    visual_intent: str = ""
    shot_type: ShotType = "stock_video"
    produced_by: ProducedBy = "asset_hunter"
    queries: ShotQueries = Field(default_factory=ShotQueries)
    camera_motion: CameraMotion = "drift"
    transition_in: str = "cut"
    transition_out: str = "cut"
    caption_emphasis: list[str] = Field(default_factory=list)
    sfx_cue: str = "none"
    mood: str = "focused"
    fallback_chain: list[FallbackStep] = Field(default_factory=list)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    rationale: str = ""

    @model_validator(mode="after")
    def _normalize_duration_and_producer(self) -> Shot:
        if self.end <= self.start:
            self.end = round(self.start + max(0.8, self.duration), 4)
        self.duration = round(self.end - self.start, 4)
        self.produced_by = infer_produced_by(self.shot_type)
        return self


class CoverageStats(BaseModel):
    """Timeline coverage summary for a ShotPlan."""

    voiceover_duration: float = 0.0
    covered_duration: float = 0.0
    coverage_ratio: float = 0.0
    gap_count: int = 0
    overlap_count: int = 0
    cut_aligned_ratio: float = 0.0


class VarietyStats(BaseModel):
    """Visual diversity summary across all shots in a ShotPlan."""

    shot_count: int = 0
    average_shot_duration: float = 0.0
    unique_shot_types: int = 0
    max_type_streak: int = 0
    unique_primary_queries: int = 0
    shot_type_counts: dict[str, int] = Field(default_factory=dict)
    motion_counts: dict[str, int] = Field(default_factory=dict)


class ScoreBreakdown(BaseModel):
    """Documented 0-100 plan_score breakdown across 7 editorial dimensions."""

    total: float = Field(default=0.0, ge=0.0, le=100.0)
    coverage: float = Field(default=0.0, ge=0.0, le=20.0)
    timing: float = Field(default=0.0, ge=0.0, le=15.0)
    cut_alignment: float = Field(default=0.0, ge=0.0, le=15.0)
    variety: float = Field(default=0.0, ge=0.0, le=15.0)
    query_quality: float = Field(default=0.0, ge=0.0, le=15.0)
    hook: float = Field(default=0.0, ge=0.0, le=10.0)
    fallback_readiness: float = Field(default=0.0, ge=0.0, le=10.0)
    notes: list[str] = Field(default_factory=list)


class PlanValidationIssue(BaseModel):
    """Deterministic validation finding on a ShotPlan."""

    code: str
    severity: Literal["error", "warning"]
    shot_id: str = ""
    message: str
    fix_hint: str


class CriticPatchOp(BaseModel):
    """Strict patch operation returned by the senior-editor Critic stage."""

    op: Literal["replace_shot", "split_shot", "merge_shots", "change_query", "change_type"]
    shot_id: str
    second_shot_id: str = ""
    split_time: float | None = None
    new_query: str = ""
    new_alternates: list[str] = Field(default_factory=list)
    new_shot_type: ShotType | None = None
    visual_intent: str = ""
    camera_motion: CameraMotion | None = None
    reason: str = ""


class CriticReport(BaseModel):
    """Structured review output from the Critic LLM call."""

    summary: str = ""
    issues: list[str] = Field(default_factory=list)
    patches: list[CriticPatchOp] = Field(default_factory=list)


class ShotPlan(BaseModel):
    """Complete validated shot-by-shot visual plan ready for Phase 4 & Phase 5."""

    schema_version: str = BRAIN_SCHEMA_VERSION
    source_analysis_hash: str = ""
    format: VideoFormat = "short"
    style_preset: str = "documentary-dark"
    shots: list[Shot] = Field(default_factory=list)
    coverage_stats: CoverageStats = Field(default_factory=CoverageStats)
    variety_stats: VarietyStats = Field(default_factory=VarietyStats)
    warnings: list[str] = Field(default_factory=list)
    repair_log: list[str] = Field(default_factory=list)
    plan_score: float = Field(default=0.0, ge=0.0, le=100.0)
    score_breakdown: ScoreBreakdown = Field(default_factory=ScoreBreakdown)


class StageFailure(BaseModel):
    """Typed non-throwing failure record when LLM calls + repairs exhaust so no-LLM fallback can take over."""

    stage: str
    reason: str
    attempts: int = 0
    used_fallback_prompt: bool = False
    raw_excerpt: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
