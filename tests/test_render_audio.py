"""Phase 5 Part 4 audio tests: procedural synth, local_pack license checks, freesound monetized guard, voice TimeMap, SFX spacing, sidechain & fallback ducking, two-pass -14 LUFS master & credits."""

from __future__ import annotations

import json
import math
import wave
from pathlib import Path

import httpx
import numpy as np
import pytest

from daddykaido.config import AppConfig
from daddykaido.errors import LicenseError, SourceError
from daddykaido.hear.models import TimeAnchor, TimeMap
from daddykaido.hunt.credits import build_credits_files
from daddykaido.project.models import Asset, Project
from daddykaido.render.audio.master import master_audio_track
from daddykaido.render.audio.mix import mix_audio_stems
from daddykaido.render.audio.music import build_music_bed_wav
from daddykaido.render.audio.procedural import (
    SFX_KINDS,
    synthesize_mood_bed_wav,
    synthesize_sfx_wav,
    write_stereo_wav,
)
from daddykaido.render.audio.sfx import plan_sfx_events, render_sfx_stem_wav
from daddykaido.render.audio.sources import (
    guard_freesound_usage,
    resolve_local_pack_audio,
    resolve_procedural_music,
    search_openverse_audio,
)
from daddykaido.render.audio.voice import map_original_to_cleaned_time, process_voice_track
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.plan import RenderPlan, SegmentSpec, TransitionSpec
from daddykaido.render.presets import ExportPreset


def _make_speech_like_wav(path: Path, duration: float = 3.0, sr: int = 48000) -> Path:
    n = int(round(duration * sr))
    t = np.linspace(0.0, duration, n, endpoint=False)
    # Speech-like voiced bursts between 0.2..1.3s and 1.7..2.7s
    env = np.where(((t >= 0.2) & (t <= 1.3)) | ((t >= 1.7) & (t <= 2.7)), 0.55, 0.0)
    sig = (np.sin(2.0 * math.pi * 190.0 * t) * 0.6 + np.sin(2.0 * math.pi * 380.0 * t) * 0.4) * env
    return write_stereo_wav(path, np.stack([sig, sig], axis=1).astype(np.float32), sample_rate=sr)


@pytest.mark.parametrize("sfx_kind", list(SFX_KINDS))
def test_procedural_sfx_and_mood_synthesizer_is_deterministic(tmp_path: Path, sfx_kind: str) -> None:
    p1 = synthesize_sfx_wav(sfx_kind, tmp_path / f"{sfx_kind}_1.wav", seed=77)
    p2 = synthesize_sfx_wav(sfx_kind, tmp_path / f"{sfx_kind}_2.wav", seed=77)
    assert p1.read_bytes() == p2.read_bytes()

    with wave.open(str(p1), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 48000
        assert wf.getnframes() > 1000

    if sfx_kind == "whoosh":
        bed = synthesize_mood_bed_wav("uplifting", tmp_path / "bed.wav", duration=2.5, seed=99)
        assert bed.is_file() and bed.stat().st_size > 40000


def test_local_pack_refuses_unlabeled_audio_and_enforces_cc_by_author(tmp_path: Path) -> None:
    pack = tmp_path / "audio_pack"
    pack.mkdir()
    synthesize_sfx_wav("hit", pack / "impact.wav")

    # 1) Unlabeled file MUST be refused by default
    with pytest.raises(LicenseError, match="no '.license.json' sidecar"):
        resolve_local_pack_audio("impact", "sfx", pack, allow_own_unlicensed=False)

    # 2) Allowed when user explicitly flags allow_own_unlicensed=True
    own_res = resolve_local_pack_audio("impact", "sfx", pack, allow_own_unlicensed=True)
    assert own_res is not None and own_res.license.id == "own"

    # 3) CC-BY sidecar without author MUST be rejected
    (pack / "impact.wav.license.json").write_text(json.dumps({"license": "cc-by-4.0", "author": ""}), encoding="utf-8")
    with pytest.raises(LicenseError, match="author"):
        resolve_local_pack_audio("impact", "sfx", pack, allow_own_unlicensed=False)

    # 4) Valid CC-BY sidecar with author succeeds
    (pack / "impact.wav.license.json").write_text(
        json.dumps({"license": "cc-by-4.0", "author": "DJ OpenSource", "source_url": "https://example.org/t1"}),
        encoding="utf-8",
    )
    valid = resolve_local_pack_audio("impact", "sfx", pack, allow_own_unlicensed=False)
    assert valid is not None and valid.author == "DJ OpenSource" and valid.license.attribution_required is True


def test_freesound_disabled_by_default_and_blocked_when_monetized(tmp_path: Path) -> None:
    cfg_default = AppConfig(workspace_dir=tmp_path / "ws")
    with pytest.raises(SourceError, match="disabled by default"):
        guard_freesound_usage(cfg_default, api_key="fs_dummy_key")

    cfg_monetized = AppConfig(workspace_dir=tmp_path / "ws2", monetized=True)
    cfg_monetized.render.enable_freesound = True
    with pytest.raises(LicenseError, match="monetized: true"):
        guard_freesound_usage(cfg_monetized, api_key="fs_dummy_key")

    cfg_noncomm = AppConfig(workspace_dir=tmp_path / "ws3", monetized=False)
    cfg_noncomm.render.enable_freesound = True
    guard_freesound_usage(cfg_noncomm, api_key="fs_dummy_key")  # Passes!


def test_openverse_audio_filters_strictly_to_cc0_and_cc_by() -> None:
    mock_payload = {
        "results": [
            {"id": "1", "title": "Ambient Pad", "url": "https://cdn.example.org/a.mp3", "license": "cc0", "creator": ""},
            {"id": "2", "title": "Acoustic Loop", "url": "https://cdn.example.org/b.mp3", "license": "by", "license_version": "4.0", "creator": "Maya"},
            {"id": "3", "title": "NC Track", "url": "https://cdn.example.org/c.mp3", "license": "by-nc", "creator": "Bob"},
            {"id": "4", "title": "Missing Author BY", "url": "https://cdn.example.org/d.mp3", "license": "by", "creator": ""},
        ]
    }
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=mock_payload))
    with httpx.Client(transport=transport) as client:
        hits = search_openverse_audio("ambient", client=client, policy_preset="strict")
    assert [h["id"] for h in hits] == ["1", "2"]


def test_voice_chain_timemap_sfx_spacing_ducking_and_two_pass_master(tmp_path: Path) -> None:
    caps = detect_render_capabilities()
    cfg = AppConfig(workspace_dir=tmp_path / "ws")

    # 1) TimeMap projection
    tm = TimeMap(
        original_duration=4.0,
        cleaned_duration=3.0,
        anchors=[
            TimeAnchor(orig_start=0.0, orig_end=2.0, clean_start=0.0, clean_end=1.5),
            TimeAnchor(orig_start=2.0, orig_end=4.0, clean_start=1.5, clean_end=3.0),
        ],
    )
    assert map_original_to_cleaned_time(3.0, tm) == pytest.approx(2.25)

    # 2) Voice processing + music loop + SFX spacing (max 1 per 1.5s)
    raw_vo = _make_speech_like_wav(tmp_path / "vo_raw.wav", duration=3.0)
    vo_clean, vo_dur = process_voice_track(raw_vo, tmp_path / "vo_clean.wav", target_duration=3.5, enable_deesser=True, caps=caps)
    assert vo_clean.is_file() and abs(vo_dur - 3.5) <= 0.1

    mus_asset = resolve_procedural_music("documentary", tmp_path, duration=1.8)
    mus_bed = build_music_bed_wav(mus_asset, tmp_path / "mus_bed.wav", target_duration=3.5, caps=caps)
    assert mus_bed.is_file()

    preset = ExportPreset(id="t", name="T", width=320, height=180, fps=10.0)
    segs = [
        SegmentSpec(index=i, shot_id=f"s{i}", clip_id=f"c{i}", asset_id="a1", source_kind="generated", timeline_start=i * 0.6, timeline_duration=0.6, render_duration=0.6, sfx_cue="whoosh")
        for i in range(5)
    ]
    plan = RenderPlan(
        project_id="p",
        project_name="P",
        preset=preset,
        total_timeline_duration=3.0,
        expected_final_duration=3.5,
        segments=segs,
        transitions=[TransitionSpec(from_index=1, to_index=2, from_shot_id="s1", to_shot_id="s2", resolved_xfade="slideleft", duration=0.2, boundary_time=1.2)],
    )
    sfx_evs = plan_sfx_events(plan, cfg, tmp_path / "sfx")
    # 5 cues spaced 0.6s apart over 3.0s with 1.5s min spacing -> at most 2 SFX events scheduled!
    assert 1 <= len(sfx_evs) <= 2
    if len(sfx_evs) == 2:
        assert (sfx_evs[1].time - sfx_evs[0].time) >= 1.49
    sfx_wav = render_sfx_stem_wav(sfx_evs, tmp_path / "sfx_stem.wav", target_duration=3.5)
    assert sfx_wav is not None and sfx_wav.is_file()

    # 3) Sidechain ducking + volume_curve fallback
    premaster_sc, mode_sc = mix_audio_stems(
        voice_wav=vo_clean, music_wav=mus_bed, sfx_wav=sfx_wav, output_wav=tmp_path / "mix_sc.wav", target_duration=3.5, caps=caps
    )
    assert mode_sc == "sidechaincompress" and premaster_sc.is_file()

    no_sc_caps = caps.without_features(missing_filters=["sidechaincompress"])
    premaster_vc, mode_vc = mix_audio_stems(
        voice_wav=vo_clean,
        music_wav=mus_bed,
        sfx_wav=sfx_wav,
        output_wav=tmp_path / "mix_vc.wav",
        target_duration=3.5,
        speech_windows=[(0.2, 1.3), (1.7, 2.7)],
        caps=no_sc_caps,
    )
    assert mode_vc == "volume_curve" and premaster_vc.is_file()

    # 4) Two-pass EBU R128 loudness master -> hits -14.0 LUFS (+/- 1.0 LU) and <= -1.0 dBTP!
    master_wav, metrics = master_audio_track(
        premaster_sc, tmp_path / "master.wav", target_duration=3.5, target_lufs=-14.0, target_tp_db=-1.0, caps=caps
    )
    assert master_wav.is_file()
    assert abs(metrics.integrated_lufs - (-14.0)) <= 1.0
    assert metrics.true_peak_dbtp <= -0.95


def test_credits_extension_includes_phase5_audio_assets(tmp_path: Path) -> None:
    proj = Project(
        name="Audio Credits Check",
        assets={
            "aud_ccby_1": Asset(
                id="aud_ccby_1",
                path=str(tmp_path / "track.wav"),
                type="audio",
                license="cc-by-4.0",
                license_url="https://creativecommons.org/licenses/by/4.0/",
                author="Composer Aria",
                source_name="openverse_audio",
                source_url="https://openverse.org/audio/1",
                attribution_required=True,
                requires_credit_text=True,
                status="ready",
            )
        },
        export={"audio_asset_ids": ["aud_ccby_1"]},
    )
    (tmp_path / "track.wav").write_bytes(b"RIFF")
    out = build_credits_files(proj, tmp_path / "credits")
    assert out["asset_count"] == 1
    txt = Path(out["credits_txt"]).read_text(encoding="utf-8")
    assert "Composer Aria" in txt and "CC-BY-4.0" in txt
