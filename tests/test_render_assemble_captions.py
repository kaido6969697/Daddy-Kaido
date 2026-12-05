"""Phase 5 Part 3 tests: overlap-only transitions, frame-accurate concat, caption layout invariants, ASS + drawtext fallback, fonts & polish."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from daddykaido.config import AppConfig
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import (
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
from daddykaido.render.assemble.concat import concat_video_segments
from daddykaido.render.assemble.overlays import append_overlays_to_graph, plan_overlays
from daddykaido.render.assemble.polish import apply_polish_pass
from daddykaido.render.assemble.transitions import (
    expand_segments_with_transitions,
    plan_transitions,
    resolve_xfade_name,
)
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.captions.ass import append_captions_to_graph, format_ass_timestamp, write_ass_file
from daddykaido.render.captions.fonts import (
    contains_devanagari,
    install_ofl_font,
    list_fonts_status,
    resolve_best_font,
)
from daddykaido.render.captions.layout import layout_project_captions
from daddykaido.render.captions.styles import BUILTIN_CAPTION_STYLES, resolve_caption_style
from daddykaido.render.encoders import SelectedEncoder
from daddykaido.render.filtergraph import FilterGraph
from daddykaido.render.plan import RenderPlan, SegmentSpec
from daddykaido.render.presets import ExportPreset


def _make_seg(path: Path, color: str, dur: float = 1.0) -> Path:
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x180:r=10:d={dur}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "20",
            str(path),
        ]
    )
    return path


def test_transition_restraint_overlap_render_and_exact_concat_duration(tmp_path: Path) -> None:
    caps = detect_render_capabilities()
    assert resolve_xfade_name("slide_left", caps) in ("slideleft", "fade")
    no_xf_caps = caps.without_features(missing_filters=["xfade"])
    assert resolve_xfade_name("slide_left", no_xf_caps) == "cut"

    preset = ExportPreset(id="t_short", name="Short", width=180, height=320, fps=10.0, crf=28, x264_preset="ultrafast", is_draft=True)
    enc = SelectedEncoder(name="libx264", is_hardware=False)

    # 6 segments all asking for 'fade' -> restraint rule (~70% hard cuts) converts excess back to 'cut'!
    clips = [
        Clip(id=f"c{i}", asset_id="a1", start=float(i), duration=1.0, transition_out=Transition(plugin="fade_transition", duration=0.20))
        for i in range(6)
    ]
    proj = Project(tracks=[Track(id="v1", name="V", kind="video", clips=clips)])
    segs = [
        SegmentSpec(index=i, shot_id=f"s{i}", clip_id=f"c{i}", asset_id="a1", source_kind="generated", timeline_start=float(i), timeline_duration=1.0, render_duration=1.0)
        for i in range(6)
    ]
    plan = RenderPlan(project_id="p", project_name="P", preset=preset, total_timeline_duration=6.0, expected_final_duration=6.0, segments=segs)
    tr_specs = plan_transitions(plan, proj, caps)
    non_cuts = [t for t in tr_specs if t.resolved_xfade != "cut"]
    assert 1 <= len(non_cuts) <= 2  # <= 35% of 5 boundaries!

    # Render 2 real segments + 0.2s overlap fade -> verify total concatenated duration == 2.0s!
    s0 = _make_seg(tmp_path / "s0.mp4", "0x1E3A8A", dur=1.0)
    s1 = _make_seg(tmp_path / "s1.mp4", "0x7C2D12", dur=1.0)
    preset_land = preset.model_copy(update={"width": 320, "height": 180})
    pieces = expand_segments_with_transitions(
        [s0, s1],
        [1.0, 1.0],
        [tr_specs[0].model_copy(update={"from_index": 0, "to_index": 1, "resolved_xfade": "fade", "duration": 0.2})],
        preset=preset_land,
        encoder=enc,
        work_dir=tmp_path / "tr_work",
    )
    assert len(pieces) == 3  # [body_0, tr_0_1, body_1]
    out_mp4, actual_dur = concat_video_segments(pieces, tmp_path / "joined.mp4", expected_duration=2.0, fps=10.0, work_dir=tmp_path)
    assert out_mp4.is_file()
    assert abs(actual_dur - 2.0) <= 0.12


def test_caption_layout_enforces_9_16_limits_atomic_groups_min_duration_and_zero_word_loss() -> None:
    words_raw = [
        ("Albert", 0.00, 0.12),
        ("Einstein", 0.13, 0.28),
        ("discovered", 0.30, 0.55),
        ("100", 0.58, 0.68),
        ("million", 0.69, 0.88),
        ("stars", 0.90, 0.98),  # ultra-short 0.08s word
        ("in", 0.99, 1.04),
        ("space.", 1.05, 1.40),
        ("नमस्ते", 1.50, 1.85),
        ("भारत!", 1.86, 2.25),
    ]
    c_words = [CaptionWord(word=w, start=s, end=e) for (w, s, e) in words_raw]
    blk = CaptionBlock(
        start=0.0,
        duration=2.25,
        text=" ".join(w for w, _, _ in words_raw),
        words=c_words,
        highlight_words=["million", "भारत"],
    )
    proj = Project(
        meta=ProjectMeta(width=1080, height=1920, fps=30.0),
        tracks=[Track(id="cap1", name="Captions", kind="caption", captions=[blk])],
    )
    cards = layout_project_captions(proj, width=1080, height=1920, total_duration=2.8)
    assert len(cards) >= 3

    # 1) Zero dropped words — every single Phase 2 word is preserved in exact order!
    flattened = [w for c in cards for w in c.all_source_words()]
    assert flattened == [w for w, _, _ in words_raw]

    # 2) Atomic grouping: "Albert Einstein" and "100 million" were NEVER split across separate cards!
    card_texts = [" ".join(c.lines) for c in cards]
    assert any("Albert Einstein" in ct for ct in card_texts)
    assert any("100 million" in ct for ct in card_texts)

    # 3) Line count <= 2, chars/line <= 22, min duration >= 0.25s, zero overlaps
    for idx, c in enumerate(cards):
        assert len(c.lines) <= 2
        assert all(len(ln) <= 22 for ln in c.lines)
        assert c.duration >= 0.249
        if idx + 1 < len(cards):
            assert c.end <= cards[idx + 1].start + 1e-6


@pytest.mark.parametrize("style_id", list(BUILTIN_CAPTION_STYLES))
def test_all_four_ass_caption_styles_and_drawtext_fallback_render_with_devanagari(tmp_path: Path, style_id: str) -> None:
    assert format_ass_timestamp(65.43) == "0:01:05.43"
    assert contains_devanagari("Hello नमस्ते") is True
    assert contains_devanagari("Hello Roman Hinglish") is False

    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    caps = detect_render_capabilities()
    blk = CaptionBlock(
        start=0.0,
        duration=0.8,
        text="Smart AI: नमस्ते 99%",
        words=[
            CaptionWord(word="Smart", start=0.0, end=0.25),
            CaptionWord(word="AI:", start=0.25, end=0.45),
            CaptionWord(word="नमस्ते", start=0.45, end=0.65),
            CaptionWord(word="99%", start=0.65, end=0.85),
        ],
        highlight_words=["99%"],
    )
    proj = Project(tracks=[Track(id="c1", name="Cap", kind="caption", captions=[blk])])
    cards = layout_project_captions(proj, width=320, height=180, total_duration=1.0)
    style = resolve_caption_style(style_id)
    fam, f_file, f_dir = resolve_best_font("DejaVu Sans", cfg.render.fonts_dir, needs_devanagari=True)
    ass_path = write_ass_file(cards, tmp_path / f"{style_id}.ass", width=320, height=180, style=style, font_family=fam, safe_zones=cfg.render.safe_zones)
    assert ass_path.is_file()

    # Burn via libass
    g_ass = FilterGraph()
    v0 = g_ass.add_source("color", kind="video", c="0x0F172A", s="320x180", r=10, d=1.0)
    v1, used_r = append_captions_to_graph(g_ass, v0, cards, ass_path=ass_path, width=320, height=180, style=style, safe_zones=cfg.render.safe_zones, font_file=f_file, fonts_dir=f_dir, caps=caps)
    g_ass.mark_output(v1)
    assert used_r == "ass"
    out_ass = tmp_path / f"burn_{style_id}.mp4"
    run_ffmpeg(["-y", "-filter_complex", g_ass.compile(), *g_ass.map_args(), "-c:v", "libx264", "-preset", "ultrafast", str(out_ass)])
    assert out_ass.is_file()

    # Simulate missing libass -> verify clean fallback to drawtext!
    if style_id == "bold_pop":
        no_ass_caps = caps.without_features(missing_filters=["ass"])
        g_dt = FilterGraph()
        s0 = g_dt.add_source("color", kind="video", c="0x0F172A", s="320x180", r=10, d=1.0)
        s1, fb_r = append_captions_to_graph(g_dt, s0, cards, ass_path=ass_path, width=320, height=180, style=style, safe_zones=cfg.render.safe_zones, font_file=f_file, fonts_dir=f_dir, caps=no_ass_caps)
        g_dt.mark_output(s1)
        assert fb_r == "drawtext"
        out_dt = tmp_path / "burn_drawtext_fallback.mp4"
        run_ffmpeg(["-y", "-filter_complex", g_dt.compile(), *g_dt.map_args(), "-c:v", "libx264", "-preset", "ultrafast", str(out_dt)])
        assert out_dt.is_file()


def test_fonts_list_and_mocked_ofl_font_install(tmp_path: Path) -> None:
    fdir = tmp_path / "fonts"
    rows = list_fonts_status(fdir)
    assert len(rows) >= 6 and any(r["script"] == "devanagari" for r in rows)

    fake_ttf = b"\x00\x01\x00\x00" + b"OFL_FONT_PAYLOAD" * 200
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=fake_ttf))
    with httpx.Client(transport=transport) as client:
        installed = install_ofl_font("noto_sans_devanagari", fdir, client=client)
    assert installed.is_file()
    rows_after = list_fonts_status(fdir)
    assert any(r["id"] == "noto_sans_devanagari" and r["installed"] is True for r in rows_after)


def test_polish_pass_and_overlays_apply_deterministically(tmp_path: Path) -> None:
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    caps = detect_render_capabilities()
    preset = ExportPreset(id="t", name="T", width=320, height=180, fps=10.0, crf=28, x264_preset="ultrafast", is_draft=True)
    proj = Project(
        markers=[
            Marker(time=0.2, label="Peak emphasis", type="emphasis"),
            Marker(time=1.0, label="Act 2", type="chapter"),
        ],
        export={
            "progress_bar": True,
            "watermark_text": "@DaddyKaido",
            "lower_thirds": [{"text": "Dr. Vikram Sarabhai", "start": 0.1, "duration": 0.6}],
        },
    )
    segs = [
        SegmentSpec(index=0, shot_id="s0", clip_id="c0", asset_id="a0", source_kind="generated", timeline_start=0.0, timeline_duration=1.0, render_duration=1.0, motion="push_in"),
        SegmentSpec(index=1, shot_id="s1", clip_id="c1", asset_id="a1", source_kind="generated", timeline_start=1.0, timeline_duration=1.0, render_duration=1.5, motion="push_in"),
    ]
    plan = RenderPlan(project_id="p", project_name="P", preset=preset, total_timeline_duration=2.0, expected_final_duration=2.5, end_hold_seconds=0.5, segments=segs)

    logs = apply_polish_pass(plan, proj, cfg, caps)
    assert plan.segments[0].punch_in_scale == pytest.approx(1.05)
    assert plan.segments[1].motion == "pull_out"  # Alternated duplicate push_in -> pull_out!
    assert plan.segments[1].flash_start_frames == 2  # Chapter marker at 1.0s!
    assert len(logs) >= 3

    ovs = plan_overlays(plan, proj)
    assert len(ovs) == 3
    g = FilterGraph()
    v = g.add_source("color", kind="video", c="0x111827", s="320x180", r=10, d=0.8)
    v = append_overlays_to_graph(g, v, ovs, width=320, height=180, total_duration=0.8, style=StyleBible(), caps=caps)
    g.mark_output(v)
    out = tmp_path / "ov.mp4"
    run_ffmpeg(["-y", "-filter_complex", g.compile(), *g.map_args(), "-c:v", "libx264", "-preset", "ultrafast", str(out)])
    assert out.is_file()
