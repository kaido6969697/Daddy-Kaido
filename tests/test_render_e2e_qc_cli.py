"""Phase 5 Part 5 E2E tests: 20-shot full render passing all 9 QC gates, cache re-render, partial --shots, and QC failure catches."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from daddykaido.config import AppConfig
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import (
    Asset,
    CaptionBlock,
    CaptionWord,
    Clip,
    Marker,
    Project,
    ProjectMeta,
    StyleBible,
    Track,
    Transition,
)
from daddykaido.render.audio.procedural import write_stereo_wav
from daddykaido.render.engine import render_project_to_mp4
from daddykaido.render.presets import ExportPreset
from daddykaido.render.qc import run_qc_gates


def build_20_shot_project(tmp_path: Path) -> Project:
    """Create a realistic 20-shot timeline (stock video + stock image + generated cards + voiceover + captions)."""
    media_dir = tmp_path / "source_media"
    media_dir.mkdir(parents=True, exist_ok=True)

    vid_a = media_dir / "stock_a.mp4"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=1.2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(vid_a)])
    vid_b = media_dir / "stock_b.mp4"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "smptebars=s=320x180:r=10:d=0.4", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(vid_b)])
    img_a = media_dir / "photo_a.png"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=1:d=1", "-frames:v", "1", str(img_a)])

    sr = 48000
    dur_vo = 12.0
    t = np.linspace(0.0, dur_vo, int(dur_vo * sr), endpoint=False)
    mod = 0.35 + 0.65 * np.abs(np.sin(2.0 * math.pi * 2.5 * t))
    sig = (np.sin(2.0 * math.pi * 185.0 * t) * 0.5 + np.sin(2.0 * math.pi * 370.0 * t) * 0.3) * mod * 0.6
    vo_wav = write_stereo_wav(media_dir / "voiceover.wav", np.stack([sig, sig], axis=1).astype(np.float32), sample_rate=sr)

    assets: dict[str, Asset] = {
        "vo_main": Asset(id="vo_main", path=str(vo_wav), type="audio", duration=dur_vo, license="own", author="Host", status="ready"),
    }
    clips: list[Clip] = []
    cap_blocks: list[CaptionBlock] = []

    gen_types = ["text_card", "number_counter", "quote_card", "simple_diagram", "location_card"]
    shot_dur = 0.6
    for i in range(20):
        sid = f"s{i + 1:02d}"
        start_t = round(i * shot_dur, 3)
        aid = f"asset_{sid}"
        if i % 4 == 0:
            gt = gen_types[(i // 4) % len(gen_types)]
            assets[aid] = Asset(id=aid, path=f"pending://render_engine/{gt}/{sid}", type="video", status="pending", shot_id=sid, attribution=f"{(i + 1) * 12}% Milestone {sid}")
        elif i % 4 == 1:
            assets[aid] = Asset(id=aid, path=str(img_a), type="image", width=320, height=180, license="cc0", author="NASA", source_name="nasa", status="ready", shot_id=sid)
        elif i % 4 == 2:
            assets[aid] = Asset(id=aid, path=str(vid_b), type="video", duration=0.4, width=320, height=180, fps=10.0, license="pexels", author="Creator A", source_name="pexels", status="ready", shot_id=sid)
        else:
            assets[aid] = Asset(
                id=aid, path=str(vid_a), type="video", duration=1.2, width=320, height=180, fps=10.0,
                license="cc-by-4.0", author="Studio Commons", source_name="wikimedia",
                source_url="https://commons.wikimedia.org/wiki/File:Demo.mp4", attribution_required=True, status="ready", shot_id=sid,
            )

        tr_out = Transition(plugin="fade_transition", duration=0.20) if i in (4, 12) else None
        clips.append(Clip(id=f"clip_{sid}", asset_id=aid, start=start_t, duration=shot_dur, transition_out=tr_out))
        w1, w2 = f"Beat{i + 1}", ("नमस्ते" if i == 3 else "power")
        cap_blocks.append(
            CaptionBlock(
                start=start_t, duration=shot_dur, text=f"{w1} {w2}",
                words=[CaptionWord(word=w1, start=start_t, end=round(start_t + 0.28, 3)), CaptionWord(word=w2, start=round(start_t + 0.29, 3), end=round(start_t + 0.58, 3))],
                highlight_words=[w1] if i % 5 == 0 else [],
            )
        )

    return Project(
        id="proj_20shot",
        name="20-Shot Phase 5 E2E",
        meta=ProjectMeta(width=320, height=180, fps=10.0, aspect="16:9"),
        assets=assets,
        tracks=[
            Track(id="v1", name="Main Video", kind="video", clips=clips),
            Track(id="a1", name="Voiceover", kind="audio", clips=[Clip(id="c_vo", asset_id="vo_main", start=0.0, duration=dur_vo)]),
            Track(id="cap1", name="Captions", kind="caption", captions=cap_blocks),
        ],
        markers=[Marker(time=0.1, label="Hook Peak", type="emphasis"), Marker(time=4.8, label="Chapter 2", type="chapter")],
        style=StyleBible(grade="cinematic_warm", caption_style="bold_pop", music_mood="documentary", palette=["#0E131F", "#FF5A36", "#F8FAFC"]),
        export={"progress_bar": True},
    )


def test_20_shot_end_to_end_render_passes_all_qc_gates_and_reuses_segment_cache(tmp_path: Path) -> None:
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    proj = build_20_shot_project(tmp_path)
    tiny_preset = ExportPreset(
        id="e2e_tiny", name="E2E Tiny 320x180@10fps", width=320, height=180, fps=10.0,
        crf=26, x264_preset="ultrafast", sample_rate=48000, target_lufs=-14.0, target_tp_db=-1.0, is_draft=True,
    )

    res1 = render_project_to_mp4(proj, cfg, output_mp4=tmp_path / "out" / "final_20shot.mp4", preset_override=tiny_preset, jobs=2, enforce_qc=True, generate_artifacts=True)
    assert res1.final_mp4.is_file() and res1.report.passed is True
    assert res1.report.expected_shot_count == 20 and res1.report.rendered_shot_count == 20
    assert res1.report.expected_word_count == 40 and res1.report.rendered_word_count == 40
    assert abs(res1.report.integrated_lufs - (-14.0)) <= 1.0
    assert res1.report.true_peak_dbtp <= -0.85
    assert res1.contact_sheet_jpg is not None and res1.contact_sheet_jpg.is_file()
    assert len(list(res1.thumbs_dir.glob("*.jpg"))) == 20
    assert "Studio Commons" in (res1.credits_dir / "credits.txt").read_text(encoding="utf-8")

    proj.assets["asset_s05"].attribution = "Updated 99% Card Headline"
    res2 = render_project_to_mp4(proj, cfg, output_mp4=tmp_path / "out2" / "final_20shot_v2.mp4", preset_override=tiny_preset, jobs=2, enforce_qc=True, generate_artifacts=False)
    assert sum(1 for r in res2.segment_results if r.cache_hit) == 19
    assert [r.shot_id for r in res2.segment_results if not r.cache_hit] == ["s05"]

    res_part = render_project_to_mp4(proj, cfg, output_mp4=tmp_path / "out_part" / "part.mp4", preset_override=tiny_preset, only_shots=["s01", "s02"], enforce_qc=True, generate_artifacts=False)
    assert len(res_part.segment_results) == 2 and abs(res_part.report.duration_s - 1.2) <= 0.15


def test_qc_gates_catch_deliberate_black_frame_silent_audio_and_missing_words(tmp_path: Path) -> None:
    bad_mp4 = tmp_path / "bad_black_silent.mp4"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=10:d=2.5", "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000", "-t", "2.5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(bad_mp4)])
    rep = run_qc_gates(bad_mp4, expected_words=["missing", "spoken", "words"], cards=[])
    assert rep.passed is False
    by_id = {g.id: g for g in rep.gates}
    assert by_id["no_black_frames"].passed is False
    assert by_id["no_master_silence"].passed is False
    assert by_id["caption_completeness"].passed is False
