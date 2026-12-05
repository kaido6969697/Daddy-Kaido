"""Abstract STT engine interface, RawTranscript contracts, and capability descriptors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field


class EngineCapabilities(BaseModel):
    """Declared capabilities of a speech-to-text engine."""

    offline: bool = True
    cloud: bool = False
    languages: list[str] = Field(default_factory=lambda: ["auto", "en", "hi", "ur"])
    max_file_mb: float | None = None


class RawWord(BaseModel):
    """Raw word emitted by an STT engine prior to prosody/alignment enrichment."""

    text: str
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    probability: float = Field(default=1.0, ge=0.0, le=1.0)


class RawSegment(BaseModel):
    """Raw segment emitted by an STT engine."""

    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    text: str = ""
    words: list[RawWord] = Field(default_factory=list)
    probability: float = Field(default=1.0, ge=0.0, le=1.0)
    no_speech_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    language: str = "en"


class RawTranscript(BaseModel):
    """Unified output of any STTEngine implementation."""

    engine: str
    model: str
    language: str = "en"
    language_probability: float = Field(default=1.0, ge=0.0, le=1.0)
    segments: list[RawSegment] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)


ProgressCallback = Callable[[float], None]


class STTEngine(ABC):
    """Abstract speech-to-text engine loaded lazily via the 'stt' plugin system."""

    engine_name: str = "base"
    capabilities: EngineCapabilities = EngineCapabilities()

    @abstractmethod
    def is_available(self) -> tuple[bool, str]:
        """Return (available, fix_hint_if_not_available) without importing heavy libs at module load."""

    @abstractmethod
    def transcribe(
        self,
        wav_path: Path,
        language: str = "auto",
        initial_prompt: str | None = None,
        word_timestamps: bool = True,
        progress_cb: ProgressCallback | None = None,
    ) -> RawTranscript:
        """Transcribe a 16 kHz mono WAV file into a RawTranscript."""
