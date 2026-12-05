"""Hallucination, silence-ghost, repetition-loop, and low-confidence guards (never silent—always warns)."""

from __future__ import annotations

import math

import numpy as np

from daddykaido.hear.engines.base import RawSegment, RawTranscript, RawWord


def _segment_rms_db(samples: np.ndarray, sample_rate: int, start: float, end: float) -> float:
    if len(samples) == 0:
        return -80.0
    i0 = max(0, int(round(start * sample_rate)))
    i1 = min(len(samples), max(i0 + 1, int(round(end * sample_rate))))
    window = samples[i0:i1]
    if len(window) == 0:
        return -80.0
    rms = float(np.sqrt(np.mean(window * window) + 1e-12))
    return 20.0 * math.log10(max(rms, 1e-6))


def collapse_ngram_loops(words: list[RawWord], max_n: int = 4, min_repeats: int = 3) -> tuple[list[RawWord], list[str]]:
    """Collapse consecutive repeated n-gram loops (e.g. 'thank you thank you thank you') and return warnings."""
    if len(words) < min_repeats:
        return list(words), []

    cleaned = list(words)
    warnings: list[str] = []

    for n in range(1, max_n + 1):
        out: list[RawWord] = []
        i = 0
        while i < len(cleaned):
            if i + n * min_repeats <= len(cleaned):
                pattern = [w.text.strip().lower().strip(".,!?") for w in cleaned[i : i + n]]
                if all(pattern):
                    reps = 1
                    while i + (reps + 1) * n <= len(cleaned):
                        nxt = [w.text.strip().lower().strip(".,!?") for w in cleaned[i + reps * n : i + (reps + 1) * n]]
                        if nxt == pattern:
                            reps += 1
                        else:
                            break
                    if reps >= min_repeats:
                        t_start = cleaned[i].start
                        t_end = cleaned[i + reps * n - 1].end
                        phrase = " ".join(w.text for w in cleaned[i : i + n])
                        warnings.append(
                            f"Collapsed ASR repetition loop '{phrase}' repeated {reps}x at {t_start:.2f}s-{t_end:.2f}s."
                        )
                        out.extend(cleaned[i : i + n])
                        i += reps * n
                        continue
            out.append(cleaned[i])
            i += 1
        cleaned = out

    return cleaned, warnings


def apply_transcript_guards(
    transcript: RawTranscript,
    samples: np.ndarray,
    sample_rate: int = 16000,
    noise_floor_db: float = -60.0,
    no_speech_threshold: float = 0.70,
    low_confidence_threshold: float = 0.50,
) -> tuple[RawTranscript, list[str]]:
    """Filter silence hallucinations, collapse repeated n-gram loops, and flag low-confidence spans with warnings."""
    warnings: list[str] = list(transcript.notices)
    kept_segments: list[RawSegment] = []
    silence_ceiling_db = max(-45.0, noise_floor_db + 8.0)

    for seg in transcript.segments:
        seg_db = _segment_rms_db(samples, sample_rate, seg.start, seg.end)
        is_measured_silence = len(samples) > 0 and seg_db <= silence_ceiling_db

        if seg.no_speech_prob >= no_speech_threshold and (is_measured_silence or seg.no_speech_prob >= 0.88):
            warnings.append(
                f"Dropped likely silence hallucination at {seg.start:.2f}s-{seg.end:.2f}s "
                f"(no_speech_prob={seg.no_speech_prob:.2f}, rms={seg_db:.1f} dBFS): '{seg.text}'."
            )
            continue

        deduped_words, loop_warnings = collapse_ngram_loops(seg.words)
        warnings.extend(loop_warnings)

        low_words = [w for w in deduped_words if w.probability < low_confidence_threshold]
        if low_words or seg.probability < low_confidence_threshold:
            sample_txt = " ".join(w.text for w in low_words[:5]) or seg.text[:40]
            warnings.append(
                f"Low ASR confidence ({seg.probability:.2f}) at {seg.start:.2f}s-{seg.end:.2f}s near '{sample_txt}'."
            )

        updated_seg = seg.model_copy(
            update={
                "words": deduped_words,
                "text": " ".join(w.text for w in deduped_words) if deduped_words else seg.text,
            }
        )
        kept_segments.append(updated_seg)

    guarded = transcript.model_copy(update={"segments": kept_segments})
    return guarded, warnings
