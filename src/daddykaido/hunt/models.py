"""Pydantic v2 contracts for Phase 4 'Hunter' (Asset Hunter): License, Candidate, ScoredCandidate, HuntResult & HuntConfig."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

MediaKind = Literal["video", "image", "audio"]
OrientationKind = Literal["portrait", "landscape", "square"]
HuntStatus = Literal["resolved", "substituted", "unresolved", "skipped_render_engine"]
PolicyPreset = Literal["strict", "relaxed", "custom"]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(tz=timezone.utc).isoformat()


class License(BaseModel):
    """Normalized media license metadata with legal flags for editorial/monetized video usage."""

    id: str = Field(..., description="Canonical identifier: cc0, pdm, usgov, pexels, pixabay, cc-by-4.0, cc-by-sa-4.0, etc.")
    name: str = Field(..., description="Human-readable license name.")
    url: str = Field(default="", description="Official license deed or terms URL.")
    commercial_ok: bool = Field(default=False, description="True if commercial/monetized video distribution is allowed.")
    attribution_required: bool = Field(default=False, description="True if author attribution is legally required.")
    share_alike: bool = Field(default=False, description="True if derivative video must be licensed under same SA terms.")
    no_derivatives: bool = Field(default=False, description="True if editing/cropping/mixing is prohibited (ND).")
    requires_credit_text: bool = Field(
        default=False,
        description="True if source/license requests or mandates a credit line in credits.txt.",
    )


class Rendition(BaseModel):
    """Single downloadable rendition/file variant offered by an asset source."""

    url: str
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    fps: float = Field(default=0.0, ge=0.0)
    size: int = Field(default=0, ge=0, description="File size in bytes when reported by source.")
    mime: str = Field(default="video/mp4")
    quality: str = Field(default="")


class Candidate(BaseModel):
    """Normalized media candidate returned by any source plugin (video, image, or future audio)."""

    source: str = Field(..., description="Source slug: pexels, pixabay, wikimedia, nasa, openverse, internet_archive, fake, library.")
    source_id: str = Field(..., description="Unique item identifier within the source.")
    kind: MediaKind = "video"
    page_url: str = ""
    title: str = ""
    tags: list[str] = Field(default_factory=list)
    description: str = ""
    author: str = ""
    author_url: str = ""
    duration: float = Field(default=0.0, ge=0.0)
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    fps: float = Field(default=0.0, ge=0.0)
    orientation: OrientationKind = "portrait"
    renditions: list[Rendition] = Field(default_factory=list)
    preview_url: str = ""
    preview_local_path: str = Field(default="", description="Local cached preview frame path preserved for Phase 6 Vision QA.")
    license: License
    retrieved_at: str = Field(default_factory=utc_now_iso)
    raw_ref: dict[str, Any] = Field(default_factory=dict, description="Compact source metadata snapshot for license evidence.")
    phash: str = Field(default="", description="64-bit hex dHash when computed from preview frame.")


class CandidateScoreBreakdown(BaseModel):
    """Weighted sub-scores (each 0.0-1.0 before weighting) and penalties for explainable ranking."""

    text_relevance: float = Field(default=0.0, ge=0.0, le=1.0)
    technical_fit: float = Field(default=0.0, ge=0.0, le=1.0)
    style_fit: float = Field(default=0.5, ge=0.0, le=1.0)
    source_prior: float = Field(default=0.5, ge=0.0, le=1.0)
    diversity_penalty: float = Field(default=0.0, ge=0.0, le=1.0)
    freshness_penalty: float = Field(default=0.0, ge=0.0, le=1.0)
    llm_rerank_bonus: float = Field(default=0.0, ge=-0.25, le=0.25)
    chosen_rendition_url: str = ""


class ScoredCandidate(BaseModel):
    """Ranked candidate paired with its final [0, 1] score, breakdown, reasons, and warnings."""

    candidate: Candidate
    score: float = Field(default=0.0, ge=0.0, le=1.0)
    score_breakdown: CandidateScoreBreakdown = Field(default_factory=CandidateScoreBreakdown)
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class HuntAttemptLog(BaseModel):
    """Single logged step in a shot's query/source/fallback resolution ladder."""

    step: str
    query: str
    kind: MediaKind = "video"
    sources_queried: list[str] = Field(default_factory=list)
    candidates_found: int = 0
    policy_passed: int = 0
    best_score: float = 0.0
    note: str = ""


class HuntResult(BaseModel):
    """Resolution outcome for one Shot in ShotPlan."""

    shot_id: str
    status: HuntStatus
    chosen_asset_id: str | None = None
    chosen_candidate: ScoredCandidate | None = None
    backups: list[ScoredCandidate] = Field(default_factory=list)
    backup_asset_ids: list[str] = Field(default_factory=list)
    top_candidates: list[ScoredCandidate] = Field(default_factory=list)
    attempts: list[HuntAttemptLog] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    substituted_shot_type: str | None = None
    substituted_produced_by: str | None = None


class SourceLimitSettings(BaseModel):
    """Per-source rate-limit, cache TTL, and enablement defaults."""

    enabled: bool = True
    requests_per_window: int = Field(default=60, ge=1)
    window_seconds: float = Field(default=60.0, gt=0.0)
    monthly_quota: int | None = None
    cache_ttl_hours: float = Field(default=24.0, ge=0.1)


class RankingWeights(BaseModel):
    """Documented numeric ranking weights and thresholds for Phase 4."""

    text_weight: float = Field(default=0.40, ge=0.0, le=1.0)
    technical_weight: float = Field(default=0.35, ge=0.0, le=1.0)
    style_weight: float = Field(default=0.15, ge=0.0, le=1.0)
    source_prior_weight: float = Field(default=0.10, ge=0.0, le=1.0)
    acceptance_threshold: float = Field(default=0.42, ge=0.05, le=0.98)
    top_k_style_previews: int = Field(default=4, ge=0, le=12)
    min_slowdown_factor: float = Field(default=0.75, ge=0.5, le=1.0)
    ken_burns_overscan: float = Field(default=1.30, ge=1.0, le=2.0)
    max_file_size_mb: float = Field(default=180.0, gt=1.0)
    phash_duplicate_distance: int = Field(default=10, ge=0, le=64)
    recent_projects_window: int = Field(default=5, ge=1, le=50)
    source_priors: dict[str, float] = Field(
        default_factory=lambda: {
            "library": 0.95,
            "pexels": 0.92,
            "pixabay": 0.86,
            "nasa": 0.84,
            "wikimedia": 0.78,
            "openverse": 0.74,
            "internet_archive": 0.68,
            "fake": 0.80,
        }
    )


def default_source_limits() -> dict[str, SourceLimitSettings]:
    """Official polite rate limits & cache TTLs per source (Pixabay >= 24h mandatory)."""
    return {
        "pexels": SourceLimitSettings(enabled=True, requests_per_window=200, window_seconds=3600.0, monthly_quota=20000, cache_ttl_hours=24.0),
        "pixabay": SourceLimitSettings(enabled=True, requests_per_window=100, window_seconds=60.0, monthly_quota=None, cache_ttl_hours=24.0),
        "wikimedia": SourceLimitSettings(enabled=True, requests_per_window=30, window_seconds=60.0, monthly_quota=None, cache_ttl_hours=24.0),
        "nasa": SourceLimitSettings(enabled=True, requests_per_window=50, window_seconds=60.0, monthly_quota=None, cache_ttl_hours=24.0),
        "openverse": SourceLimitSettings(enabled=True, requests_per_window=30, window_seconds=60.0, monthly_quota=None, cache_ttl_hours=24.0),
        "internet_archive": SourceLimitSettings(enabled=False, requests_per_window=20, window_seconds=60.0, monthly_quota=None, cache_ttl_hours=24.0),
        "fake": SourceLimitSettings(enabled=False, requests_per_window=1000, window_seconds=60.0, monthly_quota=None, cache_ttl_hours=24.0),
    }


class HuntConfig(BaseModel):
    """Phase 4 'Hunter' configuration block embedded in AppConfig."""

    policy_preset: PolicyPreset = "strict"
    custom_allowed_licenses: list[str] = Field(default_factory=list)
    credit_pexels_by_default: bool = True
    credit_pixabay_by_default: bool = False
    library_first: bool = True
    download_backup_per_shot: bool = True
    max_concurrent_downloads: int = Field(default=3, ge=1, le=10)
    download_timeout_seconds: float = Field(default=90.0, gt=5.0)
    enable_llm_rerank: bool = False
    max_rerank_calls: int = Field(default=6, ge=0, le=50)
    sources: dict[str, SourceLimitSettings] = Field(default_factory=default_source_limits)
    weights: RankingWeights = Field(default_factory=RankingWeights)
