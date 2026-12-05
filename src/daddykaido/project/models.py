"""Pydantic v2 models for the Daddy Kaido JSON project format."""

from __future__ import annotations

import uuid
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, model_validator

from daddykaido.errors import ProjectError

CURRENT_SCHEMA_VERSION = "1.0"
MigrationFn = Callable[[dict[str, Any]], dict[str, Any]]


def generate_short_id(prefix: str = "id") -> str:
    """Generate a compact, AI-friendly unique identifier (e.g. 'clip_a1b2c3d4')."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def snap_to_frame(seconds: float, fps: float) -> float:
    """Snap a timestamp or duration in seconds to the nearest exact frame boundary."""
    if fps <= 0:
        return round(seconds, 6)
    frames = round(seconds * fps)
    return round(frames / fps, 6)


def _migrate_v0_to_v1(raw: dict[str, Any]) -> dict[str, Any]:
    """Upgrade legacy 0.x project dictionaries to schema_version 1.0."""
    upgraded = dict(raw)
    upgraded["schema_version"] = "1.0"
    upgraded.setdefault("markers", [])
    upgraded.setdefault("style", {})
    return upgraded


SCHEMA_MIGRATIONS: dict[str, tuple[str, MigrationFn]] = {"0.1": ("1.0", _migrate_v0_to_v1), "0.9": ("1.0", _migrate_v0_to_v1)}


def migrate_project_dict(raw: dict[str, Any], extra_migrations: dict[str, tuple[str, MigrationFn]] | None = None) -> dict[str, Any]:
    """Run schema_version migration chain until CURRENT_SCHEMA_VERSION is reached."""
    migrations = dict(SCHEMA_MIGRATIONS)
    if extra_migrations:
        migrations.update(extra_migrations)

    data = dict(raw)
    version = str(data.get("schema_version", CURRENT_SCHEMA_VERSION))
    visited: set[str] = set()
    while version != CURRENT_SCHEMA_VERSION:
        if version in visited or version not in migrations:
            raise ProjectError(
                f"Unsupported project schema_version '{version}' (expected '{CURRENT_SCHEMA_VERSION}').",
                fix_hint=f"Update schema_version to '{CURRENT_SCHEMA_VERSION}' or provide a migration.",
            )
        visited.add(version)
        next_version, fn = migrations[version]
        data = fn(data)
        version = next_version
        data["schema_version"] = version
    return data


class ProjectMeta(BaseModel):
    """Canvas dimensions, frame rate, aspect ratio, and computed timeline duration."""

    width: int = Field(default=1080, gt=0)
    height: int = Field(default=1920, gt=0)
    fps: float = Field(default=30.0, gt=0.0)
    aspect: str = "9:16"
    duration: float = Field(default=0.0, ge=0.0)


class Asset(BaseModel):
    """Media file registered in the project with full licensing, provenance, and Phase-3/4 status."""

    id: str = Field(default_factory=lambda: generate_short_id("asset"))
    path: str
    proxy_path: str = ""
    thumbnail_path: str = ""
    type: Literal["video", "audio", "image", "subtitle", "font"] = "video"
    duration: float | None = None
    width: int = 0
    height: int = 0
    fps: float = 0.0
    sha256: str = ""
    license: str = "unknown"
    license_url: str = ""
    author: str = ""
    source_name: str = ""
    source_url: str = ""
    attribution: str = ""
    attribution_required: bool = False
    requires_credit_text: bool = False
    retrieved_at: str = ""
    status: Literal["ready", "pending", "unresolved"] = "ready"
    shot_id: str | None = None


class CropRect(BaseModel):
    """Normalized crop inset values (0.0 to 1.0) from each edge."""

    top: float = Field(default=0.0, ge=0.0, lt=1.0)
    bottom: float = Field(default=0.0, ge=0.0, lt=1.0)
    left: float = Field(default=0.0, ge=0.0, lt=1.0)
    right: float = Field(default=0.0, ge=0.0, lt=1.0)


class Transform(BaseModel):
    """Spatial placement, scale, rotation, opacity, and crop for visual clips."""

    x: float = 0.0
    y: float = 0.0
    scale: float = Field(default=1.0, gt=0.0)
    rotation: float = 0.0
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    crop: CropRect = Field(default_factory=CropRect)


class Keyframe(BaseModel):
    """Animated property keyframe relative to clip start."""
    property: str
    time: float = Field(ge=0.0)
    value: float | int | str
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out", "hold"] = "linear"


class Effect(BaseModel):
    """Plugin-backed visual or audio effect applied to a clip."""
    id: str = Field(default_factory=lambda: generate_short_id("fx"))
    plugin: str
    params: dict[str, Any] = Field(default_factory=dict)


class Transition(BaseModel):
    """Plugin-backed transition entering or leaving a clip."""
    plugin: str
    duration: float = Field(default=0.5, gt=0.0)
    params: dict[str, Any] = Field(default_factory=dict)


class CaptionWord(BaseModel):
    """Single timed word inside a caption block."""
    word: str
    start: float
    end: float


class Clip(BaseModel):
    """Visual/video/overlay timeline clip."""

    id: str = Field(default_factory=lambda: generate_short_id("clip"))
    asset_id: str
    start: float = 0.0
    duration: float = 1.0
    in_point: float = 0.0
    out_point: float | None = None
    speed: float = Field(default=1.0, gt=0.0)
    transform: Transform = Field(default_factory=Transform)
    effects: list[Effect] = Field(default_factory=list)
    transition_in: Transition | None = None
    transition_out: Transition | None = None
    keyframes: list[Keyframe] = Field(default_factory=list)


class AudioClip(BaseModel):
    """Audio timeline clip with gain, fades, and voiceover ducking flag."""

    id: str = Field(default_factory=lambda: generate_short_id("aclip"))
    asset_id: str
    start: float = 0.0
    duration: float = 1.0
    in_point: float = 0.0
    out_point: float | None = None
    speed: float = Field(default=1.0, gt=0.0)
    volume: float = Field(default=1.0, ge=0.0)
    fade_in: float = Field(default=0.0, ge=0.0)
    fade_out: float = Field(default=0.0, ge=0.0)
    ducking: bool = False
    effects: list[Effect] = Field(default_factory=list)
    keyframes: list[Keyframe] = Field(default_factory=list)


class CaptionBlock(BaseModel):
    """Timed on-screen caption block with optional word-level timing and highlights."""

    id: str = Field(default_factory=lambda: generate_short_id("cap"))
    start: float = 0.0
    duration: float = 1.0
    text: str = ""
    words: list[CaptionWord] = Field(default_factory=list)
    style: str = "basic_captions"
    highlight_words: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _derive_text_if_missing(self) -> CaptionBlock:
        if not self.text and self.words:
            self.text = " ".join(w.word for w in self.words)
        return self


class Marker(BaseModel):
    """Named editorial marker on the timeline (beat, chapter, hook, cut, note)."""

    id: str = Field(default_factory=lambda: generate_short_id("mkr"))
    time: float = 0.0
    label: str
    type: str = "note"


class StyleBible(BaseModel):
    """Creative direction settings guiding pacing, color, captions, and audio mood."""

    palette: list[str] = Field(default_factory=lambda: ["#FFFFFF", "#FFD600", "#111111"])
    fonts: list[str] = Field(default_factory=lambda: ["Inter-Bold", "Sans"])
    grade: str = "neutral"
    motion_style: str = "dynamic"
    caption_style: str = "hormozi_clean"
    music_mood: str = "focused"


class Track(BaseModel):
    """Single timeline track holding clips matching its track kind."""

    id: str = Field(default_factory=lambda: generate_short_id("trk"))
    name: str = "Track"
    kind: Literal["video", "audio", "caption", "overlay"] = "video"
    muted: bool = False
    locked: bool = False
    clips: list[Clip] = Field(default_factory=list)
    audio_clips: list[AudioClip] = Field(default_factory=list)
    captions: list[CaptionBlock] = Field(default_factory=list)


class Project(BaseModel):
    """Root Daddy Kaido project document."""

    schema_version: str = CURRENT_SCHEMA_VERSION
    id: str = Field(default_factory=lambda: generate_short_id("proj"))
    name: str = "Untitled Project"
    meta: ProjectMeta = Field(default_factory=ProjectMeta)
    assets: dict[str, Asset] = Field(default_factory=dict)
    tracks: list[Track] = Field(default_factory=list)
    markers: list[Marker] = Field(default_factory=list)
    style: StyleBible = Field(default_factory=StyleBible)
    export: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _apply_migrations(cls, value: Any) -> Any:
        return migrate_project_dict(value) if isinstance(value, dict) else value

    @model_validator(mode="after")
    def snap_all_times(self) -> Project:
        """Snap every timeline timestamp and duration to the project's frame grid."""
        fps = self.meta.fps
        max_end = 0.0
        for asset in self.assets.values():
            if asset.duration is not None:
                asset.duration = snap_to_frame(asset.duration, fps)
        for track in self.tracks:
            for clip in track.clips:
                clip.start, clip.duration, clip.in_point = (
                    snap_to_frame(clip.start, fps), snap_to_frame(clip.duration, fps), snap_to_frame(clip.in_point, fps)
                )
                raw_out = (clip.in_point + clip.duration * clip.speed) if clip.out_point is None else clip.out_point
                clip.out_point = snap_to_frame(raw_out, fps)
                for kf in clip.keyframes:
                    kf.time = snap_to_frame(kf.time, fps)
                if clip.transition_in:
                    clip.transition_in.duration = snap_to_frame(clip.transition_in.duration, fps)
                if clip.transition_out:
                    clip.transition_out.duration = snap_to_frame(clip.transition_out.duration, fps)
                max_end = max(max_end, clip.start + clip.duration)
            for aclip in track.audio_clips:
                aclip.start, aclip.duration, aclip.in_point = (
                    snap_to_frame(aclip.start, fps), snap_to_frame(aclip.duration, fps), snap_to_frame(aclip.in_point, fps)
                )
                raw_aout = (aclip.in_point + aclip.duration * aclip.speed) if aclip.out_point is None else aclip.out_point
                aclip.out_point = snap_to_frame(raw_aout, fps)
                aclip.fade_in, aclip.fade_out = snap_to_frame(aclip.fade_in, fps), snap_to_frame(aclip.fade_out, fps)
                for kf in aclip.keyframes:
                    kf.time = snap_to_frame(kf.time, fps)
                max_end = max(max_end, aclip.start + aclip.duration)
            for cap in track.captions:
                cap.start, cap.duration = snap_to_frame(cap.start, fps), snap_to_frame(cap.duration, fps)
                for word in cap.words:
                    word.start, word.end = snap_to_frame(word.start, fps), snap_to_frame(word.end, fps)
                max_end = max(max_end, cap.start + cap.duration)
        for marker in self.markers:
            marker.time = snap_to_frame(marker.time, fps)
        self.meta.duration = snap_to_frame(max_end, fps)
        return self

    def recalculate_duration(self) -> float:
        """Re-snap times and recompute total project duration in seconds."""
        self.snap_all_times()
        return self.meta.duration
