"""Voiceover processing chain (80Hz highpass, gentle 3:1 compression, conditional sibilance de-essing, leveling, `TimeMap` sync)."""

from __future__ import annotations

from pathlib import Path

from daddykaido.hear.models import TimeMap
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.media.probe import probe_media
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph, RawVal


def map_original_to_cleaned_time(timestamp: float, time_map: TimeMap | None) -> float:
    """Project an original voice timestamp through Phase 2 `TimeMap` anchors (identity if no cuts applied)."""
    if time_map is None or not time_map.anchors:
        return float(timestamp)
    return float(time_map.map(timestamp))


def process_voice_track(
    voice_input: Path,
    output_wav: Path,
    *,
    target_duration: float,
    sample_rate: int = 48000,
    highpass_hz: float = 80.0,
    enable_deesser: bool = False,
    caps: FFmpegCapabilities | None = None,
) -> tuple[Path, float]:
    """Clean, level, and pad/trim the voiceover to `target_duration` stereo 48kHz PCM `.wav`."""
    g = FilterGraph()
    a = g.input_audio(0)
    a = g.add(
        "aformat",
        a,
        sample_fmts="fltp",
        sample_rates=sample_rate,
        channel_layouts="stereo",
    )

    if caps is None or caps.has_filter("highpass"):
        a = g.add("highpass", a, f=round(highpass_hz, 1))

    if enable_deesser and (caps is None or caps.has_filter("equalizer")):
        # Gentle narrow 6.5 kHz dip only when sibilance reduction is requested
        a = g.add("equalizer", a, f=6500, t="q", w=2.2, g=-3.5)

    if caps is None or caps.has_filter("acompressor"):
        # Gentle 3:1 voiceover compressor (-18 dB threshold = 0.125 linear, +2.5 dB makeup = 1.33)
        a = g.add(
            "acompressor",
            a,
            threshold=0.125,
            ratio=3.0,
            attack=12,
            release=140,
            makeup=1.33,
        )

    # Pad tail with clean digital silence (`apad`) so voice stream covers `end_hold` cleanly
    a = g.add("apad", a, pad_dur=round(max(0.5, target_duration), 4))
    a = g.add("atrim", a, start=0, duration=round(target_duration, 6))
    a = g.add("asetpts", a, positional=[RawVal("PTS-STARTPTS")])
    g.mark_output(a)

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".tmp.wav")
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(voice_input),
            "-filter_complex",
            g.compile(),
            *g.map_args(),
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(tmp_wav),
        ]
    )
    tmp_wav.replace(output_wav)
    info = probe_media(output_wav)
    return output_wav, info.duration
