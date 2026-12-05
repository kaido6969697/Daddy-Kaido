"""Phase 5 Part 2 segment renderer tests: fit modes, upscale cap, speed strategies, motions, exposure/LUT grade, generated cards & cache."""

from __future__ import annotations

from pathlib import Path

import pytest

from daddykaido.config import AppConfig
from daddykaido.errors import RenderError
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.media.probe import probe_media
from daddykaido.plugins.events import EventBus
from daddykaido.project.models import StyleBible
from daddykaido.render.cache import SegmentCache
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.encoders import SelectedEncoder
from daddykaido.render.filtergraph import FilterGraph
from daddykaido.render.plan import RenderPlan, SegmentSpec
from daddykaido.render.presets import ExportPreset
from daddykaido.render.segment.fit import append_fit_chain, choose_fit_mode
from daddykaido.render.segment.grade import (
    append_color_grade,
    compute_exposure_brightness_delta,
    measure_clip_luma,
)
from daddykaido.render.segment.motion import SUPPORTED_MOTIONS
from daddykaido.render.segment.shot import render_all_segments, render_single_segment
from daddykaido.render.segment.speed import plan_video_speed

TINY_PRESET = ExportPreset(
    id="tiny_test", name="Tiny Test", width=320, height=180, fps=10.0, crf=28, x264_preset="ultrafast", is_draft=True
)


def _make_lavfi_video(path: Path, width: int = 320, height: int = 180, duration: float = 1.0, fps: int = 10) -> Path:
    run_ffmpeg(["-y", "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r={fps}:d={duration}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)])
    return path


def _make_lavfi_image(path: Path, width: int = 320, height: int = 180) -> Path:
    run_ffmpeg(["-y", "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r=1:d=1", "-frames:v", "1", str(path)])
    return path


def test_fit_mode_upscale_cap_switches_fill_to_blur_bg_and_renders(tmp_path: Path) -> None:
    assert choose_fit_mode("fill", 640, 360, 1080, 1920, max_upscale_factor=1.8) == "blur_bg"
    assert choose_fit_mode("fill", 1920, 1080, 1080, 1920, max_upscale_factor=1.8) == "fill"

    caps = detect_render_capabilities()
    src = _make_lavfi_video(tmp_path / "land.mp4", width=320, height=180, duration=0.5)
    out = tmp_path / "portrait_blur.mp4"
    g = FilterGraph()
    v = append_fit_chain(g, g.input_video(0), target_width=180, target_height=320, target_fps=10.0, fit_mode="blur_bg", caps=caps)
    g.mark_output(v)
    run_ffmpeg(["-y", "-i", str(src), "-filter_complex", g.compile(), *g.map_args(), "-c:v", "libx264", "-preset", "ultrafast", str(out)])
    info = probe_media(out)
    assert (info.width, info.height) == (180, 320)


def test_speed_planner_covers_all_four_strategies() -> None:
    p_norm = plan_video_speed(5.0, 2.5, fps=10.0)
    assert p_norm.strategy == "normal" and p_norm.speed_factor == 1.0

    p_slow = plan_video_speed(2.4, 3.0, fps=10.0, min_slowdown=0.75)
    assert p_slow.strategy == "slowdown" and p_slow.speed_factor == pytest.approx(0.80, abs=0.01)

    p_frz = plan_video_speed(1.8, 2.9, fps=10.0, min_slowdown=0.75, max_freeze_hold_s=0.8)
    assert p_frz.strategy == "freeze_hold" and 0.0 < p_frz.freeze_tail_s <= 0.8

    p_loop = plan_video_speed(1.0, 4.0, fps=10.0, min_slowdown=0.75, max_freeze_hold_s=0.8)
    assert p_loop.strategy == "loop_crossfade" and p_loop.loop_count >= 4


@pytest.mark.parametrize("motion_name", list(SUPPORTED_MOTIONS))
def test_all_seven_camera_motions_render_on_still_and_video(tmp_path: Path, motion_name: str) -> None:
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    caps = detect_render_capabilities()
    enc = SelectedEncoder(name="libx264", is_hardware=False)
    img = _make_lavfi_image(tmp_path / "img.png")

    spec = SegmentSpec(
        index=0, shot_id=f"m_{motion_name}", clip_id="c1", asset_id="a1",
        source_kind="image", shot_type="stock_image", asset_path=str(img),
        timeline_start=0.0, timeline_duration=0.5, render_duration=0.5,
        motion=motion_name, punch_in_scale=1.05,
    )
    res = render_single_segment(
        spec, preset=TINY_PRESET, style=StyleBible(grade="cinematic_warm"), config=cfg,
        caps=caps, encoder=enc, cache=SegmentCache(tmp_path / "cache", enabled=False),
        work_dir=tmp_path / "work", logs_dir=tmp_path / "logs",
    )
    info = probe_media(res.output_path)
    assert (info.width, info.height) == (320, 180) and abs(info.duration - 0.5) <= 0.12


@pytest.mark.parametrize(
    "gen_type",
    ["text_card", "number_counter", "quote_card", "abstract_loop", "icon_scene", "simple_diagram", "location_card", "map"],
)
def test_all_generated_shot_types_render_cleanly_at_tiny_res(tmp_path: Path, gen_type: str) -> None:
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    caps = detect_render_capabilities()
    spec = SegmentSpec(
        index=0, shot_id=f"g_{gen_type}", clip_id="c1", asset_id="a1",
        source_kind="generated", shot_type=gen_type,
        timeline_start=0.0, timeline_duration=0.5, render_duration=0.5,
        on_screen_text="87% Growth in Jaipur: नमस्ते", narration_text="Rapid autonomous video growth",
    )
    res = render_single_segment(
        spec, preset=TINY_PRESET, style=StyleBible(palette=["#0E131F", "#FF5A36", "#F8FAFC"]),
        config=cfg, caps=caps, encoder=SelectedEncoder(name="libx264", is_hardware=False),
        cache=SegmentCache(tmp_path / "cache", enabled=False), work_dir=tmp_path / "work", logs_dir=tmp_path / "logs",
    )
    assert res.speed_strategy == "generated" and probe_media(res.output_path).duration >= 0.4


def test_exposure_measurement_and_3d_cube_lut_grading(tmp_path: Path) -> None:
    caps = detect_render_capabilities()
    dark_vid = tmp_path / "dark.mp4"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=0x181818:s=160x90:r=10:d=0.4", "-c:v", "libx264", "-preset", "ultrafast", str(dark_vid)])
    y_avg = measure_clip_luma(dark_vid, 0.0, caps)
    assert y_avg is not None and y_avg < 50.0
    delta = compute_exposure_brightness_delta(y_avg, target_luma=118.0)
    assert delta > 0.02

    cube = tmp_path / "identity.cube"
    cube.write_text(
        'TITLE "Identity"\nLUT_3D_SIZE 2\n'
        "0.0 0.0 0.0\n1.0 0.0 0.0\n0.0 1.0 0.0\n1.0 1.0 0.0\n"
        "0.0 0.0 1.0\n1.0 0.0 1.0\n0.0 1.0 1.0\n1.0 1.0 1.0\n",
        encoding="utf-8",
    )
    g = FilterGraph()
    v = append_color_grade(g, g.input_video(0), StyleBible(grade=str(cube)), exposure_delta=delta, flash_start_frames=2, fps=10.0, caps=caps)
    g.mark_output(v)
    out = tmp_path / "graded.mp4"
    run_ffmpeg(["-y", "-i", str(dark_vid), "-filter_complex", g.compile(), *g.map_args(), "-c:v", "libx264", "-preset", "ultrafast", str(out)])
    assert out.is_file()


def test_missing_asset_slate_cache_and_parallel_orchestrator(tmp_path: Path) -> None:
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    caps = detect_render_capabilities()
    enc = SelectedEncoder(name="libx264", is_hardware=False)
    cache = SegmentCache(tmp_path / "cache", enabled=True)

    spec_miss = SegmentSpec(
        index=0, shot_id="s_miss", clip_id="c1", asset_id="a_miss", source_kind="missing_placeholder",
        asset_path="/nonexistent/missing.mp4", timeline_start=0.0, timeline_duration=0.5, render_duration=0.5,
    )
    with pytest.raises(RenderError, match="unresolved on disk"):
        render_single_segment(spec_miss, preset=TINY_PRESET, style=StyleBible(), config=cfg, caps=caps, encoder=enc, cache=cache, work_dir=tmp_path / "w1", logs_dir=tmp_path / "logs", allow_placeholders=False)

    res1 = render_single_segment(spec_miss, preset=TINY_PRESET, style=StyleBible(), config=cfg, caps=caps, encoder=enc, cache=cache, work_dir=tmp_path / "w2", logs_dir=tmp_path / "logs", allow_placeholders=True)
    res2 = render_single_segment(spec_miss, preset=TINY_PRESET, style=StyleBible(), config=cfg, caps=caps, encoder=enc, cache=cache, work_dir=tmp_path / "w3", logs_dir=tmp_path / "logs", allow_placeholders=True)
    assert res1.cache_hit is False and res2.cache_hit is True

    vid = _make_lavfi_video(tmp_path / "short_src.mp4", duration=0.4)
    segs = [
        SegmentSpec(
            index=i, shot_id=f"s0{i}", clip_id=f"c{i}", asset_id=f"a{i}", source_kind="video",
            asset_path=str(vid), source_duration=0.4, timeline_start=i * 1.8, timeline_duration=1.8, render_duration=1.8,
            motion="push_in" if i % 2 == 0 else "pull_out",
        )
        for i in range(3)
    ]
    plan = RenderPlan(project_id="p1", project_name="Parallel", preset=TINY_PRESET, total_timeline_duration=5.4, expected_final_duration=5.4, segments=segs)
    events: list[dict[str, object]] = []
    bus = EventBus()
    bus.on("render.progress", lambda _n, payload: events.append(payload))

    results = render_all_segments(plan, style=StyleBible(), config=cfg, caps=caps, encoder=enc, cache=cache, work_dir=tmp_path / "work", logs_dir=tmp_path / "logs", jobs=2, event_bus=bus)
    assert len(results) == 3 and len(events) == 3
    assert all(r.speed_strategy == "loop_crossfade" for r in results)
