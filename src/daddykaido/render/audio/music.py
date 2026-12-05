"""Music bed selector, seamless equal-power (`qsin`) crossfade looper, story-arc shaping, and fade-in/fade-out."""

from __future__ import annotations

import math
from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.media.probe import probe_media
from daddykaido.render.audio.sources import (
    ResolvedAudioAsset,
    resolve_local_pack_audio,
    resolve_procedural_music,
)
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph, RawVal


def select_music_asset(
    mood: str,
    config: AppConfig,
    work_dir: Path,
    *,
    desired_duration: float = 12.0,
) -> ResolvedAudioAsset:
    """Resolve a commercially-safe music bed from `local_pack` (if licensed) else deterministic `procedural`."""
    local = resolve_local_pack_audio(
        query=mood or "documentary",
        kind="music",
        local_dir=config.render.local_audio_dir,
        allow_own_unlicensed=config.render.allow_own_unlicensed_local_audio,
        policy_preset=config.hunt.policy_preset,
    )
    if local is not None:
        return local
    loop_seed_dur = max(6.0, min(14.0, desired_duration + 1.0))
    return resolve_procedural_music(mood or "documentary", work_dir, duration=loop_seed_dur)


def build_music_bed_wav(
    music_asset: ResolvedAudioAsset,
    output_wav: Path,
    *,
    target_duration: float,
    base_db: float = -16.0,
    sample_rate: int = 48000,
    crossfade_s: float = 1.2,
    caps: FFmpegCapabilities | None = None,
) -> Path:
    """Loop `music_asset` via equal-power `acrossfade` (`c1=qsin:c2=qsin`), apply fade-in/out & base gain."""
    tgt = max(0.2, float(target_duration))
    src_info = probe_media(music_asset.path)
    src_dur = max(0.5, float(src_info.duration or music_asset.duration or 6.0))

    g = FilterGraph()
    a = g.input_audio(0)
    a = g.add("aformat", a, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")

    if src_dur < tgt - 0.05:
        cf = min(crossfade_s, src_dur * 0.28)
        eff_step = max(0.2, src_dur - cf)
        loops = min(24, max(2, int(math.ceil((tgt - cf) / eff_step)) + 1))
        copies = g.split(a, count=loops)
        if cf >= 0.1 and (caps is None or caps.has_filter("acrossfade")):
            acc = copies[0]
            for nxt in copies[1:]:
                acc = g.add("acrossfade", [acc, nxt], d=round(cf, 4), c1="qsin", c2="qsin")
            a = acc
        else:
            a = g.add("concat", copies, kind="audio", n=len(copies), v=0, a=1)

    a = g.add("apad", a, pad_dur=round(tgt + 0.5, 4))
    a = g.add("atrim", a, start=0, duration=round(tgt, 6))
    a = g.add("asetpts", a, positional=[RawVal("PTS-STARTPTS")])

    fade_in_d = min(0.35, tgt * 0.15)
    fade_out_d = min(0.85, tgt * 0.22)
    a = g.add("afade", a, t="in", st=0, d=round(fade_in_d, 4))
    if tgt > fade_out_d + 0.05:
        a = g.add("afade", a, t="out", st=round(tgt - fade_out_d, 4), d=round(fade_out_d, 4))

    lin_gain = math.pow(10.0, float(base_db) / 20.0)
    a = g.add("volume", a, volume=round(lin_gain, 5))
    g.mark_output(a)

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".tmp.wav")
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(music_asset.path),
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
    return output_wav
