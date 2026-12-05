"""NumPy-only acoustic prosody analysis: RMS dB, autocorrelation F0 pitch, duration stretch, emphasis, and 1s intensity.

IMPORTANT SCIENTIFIC NOTE:
All metrics computed in this module (RMS energy, F0 pitch delta vs speaker median,
syllable/character-normalized duration stretch, and preceding pause length) are strictly
ACOUSTIC PROXIES for vocal emphasis and delivery intensity. They are NOT true psychological
or semantic emotion detection—they measure how loudly, high, slowly, or deliberately a
speaker articulated a word relative to their own baseline in the same recording.
"""

from __future__ import annotations

import math

import numpy as np

from daddykaido.hear.models import Word


def _estimate_f0_autocorr(
    window: np.ndarray,
    sample_rate: int = 16000,
    fmin: float = 75.0,
    fmax: float = 420.0,
) -> float:
    """Estimate fundamental frequency (Hz) on voiced frames via normalized autocorrelation (0.0 if unvoiced)."""
    frame_size = int(0.032 * sample_rate)  # 32 ms frame
    hop = int(0.016 * sample_rate)         # 16 ms hop
    if len(window) < frame_size:
        return 0.0

    min_lag = max(1, int(sample_rate / fmax))
    max_lag = min(frame_size - 1, int(sample_rate / fmin))
    if max_lag <= min_lag:
        return 0.0

    voiced_f0s: list[float] = []
    for start in range(0, len(window) - frame_size + 1, hop):
        frame = window[start : start + frame_size].astype(np.float64)
        frame = frame - np.mean(frame)
        energy = float(np.dot(frame, frame))
        if energy < 1e-5:
            continue
        # Zero-crossing rate guard against unvoiced fricatives (/s/, /sh/)
        zcr = float(np.mean(np.abs(np.diff(np.signbit(frame)))))
        if zcr > 0.35:
            continue

        corr_full = np.correlate(frame, frame, mode="full")
        corr = corr_full[frame_size - 1 :]
        if corr[0] <= 1e-9:
            continue
        segment = corr[min_lag : max_lag + 1]
        best_rel = int(np.argmax(segment))
        peak_val = float(segment[best_rel]) / float(corr[0])
        if peak_val >= 0.32:
            lag = min_lag + best_rel
            voiced_f0s.append(sample_rate / float(lag))

    if not voiced_f0s:
        return 0.0
    return round(float(np.median(np.array(voiced_f0s, dtype=np.float64))), 2)


def _robust_zscore(values: np.ndarray) -> np.ndarray:
    """Compute outlier-resistant z-scores using median and MAD (falling back to std)."""
    if len(values) <= 1:
        return np.zeros_like(values, dtype=np.float64)
    med = float(np.median(values))
    mad = float(np.median(np.abs(values - med))) * 1.4826
    scale = mad if mad > 1e-4 else float(np.std(values))
    if scale <= 1e-6:
        return np.zeros_like(values, dtype=np.float64)
    return (values - med) / scale


def populate_word_pauses(words: list[Word], total_duration: float) -> list[Word]:
    """Compute pause_before and pause_after (seconds) for an ordered word sequence."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w.start, w.end))
    out: list[Word] = []
    for idx, w in enumerate(ordered):
        prev_end = ordered[idx - 1].end if idx > 0 else 0.0
        next_start = ordered[idx + 1].start if idx + 1 < len(ordered) else max(total_duration, w.end)
        p_before = round(max(0.0, w.start - prev_end), 4)
        p_after = round(max(0.0, next_start - w.end), 4)
        out.append(w.model_copy(update={"pause_before": p_before, "pause_after": p_after}))
    return out


def analyze_prosody(
    words: list[Word],
    samples: np.ndarray,
    sample_rate: int = 16000,
    total_duration: float | None = None,
) -> tuple[list[Word], list[float]]:
    """Enrich words with RMS energy_db, pitch_hz, pitch_delta, and emphasis (0-1), plus 1s intensity curve.

    Documented Emphasis Formula (acoustic proxy, NOT emotion detection):
      raw_score = 0.40 * z(energy_db)
                + 0.25 * max(0, z(pitch_delta))
                + 0.20 * max(0, z(duration_stretch))
                + 0.15 * max(0, z(pause_before))
      emphasis = clip(1 / (1 + exp(-1.15 * raw_score)), 0.0, 1.0)
    """
    dur = total_duration if total_duration is not None else (len(samples) / float(max(1, sample_rate)))
    intensity_1s = build_intensity_curve_1s(samples, sample_rate, dur)
    if not words:
        return [], intensity_1s

    paused_words = populate_word_pauses(words, total_duration=dur)
    n = len(paused_words)

    energies = np.zeros(n, dtype=np.float64)
    pitches = np.zeros(n, dtype=np.float64)
    stretches = np.zeros(n, dtype=np.float64)
    pauses_before = np.zeros(n, dtype=np.float64)

    # Expected seconds per character baseline across speaker's utterance
    total_chars = sum(max(1, len(w.text.strip(".,!?।\"'"))) for w in paused_words)
    total_word_dur = sum(max(0.03, w.end - w.start) for w in paused_words)
    sec_per_char = max(0.025, total_word_dur / max(1, total_chars))

    for idx, w in enumerate(paused_words):
        i0 = max(0, int(round(w.start * sample_rate)))
        i1 = min(len(samples), max(i0 + 1, int(round(w.end * sample_rate))))
        seg = samples[i0:i1] if len(samples) > 0 else np.zeros(160, dtype=np.float32)
        if len(seg) > 0:
            rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
            energies[idx] = round(20.0 * math.log10(max(rms, 1e-6)), 2)
            pitches[idx] = _estimate_f0_autocorr(seg, sample_rate=sample_rate)
        else:
            energies[idx] = -65.0
            pitches[idx] = 0.0

        char_len = max(1, len(w.text.strip(".,!?।\"'")))
        expected_dur = char_len * sec_per_char
        actual_dur = max(0.03, w.end - w.start)
        stretches[idx] = actual_dur / max(0.03, expected_dur)
        pauses_before[idx] = w.pause_before

    voiced_mask = pitches > 0.0
    speaker_median_f0 = float(np.median(pitches[voiced_mask])) if np.any(voiced_mask) else 0.0
    pitch_deltas = np.where(voiced_mask, pitches - speaker_median_f0, 0.0)

    z_energy = _robust_zscore(energies)
    z_pitch = _robust_zscore(pitch_deltas) if np.any(voiced_mask) else np.zeros(n)
    z_stretch = _robust_zscore(stretches)
    z_pause = _robust_zscore(pauses_before)

    enriched: list[Word] = []
    for idx, w in enumerate(paused_words):
        raw_score = (
            0.40 * float(z_energy[idx])
            + 0.25 * max(0.0, float(z_pitch[idx]))
            + 0.20 * max(0.0, float(z_stretch[idx]))
            + 0.15 * max(0.0, float(z_pause[idx]))
        )
        # Logistic squash centered at speaker's neutral delivery -> ~0.50 baseline, >0.72 strong emphasis
        emphasis = 1.0 / (1.0 + math.exp(-1.15 * raw_score))
        if w.is_filler:
            emphasis *= 0.35
        enriched.append(
            w.model_copy(
                update={
                    "energy_db": round(float(energies[idx]), 2),
                    "pitch_hz": round(float(pitches[idx]), 2),
                    "pitch_delta": round(float(pitch_deltas[idx]), 2),
                    "emphasis": round(min(1.0, max(0.0, emphasis)), 3),
                }
            )
        )

    return enriched, intensity_1s


def build_intensity_curve_1s(samples: np.ndarray, sample_rate: int = 16000, duration: float | None = None) -> list[float]:
    """Compute a normalized [0.0, 1.0] acoustic energy curve sampled at 1-second buckets."""
    total_s = duration if duration is not None else (len(samples) / float(max(1, sample_rate)))
    n_sec = max(1, int(math.ceil(max(0.1, total_s))))
    if len(samples) == 0:
        return [0.0] * n_sec

    db_vals: list[float] = []
    for sec in range(n_sec):
        i0 = sec * sample_rate
        i1 = min(len(samples), (sec + 1) * sample_rate)
        if i0 >= len(samples) or i1 <= i0:
            db_vals.append(-70.0)
            continue
        chunk = samples[i0:i1]
        rms = float(np.sqrt(np.mean(chunk * chunk) + 1e-12))
        db_vals.append(20.0 * math.log10(max(rms, 1e-6)))

    arr = np.array(db_vals, dtype=np.float64)
    lo = float(np.percentile(arr, 10))
    hi = float(np.percentile(arr, 95))
    span = max(6.0, hi - lo)
    normed = np.clip((arr - lo) / span, 0.0, 1.0)
    return [round(float(v), 3) for v in normed]
