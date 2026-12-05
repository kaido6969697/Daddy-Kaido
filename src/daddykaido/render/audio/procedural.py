"""Deterministic numpy + stdlib `wave` procedural SFX & mood-bed synthesizer (100% offline, CC0/own, zero external deps)."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

SFX_KINDS: tuple[str, ...] = ("whoosh", "hit", "riser", "click", "tick", "shimmer")

MOOD_SCALE_HZ: dict[str, tuple[float, ...]] = {
    "documentary": (110.0, 164.81, 220.0, 261.63),
    "tense": (98.0, 116.54, 146.83, 207.65),
    "uplifting": (130.81, 164.81, 196.0, 261.63),
    "chill": (110.0, 138.59, 164.81, 246.94),
    "energetic": (146.83, 220.0, 293.66, 369.99),
    "emotional": (110.0, 130.81, 164.81, 220.0),
}


def write_stereo_wav(path: Path, stereo: np.ndarray, sample_rate: int = 48000) -> Path:
    """Write float32 stereo `[-1, 1]` samples (`shape=(N, 2)`) to 16-bit PCM `.wav`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.98, 0.98)
    pcm16 = (clipped * 32767.0).astype("<i2")
    tmp = path.with_suffix(".tmp.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    tmp.replace(path)
    return path


def synthesize_sfx_wav(
    kind: str,
    output_path: Path,
    *,
    seed: int = 42,
    sample_rate: int = 48000,
    duration: float | None = None,
) -> Path:
    """Synthesize a clean, punchy stereo SFX (`whoosh`, `hit`, `riser`, `click`, `tick`, `shimmer`) deterministically."""
    rng = np.random.default_rng(int(seed))
    k = (kind or "whoosh").strip().lower()
    if "whoosh" in k or "swipe" in k:
        dur = duration or 0.36
        n = max(64, int(round(dur * sample_rate)))
        t = np.linspace(0.0, dur, n, endpoint=False)
        noise = rng.standard_normal(n)
        # Band-swept air whoosh via dynamic AM + swept sine body + stereo pan
        sweep = np.sin(2.0 * math.pi * (180.0 * t + 650.0 * (t**2)))
        env = np.sin(math.pi * (t / dur)) ** 1.6
        kern = np.hanning(31)
        kern /= kern.sum()
        shaped = np.convolve(noise, kern, mode="same") * 0.55 + sweep * 0.25
        pan = np.linspace(0.25, 0.75, n)
        left = shaped * env * (1.0 - pan) * 1.3
        right = shaped * env * pan * 1.3
        stereo = np.stack([left, right], axis=1)

    elif "hit" in k or "impact" in k or "boom" in k:
        dur = duration or 0.55
        n = max(64, int(round(dur * sample_rate)))
        t = np.linspace(0.0, dur, n, endpoint=False)
        # Pitch-dropping sub thump + crisp transient burst
        phase = 2.0 * math.pi * (135.0 * np.exp(-9.0 * t) * t + 48.0 * t)
        sub = np.sin(phase) * np.exp(-6.5 * t)
        trans = rng.standard_normal(n) * np.exp(-42.0 * t) * 0.45
        sig = (sub * 0.85 + trans) * 0.9
        stereo = np.stack([sig, sig * 0.98], axis=1)

    elif "riser" in k or "swell" in k:
        dur = duration or 1.2
        n = max(64, int(round(dur * sample_rate)))
        t = np.linspace(0.0, dur, n, endpoint=False)
        u = t / dur
        freq_inst = 140.0 + 780.0 * (u**2.4)
        phase = 2.0 * math.pi * np.cumsum(freq_inst) / sample_rate
        env = (u**2.2) * np.where(u > 0.96, (1.0 - u) / 0.04, 1.0)
        air = rng.standard_normal(n) * 0.18 * (u**2.5)
        l_ch = (np.sin(phase) * 0.6 + air) * env
        r_ch = (np.sin(phase * 1.004 + 0.3) * 0.6 + air) * env
        stereo = np.stack([l_ch, r_ch], axis=1)

    elif "tick" in k or "click" in k or "pop" in k:
        dur = duration or 0.09
        n = max(32, int(round(dur * sample_rate)))
        t = np.linspace(0.0, dur, n, endpoint=False)
        f0 = 1450.0 if "tick" in k else 920.0
        sig = (np.sin(2.0 * math.pi * f0 * t) * 0.7 + rng.standard_normal(n) * 0.25) * np.exp(-55.0 * t)
        stereo = np.stack([sig, sig], axis=1)

    else:
        # shimmer / chime
        dur = duration or 0.75
        n = max(64, int(round(dur * sample_rate)))
        t = np.linspace(0.0, dur, n, endpoint=False)
        env = np.sin(math.pi * np.minimum(1.0, t / 0.06)) * np.exp(-3.4 * t)
        freqs = (523.25, 659.25, 783.99, 1046.5, 1318.5)
        l_ch = sum(np.sin(2.0 * math.pi * f * t + idx * 0.2) for idx, f in enumerate(freqs)) / len(freqs)
        r_ch = sum(np.sin(2.0 * math.pi * (f * 1.002) * t + idx * 0.5) for idx, f in enumerate(freqs)) / len(freqs)
        stereo = np.stack([l_ch * env * 0.8, r_ch * env * 0.8], axis=1)

    return write_stereo_wav(output_path, stereo.astype(np.float32), sample_rate=sample_rate)


def synthesize_mood_bed_wav(
    mood: str,
    output_path: Path,
    *,
    duration: float = 12.0,
    seed: int = 108,
    sample_rate: int = 48000,
) -> Path:
    """Synthesize a warm, non-fatiguing ambient musical pad + gentle pulse bed for `mood`."""
    rng = np.random.default_rng(int(seed))
    m_key = (mood or "documentary").strip().lower()
    chord = MOOD_SCALE_HZ.get(m_key)
    if chord is None:
        chord = next((v for k, v in MOOD_SCALE_HZ.items() if k in m_key), MOOD_SCALE_HZ["documentary"])

    dur = max(1.5, float(duration))
    n = int(round(dur * sample_rate))
    t = np.linspace(0.0, dur, n, endpoint=False)

    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)
    for idx, f_hz in enumerate(chord):
        detune = 1.0 + (idx - 1.5) * 0.0018
        lfo = 0.72 + 0.28 * np.sin(2.0 * math.pi * (0.14 + 0.05 * idx) * t + float(rng.uniform(0, 6.28)))
        left += np.sin(2.0 * math.pi * f_hz * t) * lfo * (0.34 / (1.0 + 0.25 * idx))
        right += np.sin(2.0 * math.pi * (f_hz * detune) * t + 0.4) * lfo * (0.34 / (1.0 + 0.25 * idx))

    # Gentle rhythmic sub-pulse for energetic / documentary beds
    bpm_hz = 2.0 if "energetic" in m_key else 1.15
    pulse = 0.82 + 0.18 * (0.5 + 0.5 * np.sin(2.0 * math.pi * bpm_hz * t))
    fade_s = min(0.6, dur * 0.15)
    fade_n = max(1, int(round(fade_s * sample_rate)))
    env = np.ones(n, dtype=np.float64)
    env[:fade_n] = np.linspace(0.0, 1.0, fade_n)
    env[-fade_n:] = np.linspace(1.0, 0.0, fade_n)

    stereo = np.stack([left * pulse * env * 0.55, right * pulse * env * 0.55], axis=1)
    return write_stereo_wav(output_path, stereo.astype(np.float32), sample_rate=sample_rate)
