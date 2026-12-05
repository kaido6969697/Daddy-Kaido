"""Multi-stem audio mixer with `sidechaincompress` voice ducking (and keyframed volume-envelope fallback)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.expr import Keyframe, compile_keyframes_ffmpeg
from daddykaido.render.filtergraph import FilterGraph, RawVal, StreamRef


def _build_duck_volume_expr(
    speech_windows: list[tuple[float, float]],
    *,
    duck_db: float = -12.0,
    attack_s: float = 0.020,
    release_s: float = 0.400,
    total_duration: float = 10.0,
) -> str:
    """Compile a smooth piecewise ducking envelope when `sidechaincompress` is absent from FFmpeg."""
    if not speech_windows:
        return "1"
    duck_lin = round(math.pow(10.0, float(duck_db) / 20.0), 4)
    # Coalesce speech windows closer than release_s
    merged: list[list[float]] = []
    for s, e in sorted(speech_windows):
        if not merged or s > merged[-1][1] + release_s:
            merged.append([max(0.0, s), min(total_duration, e)])
        else:
            merged[-1][1] = max(merged[-1][1], min(total_duration, e))

    kfs: list[Keyframe] = [Keyframe(0.0, 1.0, "linear")]
    for s, e in merged[:40]:
        t_atk_start = max(kfs[-1].time, s - attack_s)
        kfs.append(Keyframe(t_atk_start, 1.0, "ease_out"))
        kfs.append(Keyframe(max(t_atk_start + 0.005, s), duck_lin, "linear"))
        kfs.append(Keyframe(max(s + 0.01, e), duck_lin, "ease_in_out"))
        kfs.append(Keyframe(min(total_duration, e + release_s), 1.0, "linear"))
    return compile_keyframes_ffmpeg(kfs)


def mix_audio_stems(
    *,
    voice_wav: Path | None,
    music_wav: Path | None,
    sfx_wav: Path | None,
    output_wav: Path,
    target_duration: float,
    sample_rate: int = 48000,
    duck_amount_db: float = -12.0,
    duck_attack_ms: float = 20.0,
    duck_release_ms: float = 400.0,
    speech_windows: list[tuple[float, float]] | None = None,
    caps: FFmpegCapabilities | None = None,
) -> tuple[Path, Literal["sidechaincompress", "volume_curve", "none"]]:
    """Mix voice + ducked music + SFX into a clean pre-master stereo 48kHz `.wav`."""
    tgt = max(0.2, float(target_duration))
    g = FilterGraph()
    in_args: list[str] = []
    idx_counter = 0

    voice_ref: StreamRef | None = None
    if voice_wav is not None and voice_wav.is_file():
        in_args.extend(["-i", str(voice_wav)])
        voice_ref = g.input_audio(idx_counter)
        idx_counter += 1
        voice_ref = g.add("aformat", voice_ref, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")

    music_ref: StreamRef | None = None
    if music_wav is not None and music_wav.is_file():
        in_args.extend(["-i", str(music_wav)])
        music_ref = g.input_audio(idx_counter)
        idx_counter += 1
        music_ref = g.add("aformat", music_ref, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")

    sfx_ref: StreamRef | None = None
    if sfx_wav is not None and sfx_wav.is_file():
        in_args.extend(["-i", str(sfx_wav)])
        sfx_ref = g.input_audio(idx_counter)
        idx_counter += 1
        sfx_ref = g.add("aformat", sfx_ref, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")

    duck_mode: Literal["sidechaincompress", "volume_curve", "none"] = "none"
    mix_inputs: list[StreamRef] = []

    if voice_ref is not None and music_ref is not None:
        if caps is None or caps.has_filter("sidechaincompress"):
            duck_mode = "sidechaincompress"
            v_main, v_sc = g.split(voice_ref, count=2)
            # Threshold 0.025 (~-32 dBFS) + ratio 8 gives crisp 10-14 dB ducking whenever speech is active
            ratio_val = max(4.0, min(14.0, abs(duck_amount_db) * 0.75))
            music_ducked = g.add(
                "sidechaincompress",
                [music_ref, v_sc],
                kind="audio",
                threshold=0.025,
                ratio=round(ratio_val, 2),
                attack=round(duck_attack_ms, 1),
                release=round(duck_release_ms, 1),
            )
            mix_inputs.extend([v_main, music_ducked])
        else:
            duck_mode = "volume_curve"
            wins = speech_windows or [(0.0, max(0.1, tgt - 0.5))]
            vol_expr = _build_duck_volume_expr(
                wins,
                duck_db=duck_amount_db,
                attack_s=duck_attack_ms / 1000.0,
                release_s=duck_release_ms / 1000.0,
                total_duration=tgt,
            )
            music_ducked = g.add("volume", music_ref, volume=vol_expr, eval="frame")
            mix_inputs.extend([voice_ref, music_ducked])
    else:
        if voice_ref is not None:
            mix_inputs.append(voice_ref)
        if music_ref is not None:
            mix_inputs.append(music_ref)

    if sfx_ref is not None:
        mix_inputs.append(sfx_ref)

    if not mix_inputs:
        sil = g.add_source("anullsrc", kind="audio", channel_layout="stereo", sample_rate=sample_rate)
        out = g.add("atrim", sil, start=0, duration=round(tgt, 6))
    elif len(mix_inputs) == 1:
        out = g.add("atrim", mix_inputs[0], start=0, duration=round(tgt, 6))
    else:
        mixed = g.add("amix", mix_inputs, kind="audio", inputs=len(mix_inputs), duration="longest", dropout_transition=0, normalize=0)
        out = g.add("atrim", mixed, start=0, duration=round(tgt, 6))

    out = g.add("asetpts", out, positional=[RawVal("PTS-STARTPTS")])
    g.mark_output(out)

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".tmp.wav")
    run_ffmpeg(
        [
            "-y",
            *in_args,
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
    return output_wav, duck_mode
