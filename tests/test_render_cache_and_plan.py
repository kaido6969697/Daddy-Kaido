"""Phase 5 Part 1 unit tests: FFmpeg capabilities, export presets, hardware encoder probe, SHA-256 segment cache, and RenderPlan IR."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from daddykaido.config import AppConfig
from daddykaido.errors import RenderError
from daddykaido.project.models import Asset, Clip, Project, ProjectMeta, Track
from daddykaido.render.cache import SegmentCache
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.encoders import probe_encoder_usable, select_video_encoder
from daddykaido.render.plan import build_render_plan
from daddykaido.render.presets import BUILTIN_EXPORT_PRESETS, resolve_export_preset


def test_capabilities_detection_and_simulated_missing_feature_hints() -> None:
    caps = detect_render_capabilities()
    assert caps.available is True
    assert caps.has_filter("xfade")
    assert caps.has_filter("loudnorm")
    assert len(caps.xfade_transitions) >= 10

    degraded = caps.without_features(
        missing_filters=["ass", "xfade", "sidechaincompress", "loudnorm"],
        missing_encoders=["libx264"],
    )
    assert not degraded.has_filter("ass")
    assert not degraded.has_filter("xfade")
    for k in ("ass", "xfade", "sidechaincompress", "loudnorm", "libx264"):
        assert k in degraded.fix_hints


def test_export_presets_weak_machine_termux_and_encoder_fallback() -> None:
    assert {"shorts_1080p", "youtube_1080p", "youtube_4k", "draft_540"} <= set(BUILTIN_EXPORT_PRESETS)

    p_land_draft = resolve_export_preset("youtube_1080p", project_width=1920, project_height=1080, draft=True)
    assert (p_land_draft.width, p_land_draft.height) == (960, 540)

    p_termux = resolve_export_preset("youtube_4k", is_termux=True)
    assert p_termux.x264_preset == "ultrafast"

    with pytest.raises(RenderError, match="Unknown export preset"):
        resolve_export_preset("nonexistent_preset_xyz")

    caps = detect_render_capabilities()
    enc = select_video_encoder(caps, BUILTIN_EXPORT_PRESETS["shorts_1080p"], prefer_hw=False)
    assert enc.name == "libx264"
    assert probe_encoder_usable("libx264", caps.ffmpeg_path) is True
    assert probe_encoder_usable("nonexistent_hw_encoder_xyz", caps.ffmpeg_path) is False


def test_segment_cache_key_determinism_hit_miss_and_lru_eviction(tmp_path: Path) -> None:
    cache = SegmentCache(tmp_path / "seg_cache", max_mb=1, enabled=True)
    k1 = SegmentCache.compute_key(
        asset_sha256="abc123",
        shot_spec={"b": 2, "a": 1},
        style_spec={"color_grade": "warm"},
        preset_spec={"w": 320, "h": 180},
    )
    k2 = SegmentCache.compute_key(
        asset_sha256="abc123",
        shot_spec={"a": 1, "b": 2},
        style_spec={"color_grade": "warm"},
        preset_spec={"h": 180, "w": 320},
    )
    k3 = SegmentCache.compute_key(
        asset_sha256="abc123",
        shot_spec={"a": 1, "b": 99},
        style_spec={"color_grade": "warm"},
        preset_spec={"w": 320, "h": 180},
    )
    assert k1 == k2 and k1 != k3
    assert cache.lookup(k1) is None

    payload = b"x" * (500 * 1024)
    f_old = tmp_path / "old.mp4"
    f_old.write_bytes(payload)
    p1 = cache.store("1" * 64, f_old, metadata={"speed_strategy": "normal"})
    os.utime(p1, (time.time() - 100, time.time() - 100))

    p2 = cache.store("2" * 64, f_old, metadata={"speed_strategy": "slowdown"})
    os.utime(p2, (time.time() - 50, time.time() - 50))

    cache.store("3" * 64, f_old, metadata={"speed_strategy": "freeze_hold"})

    assert cache.lookup("1" * 64) is None
    assert cache.lookup("2" * 64) is not None
    assert cache.lookup("3" * 64) is not None
    assert cache.load_metadata("3" * 64)["speed_strategy"] == "freeze_hold"


def test_render_plan_builder_filters_range_and_shots(tmp_path: Path) -> None:
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    caps = detect_render_capabilities()
    proj = Project(
        name="Plan Demo",
        meta=ProjectMeta(width=1080, height=1920, fps=30.0),
        assets={
            "a1": Asset(id="a1", path="pending://render_engine/text_card/s01", type="video", status="pending", shot_id="s01"),
            "a2": Asset(id="a2", path="pending://render_engine/number_counter/s02", type="video", status="pending", shot_id="s02"),
            "a3": Asset(id="a3", path="pending://render_engine/quote_card/s03", type="video", status="pending", shot_id="s03"),
        },
        tracks=[
            Track(
                id="v1",
                name="Main",
                kind="video",
                clips=[
                    Clip(id="clip_s01", asset_id="a1", start=0.0, duration=2.0),
                    Clip(id="clip_s02", asset_id="a2", start=2.0, duration=2.0),
                    Clip(id="clip_s03", asset_id="a3", start=4.0, duration=2.0),
                ],
            )
        ],
    )
    full = build_render_plan(proj, cfg, caps)
    assert len(full.segments) == 3
    assert full.expected_final_duration == pytest.approx(6.5, abs=0.05)

    sub_shots = build_render_plan(proj, cfg, caps, only_shots=["s02"])
    assert [s.shot_id for s in sub_shots.segments] == ["s02"]
    assert sub_shots.end_hold_seconds == 0.0

    sub_range = build_render_plan(proj, cfg, caps, time_range=(1.8, 4.2))
    assert [s.shot_id for s in sub_range.segments] == ["s01", "s02", "s03"]
