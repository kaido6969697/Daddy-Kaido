"""Phase 5 audio processing, procedural synthesis, ducking mix, and two-pass EBU R128 mastering."""

from __future__ import annotations

from daddykaido.render.audio.master import LoudnessMetrics, master_audio_track, measure_ebur128
from daddykaido.render.audio.mix import mix_audio_stems
from daddykaido.render.audio.music import build_music_bed_wav, select_music_asset
from daddykaido.render.audio.procedural import synthesize_mood_bed_wav, synthesize_sfx_wav
from daddykaido.render.audio.sfx import PlannedSFXEvent, plan_sfx_events, render_sfx_stem_wav
from daddykaido.render.audio.sources import (
    ResolvedAudioAsset,
    guard_freesound_usage,
    resolve_local_pack_audio,
    resolve_procedural_music,
    resolve_procedural_sfx,
    search_openverse_audio,
)
from daddykaido.render.audio.voice import map_original_to_cleaned_time, process_voice_track

__all__ = [
    "LoudnessMetrics",
    "PlannedSFXEvent",
    "ResolvedAudioAsset",
    "build_music_bed_wav",
    "guard_freesound_usage",
    "map_original_to_cleaned_time",
    "master_audio_track",
    "measure_ebur128",
    "mix_audio_stems",
    "plan_sfx_events",
    "process_voice_track",
    "render_sfx_stem_wav",
    "resolve_local_pack_audio",
    "resolve_procedural_music",
    "resolve_procedural_sfx",
    "search_openverse_audio",
    "select_music_asset",
    "synthesize_mood_bed_wav",
    "synthesize_sfx_wav",
]
