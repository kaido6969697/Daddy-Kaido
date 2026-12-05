"""Pydantic v2 data contracts for Phase 2 'Kaan' (Hear) voiceover analysis."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

HEAR_SCHEMA_VERSION = "1.0"

BeatLabel = Literal["hook", "setup", "build", "turn", "payoff", "outro", "other"]
CutReason = Literal["sentence_end", "long_pause", "emphasis_drop", "breath", "topic_shift"]
PauseClass = Literal["micro", "short", "natural", "long"]


def _short_hear_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


class AudioAnalysisInfo(BaseModel):
    """Technical loudness, peak, clipping, and noise floor metrics for an ingested voiceover."""

    source_path: str
    analysis_wav_path: str = ""
    duration: float = Field(default=0.0, ge=0.0)
    sample_rate: int = 16000
    channels: int = 1
    integrated_lufs: float = -24.0
    peak_db: float = -60.0
    clipping_detected: bool = False
    noise_floor_db: float = -65.0


class SegmentLanguage(BaseModel):
    """Per-segment language tag and detection probability."""

    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    language: str = "en"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class LanguageInfo(BaseModel):
    """Overall and per-segment language metadata plus output_script setting."""

    detected_language: str = "en"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    output_script: Literal["as_asr", "roman", "devanagari"] = "as_asr"
    segment_languages: list[SegmentLanguage] = Field(default_factory=list)


class Word(BaseModel):
    """Single timed word enriched with acoustic prosody, alignment source, and pause bounds."""

    id: str = Field(default_factory=lambda: _short_hear_id("w"))
    text: str
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: Literal["asr", "script", "interpolated"] = "asr"
    energy_db: float = -40.0
    pitch_hz: float = 0.0
    pitch_delta: float = 0.0
    emphasis: float = Field(default=0.0, ge=0.0, le=1.0)
    is_filler: bool = False
    pause_before: float = Field(default=0.0, ge=0.0)
    pause_after: float = Field(default=0.0, ge=0.0)


class Sentence(BaseModel):
    """Sentence-level span grouping Word IDs with local speaking rate and peak emphasis."""

    id: str = Field(default_factory=lambda: _short_hear_id("sent"))
    text: str
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    word_ids: list[str] = Field(default_factory=list)
    wpm: float = Field(default=0.0, ge=0.0)
    emphasis_peak: float = Field(default=0.0, ge=0.0, le=1.0)


class Beat(BaseModel):
    """Editorial rhythm beat (typically 1.5s - 6.0s) with heuristic story label and intensity."""

    id: str = Field(default_factory=lambda: _short_hear_id("beat"))
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    sentence_ids: list[str] = Field(default_factory=list)
    label: BeatLabel = "other"
    intensity: float = Field(default=0.0, ge=0.0, le=1.0)


class Section(BaseModel):
    """Macro narrative section grouping contiguous Beats across major pauses or pace shifts."""

    id: str = Field(default_factory=lambda: _short_hear_id("sec"))
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    beat_ids: list[str] = Field(default_factory=list)


class CutCandidate(BaseModel):
    """Ranked editorial cut timestamp with reasons and recommended shot hold bounds."""

    time: float = Field(ge=0.0)
    score: float = Field(default=0.5, ge=0.0, le=1.0)
    reasons: list[CutReason] = Field(default_factory=list)
    min_hold: float = Field(default=1.5, gt=0.0)
    max_hold: float = Field(default=4.0, gt=0.0)


class WpmPoint(BaseModel):
    """Speaking rate sample over a 5-second window."""

    time: float = Field(ge=0.0)
    wpm: float = Field(ge=0.0)


class AnalysisStats(BaseModel):
    """Global speaking rate, pause histogram, speech ratio, and 1-second intensity curve."""

    average_wpm: float = Field(default=0.0, ge=0.0)
    wpm_curve_5s: list[WpmPoint] = Field(default_factory=list)
    pause_histogram: dict[PauseClass, int] = Field(
        default_factory=lambda: {"micro": 0, "short": 0, "natural": 0, "long": 0}
    )
    speech_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    intensity_curve_1s: list[float] = Field(default_factory=list)


class AlignmentReport(BaseModel):
    """Quality telemetry when aligning spoken ASR output against a user-supplied script."""

    used_script: bool = False
    percent_matched: float = 0.0
    matched_words: int = 0
    interpolated_words: int = 0
    extra_asr_words: int = 0
    uncertain_spans: list[dict[str, Any]] = Field(default_factory=list)


class TimeAnchor(BaseModel):
    """Piecewise-linear anchor mapping original timeline seconds <-> pause-shortened seconds."""

    orig_start: float
    orig_end: float
    clean_start: float
    clean_end: float


class TimeMap(BaseModel):
    """Bi-directional monotonic time mapper between original audio and cleaned audio."""

    original_duration: float = 0.0
    cleaned_duration: float = 0.0
    anchors: list[TimeAnchor] = Field(default_factory=list)

    def map(self, orig_time: float) -> float:
        """Convert an original audio timestamp (seconds) into cleaned audio timestamp."""
        t = max(0.0, float(orig_time))
        if not self.anchors:
            return round(t, 4)
        for seg in self.anchors:
            if seg.orig_start - 1e-6 <= t <= seg.orig_end + 1e-6:
                orig_span = seg.orig_end - seg.orig_start
                clean_span = seg.clean_end - seg.clean_start
                if orig_span <= 1e-6:
                    return round(seg.clean_start, 4)
                ratio = (t - seg.orig_start) / orig_span
                return round(seg.clean_start + ratio * clean_span, 4)
        if t > self.anchors[-1].orig_end:
            delta = t - self.anchors[-1].orig_end
            return round(self.anchors[-1].clean_end + delta, 4)
        return 0.0

    def inverse_map(self, clean_time: float) -> float:
        """Convert a cleaned audio timestamp (seconds) back into the original audio timestamp."""
        ct = max(0.0, float(clean_time))
        if not self.anchors:
            return round(ct, 4)
        for seg in self.anchors:
            if seg.clean_start - 1e-6 <= ct <= seg.clean_end + 1e-6:
                clean_span = seg.clean_end - seg.clean_start
                orig_span = seg.orig_end - seg.orig_start
                if clean_span <= 1e-6:
                    return round(seg.orig_start, 4)
                ratio = (ct - seg.clean_start) / clean_span
                return round(seg.orig_start + ratio * orig_span, 4)
        if ct > self.anchors[-1].clean_end:
            delta = ct - self.anchors[-1].clean_end
            return round(self.anchors[-1].orig_end + delta, 4)
        return 0.0


class VoiceAnalysis(BaseModel):
    """Complete JSON-serializable Phase 2 voiceover understanding document."""

    schema_version: str = HEAR_SCHEMA_VERSION
    engine_used: str = "faster_whisper"
    model_used: str = "small"
    audio: AudioAnalysisInfo
    language: LanguageInfo = Field(default_factory=LanguageInfo)
    words: list[Word] = Field(default_factory=list)
    sentences: list[Sentence] = Field(default_factory=list)
    beats: list[Beat] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    cut_candidates: list[CutCandidate] = Field(default_factory=list)
    stats: AnalysisStats = Field(default_factory=AnalysisStats)
    alignment: AlignmentReport = Field(default_factory=AlignmentReport)
    cleanup_plan: list[dict[str, Any]] = Field(default_factory=list)
    time_map: TimeMap = Field(default_factory=TimeMap)
    warnings: list[str] = Field(default_factory=list)
