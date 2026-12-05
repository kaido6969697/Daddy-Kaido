"""SFX cue placement (`shot.sfx_cue` + `-80ms` transition whooshes, max 1 per 1.5s, `-12 dB` vs voice)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from daddykaido.config import AppConfig
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.render.audio.sources import (
    ResolvedAudioAsset,
    resolve_local_pack_audio,
    resolve_procedural_sfx,
)
from daddykaido.render.filtergraph import FilterGraph, RawVal, StreamRef
from daddykaido.render.plan import RenderPlan


@dataclass
class PlannedSFXEvent:
    """Single frame/millisecond-accurate SFX event scheduled on the stereo SFX stem."""

    time: float
    cue: str
    asset: ResolvedAudioAsset
    gain_db: float = -12.0


def plan_sfx_events(
    plan: RenderPlan,
    config: AppConfig,
    work_dir: Path,
) -> list[PlannedSFXEvent]:
    """Schedule SFX cues from `shot.sfx_cue` and stylized transitions (`-80ms`), enforcing `min_sfx_spacing_s` (1.5s)."""
    min_gap = float(config.render.audio.min_sfx_spacing_s)
    gain_db = float(config.render.audio.sfx_gain_db)
    raw_candidates: list[tuple[float, str, int]] = []  # (time, cue, priority: 0=explicit, 1=transition)

    for seg in plan.segments:
        if seg.sfx_cue and seg.sfx_cue.strip().lower() not in ("none", "null", ""):
            raw_candidates.append((max(0.0, seg.timeline_start), seg.sfx_cue.strip().lower(), 0))

    for tr in plan.transitions:
        if tr.resolved_xfade != "cut" and tr.duration > 0:
            # Place subtle whoosh starting 80ms before visual transition boundary
            whoosh_t = max(0.0, tr.boundary_time - 0.080)
            cue = "hit" if "white" in tr.resolved_xfade or "black" in tr.resolved_xfade else "whoosh"
            raw_candidates.append((whoosh_t, cue, 1))

    # Sort by priority first, then timestamp, greedily accepting events >= min_gap apart
    raw_candidates.sort(key=lambda item: (item[2], item[0]))
    accepted_times: list[tuple[float, str]] = []
    for t_sec, cue, _prio in raw_candidates:
        if t_sec >= max(0.1, plan.expected_final_duration - 0.15):
            continue
        if all(abs(t_sec - prev_t) >= min_gap - 1e-6 for prev_t, _ in accepted_times):
            accepted_times.append((round(t_sec, 3), cue))

    accepted_times.sort(key=lambda item: item[0])
    events: list[PlannedSFXEvent] = []
    for idx, (t_sec, cue) in enumerate(accepted_times):
        local = resolve_local_pack_audio(
            query=cue,
            kind="sfx",
            local_dir=config.render.local_audio_dir,
            allow_own_unlicensed=config.render.allow_own_unlicensed_local_audio,
            policy_preset=config.hunt.policy_preset,
        )
        asset = local or resolve_procedural_sfx(cue, work_dir, seed=42 + idx)
        events.append(PlannedSFXEvent(time=t_sec, cue=cue, asset=asset, gain_db=gain_db))

    plan.audio.sfx_events = [
        {"time": ev.time, "cue": ev.cue, "asset_id": ev.asset.id, "gain_db": ev.gain_db}
        for ev in events
    ]
    return events


def render_sfx_stem_wav(
    events: list[PlannedSFXEvent],
    output_wav: Path,
    *,
    target_duration: float,
    sample_rate: int = 48000,
) -> Path | None:
    """Render all `PlannedSFXEvent`s positioned via `adelay` onto a single `target_duration` stereo `.wav`."""
    if not events:
        return None
    tgt = max(0.2, float(target_duration))
    g = FilterGraph()
    base = g.add_source(
        "anullsrc",
        kind="audio",
        channel_layout="stereo",
        sample_rate=sample_rate,
    )
    base = g.add("atrim", base, start=0, duration=round(tgt, 6))
    base = g.add("asetpts", base, positional=[RawVal("PTS-STARTPTS")])

    in_args: list[str] = []
    streams: list[StreamRef] = [base]
    for idx, ev in enumerate(events):
        in_args.extend(["-i", str(ev.asset.path)])
        s = g.input_audio(idx)
        s = g.add("aformat", s, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")
        lin_g = math.pow(10.0, ev.gain_db / 20.0)
        s = g.add("volume", s, volume=round(lin_g, 5))
        delay_ms = max(0, int(round(ev.time * 1000.0)))
        if delay_ms > 0:
            s = g.add("adelay", s, delays=f"{delay_ms}|{delay_ms}")
        streams.append(s)

    # Note: amix divides by N inputs by default (`normalize=1`); set normalize=0 so exact -12 dB SFX gains hold!
    mixed = g.add("amix", streams, kind="audio", inputs=len(streams), duration="first", dropout_transition=0, normalize=0)
    mixed = g.add("atrim", mixed, start=0, duration=round(tgt, 6))
    mixed = g.add("asetpts", mixed, positional=[RawVal("PTS-STARTPTS")])
    g.mark_output(mixed)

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
    return output_wav
