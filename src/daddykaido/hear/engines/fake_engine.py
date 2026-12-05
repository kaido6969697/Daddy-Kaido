"""Deterministic fake STT engine for offline tests (scripted timings, low confidence, silence hallucination, loops)."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from daddykaido.hear.engines.base import (
    EngineCapabilities,
    ProgressCallback,
    RawSegment,
    RawTranscript,
    RawWord,
    STTEngine,
)


def _wav_duration(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            return max(0.2, wf.getnframes() / float(wf.getframerate() or 16000))
    except Exception:
        return 4.0


class FakeSTTEngine(STTEngine):
    """Deterministic STT engine returning scripted words/segments and simulating ASR failure modes."""

    engine_name = "fake"
    capabilities = EngineCapabilities(offline=True, cloud=False, languages=["auto", "en", "hi", "ur"])

    def __init__(
        self,
        scripted_segments: list[dict[str, Any]] | None = None,
        scripted_words: list[dict[str, Any]] | None = None,
        language: str = "en",
        simulate_silence_hallucination: bool = False,
        simulate_repetition_loop: bool = False,
        simulate_low_confidence: bool = False,
        **_ignored: Any,
    ) -> None:
        self.scripted_segments = scripted_segments
        self.scripted_words = scripted_words
        self.default_language = language
        self.simulate_silence_hallucination = simulate_silence_hallucination
        self.simulate_repetition_loop = simulate_repetition_loop
        self.simulate_low_confidence = simulate_low_confidence

    def is_available(self) -> tuple[bool, str]:
        return (True, "")

    def transcribe(
        self,
        wav_path: Path,
        language: str = "auto",
        initial_prompt: str | None = None,
        word_timestamps: bool = True,
        progress_cb: ProgressCallback | None = None,
    ) -> RawTranscript:
        dur = _wav_duration(wav_path)
        lang = self.default_language if language in ("", "auto") else language
        base_prob = 0.32 if self.simulate_low_confidence else 0.96

        segments: list[RawSegment] = []
        if self.scripted_segments is not None:
            for item in self.scripted_segments:
                words = [RawWord(**w) for w in item.get("words", [])]
                segments.append(
                    RawSegment(
                        start=float(item["start"]),
                        end=float(item["end"]),
                        text=str(item.get("text") or " ".join(w.text for w in words)),
                        words=words,
                        probability=float(item.get("probability", base_prob)),
                        no_speech_prob=float(item.get("no_speech_prob", 0.02)),
                        language=str(item.get("language", lang)),
                    )
                )
        elif self.scripted_words is not None:
            words = [
                RawWord(
                    text=str(w["text"]),
                    start=float(w["start"]),
                    end=float(w["end"]),
                    probability=float(w.get("probability", base_prob)),
                )
                for w in self.scripted_words
            ]
            if words:
                segments.append(
                    RawSegment(
                        start=words[0].start,
                        end=words[-1].end,
                        text=" ".join(w.text for w in words),
                        words=words,
                        probability=base_prob,
                        no_speech_prob=0.02,
                        language=lang,
                    )
                )
        else:
            default_tokens = ["Most", "editors", "miss", "this", "simple", "hook", "secret."]
            span = min(dur * 0.85, 3.5)
            step = span / len(default_tokens)
            words = [
                RawWord(
                    text=tok,
                    start=round(i * step, 3),
                    end=round((i + 0.85) * step, 3),
                    probability=base_prob,
                )
                for i, tok in enumerate(default_tokens)
            ]
            segments.append(
                RawSegment(
                    start=0.0,
                    end=round(span, 3),
                    text=" ".join(default_tokens),
                    words=words,
                    probability=base_prob,
                    no_speech_prob=0.01,
                    language=lang,
                )
            )

        if self.simulate_repetition_loop:
            t_base = segments[-1].end + 0.1 if segments else 0.0
            rep_tokens = ["thank", "you"] * 6
            rep_words = [
                RawWord(text=t, start=round(t_base + i * 0.12, 3), end=round(t_base + (i + 1) * 0.12, 3), probability=0.7)
                for i, t in enumerate(rep_tokens)
            ]
            segments.append(
                RawSegment(
                    start=round(t_base, 3),
                    end=round(t_base + len(rep_tokens) * 0.12, 3),
                    text=" ".join(rep_tokens),
                    words=rep_words,
                    probability=0.7,
                    no_speech_prob=0.1,
                    language=lang,
                )
            )

        if self.simulate_silence_hallucination:
            t_sil = max(dur - 0.5, (segments[-1].end + 0.2) if segments else 1.0)
            hal_words = [
                RawWord(text="Subscribe", start=round(t_sil, 3), end=round(t_sil + 0.2, 3), probability=0.4),
                RawWord(text="now", start=round(t_sil + 0.2, 3), end=round(t_sil + 0.4, 3), probability=0.4),
            ]
            segments.append(
                RawSegment(
                    start=round(t_sil, 3),
                    end=round(t_sil + 0.4, 3),
                    text="Subscribe now",
                    words=hal_words,
                    probability=0.4,
                    no_speech_prob=0.91,
                    language=lang,
                )
            )

        if progress_cb is not None:
            progress_cb(1.0)
        return RawTranscript(engine=self.engine_name, model="fake-v1", language=lang, segments=segments)
