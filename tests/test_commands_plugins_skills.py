"""Comprehensive tests for all 15 commands + undo/redo, batch rollback, plugins, and skills."""

from __future__ import annotations

from pathlib import Path

import pytest

from daddykaido.commands import CommandRegistry, describe_commands, execute_batch
from daddykaido.errors import CommandError, SkillError
from daddykaido.plugins import EventBus, check_version_compatible, discover_plugins
from daddykaido.project.models import Asset, Project
from daddykaido.skills import build_skill_context, discover_skills, load_skill_file, select_skills


def _sample_project() -> Project:
    return Project(
        name="CmdTest",
        assets={
            "vid1": Asset(id="vid1", path="a.mp4", type="video", duration=20.0),
            "aud1": Asset(id="aud1", path="a.wav", type="audio", duration=20.0),
        },
    )


def test_describe_commands_contains_all_15_commands() -> None:
    schema = describe_commands()
    expected = {
        "add_track",
        "add_clip",
        "trim_clip",
        "split_clip",
        "move_clip",
        "delete_clip",
        "ripple_delete",
        "set_keyframe",
        "apply_effect",
        "remove_effect",
        "add_transition",
        "add_caption_block",
        "set_audio_gain",
        "add_marker",
        "set_style",
        "import_voiceover",
        "apply_shot_plan",
        "resolve_asset",
        "swap_asset",
    }
    assert expected.issubset(set(schema["commands"].keys()))
    assert schema["command_count"] >= 19


def test_track_marker_and_style_commands_with_undo_redo() -> None:
    proj = _sample_project()
    reg = CommandRegistry()

    c_trk = reg.create("add_track", proj, kind="video", name="V1", track_id="v1")
    res = c_trk.execute()
    assert res["ok"] is True and len(proj.tracks) == 1
    c_trk.undo()
    assert len(proj.tracks) == 0
    c_trk.redo()
    assert len(proj.tracks) == 1

    c_mkr = reg.create("add_marker", proj, time=1.5, label="Beat 1", type="beat", marker_id="m1")
    c_mkr.execute()
    assert len(proj.markers) == 1
    c_mkr.undo()
    assert len(proj.markers) == 0
    c_mkr.redo()
    assert proj.markers[0].label == "Beat 1"

    c_sty = reg.create("set_style", proj, grade="cinematic_teal", music_mood="tense")
    c_sty.execute()
    assert proj.style.grade == "cinematic_teal"
    c_sty.undo()
    assert proj.style.grade == "neutral"


def test_clip_commands_add_trim_split_move_keyframe_delete_ripple_and_undo() -> None:
    proj = _sample_project()
    reg = CommandRegistry()
    reg.create("add_track", proj, kind="video", track_id="v1").execute()

    c_add1 = reg.create("add_clip", proj, track_id="v1", asset_id="vid1", start=0.0, duration=4.0, clip_id="c1")
    c_add1.execute()
    assert len(proj.tracks[0].clips) == 1
    c_add1.undo()
    assert len(proj.tracks[0].clips) == 0
    c_add1.redo()

    c_trim = reg.create("trim_clip", proj, clip_id="c1", in_point=1.0, duration=6.0)
    c_trim.execute()
    assert proj.tracks[0].clips[0].duration == 6.0
    c_trim.undo()
    assert proj.tracks[0].clips[0].duration == 4.0
    c_trim.redo()

    c_split = reg.create("split_clip", proj, clip_id="c1", split_time=2.0, new_clip_id="c2")
    c_split.execute()
    assert len(proj.tracks[0].clips) == 2
    c_split.undo()
    assert len(proj.tracks[0].clips) == 1 and proj.tracks[0].clips[0].duration == 6.0
    c_split.redo()

    c_move = reg.create("move_clip", proj, clip_id="c2", new_start=3.0)
    c_move.execute()
    assert [c for c in proj.tracks[0].clips if c.id == "c2"][0].start == 3.0
    c_move.undo()
    assert [c for c in proj.tracks[0].clips if c.id == "c2"][0].start == 2.0

    c_kf = reg.create("set_keyframe", proj, clip_id="c1", property="scale", time=0.5, value=1.15, easing="ease_out")
    c_kf.execute()
    assert len(proj.tracks[0].clips[0].keyframes) == 1
    c_kf.undo()
    assert len(proj.tracks[0].clips[0].keyframes) == 0

    c_rip = reg.create("ripple_delete", proj, clip_id="c1")
    c_rip.execute()
    assert len(proj.tracks[0].clips) == 1
    assert proj.tracks[0].clips[0].id == "c2"
    assert proj.tracks[0].clips[0].start == 0.0
    c_rip.undo()
    assert len(proj.tracks[0].clips) == 2

    c_del = reg.create("delete_clip", proj, clip_id="c1")
    c_del.execute()
    assert len(proj.tracks[0].clips) == 1 and proj.tracks[0].clips[0].start == 2.0
    c_del.undo()
    assert len(proj.tracks[0].clips) == 2


def test_effect_transition_caption_and_audio_commands_with_undo() -> None:
    proj = _sample_project()
    reg = CommandRegistry()
    reg.create("add_track", proj, kind="video", track_id="v1").execute()
    reg.create("add_track", proj, kind="audio", track_id="a1").execute()
    reg.create("add_track", proj, kind="caption", track_id="cap1").execute()
    reg.create("add_clip", proj, track_id="v1", asset_id="vid1", start=0.0, duration=3.0, clip_id="vc1").execute()
    reg.create("add_clip", proj, track_id="a1", asset_id="aud1", start=0.0, duration=3.0, clip_id="ac1").execute()

    c_fx = reg.create("apply_effect", proj, clip_id="vc1", plugin="zoom_effect", params={"end_zoom": 1.2}, effect_id="fx1")
    c_fx.execute()
    assert len(proj.tracks[0].clips[0].effects) == 1
    c_fx.undo()
    assert len(proj.tracks[0].clips[0].effects) == 0
    c_fx.redo()

    c_rm = reg.create("remove_effect", proj, clip_id="vc1", effect_id="fx1")
    c_rm.execute()
    assert len(proj.tracks[0].clips[0].effects) == 0
    c_rm.undo()
    assert len(proj.tracks[0].clips[0].effects) == 1

    c_tr = reg.create("add_transition", proj, clip_id="vc1", plugin="fade_transition", side="in", duration=0.5)
    c_tr.execute()
    assert proj.tracks[0].clips[0].transition_in is not None
    c_tr.undo()
    assert proj.tracks[0].clips[0].transition_in is None

    c_cap = reg.create(
        "add_caption_block",
        proj,
        track_id="cap1",
        start=0.0,
        duration=1.5,
        text="Watch this closely",
        highlight_words=["closely"],
        caption_id="cb1",
    )
    c_cap.execute()
    assert len(proj.tracks[2].captions) == 1
    c_cap.undo()
    assert len(proj.tracks[2].captions) == 0

    c_gain = reg.create("set_audio_gain", proj, clip_id="ac1", volume=0.35, fade_in=0.2, fade_out=0.5, ducking=True)
    c_gain.execute()
    assert proj.tracks[1].audio_clips[0].volume == 0.35 and proj.tracks[1].audio_clips[0].ducking is True
    c_gain.undo()
    assert proj.tracks[1].audio_clips[0].volume == 1.0


def test_batch_transaction_rollback_and_dry_run() -> None:
    proj = _sample_project()
    ops_fail = [
        {"command": "add_track", "args": {"kind": "video", "track_id": "v1"}},
        {"command": "add_clip", "args": {"track_id": "v1", "asset_id": "vid1", "start": 0.0, "duration": 2.0}},
        {"command": "trim_clip", "args": {"clip_id": "DOES_NOT_EXIST", "duration": 1.0}},
    ]
    with pytest.raises(CommandError):
        execute_batch(proj, ops_fail)
    assert len(proj.tracks) == 0

    ops_good = [
        {"command": "add_track", "args": {"kind": "video", "track_id": "v1"}},
        {"command": "add_clip", "args": {"track_id": "v1", "asset_id": "vid1", "start": 0.0, "duration": 3.0}},
    ]
    dry_res = execute_batch(proj, ops_good, dry_run=True)
    assert dry_res["ok"] is True and dry_res["data"]["projected_duration"] == 3.0
    assert len(proj.tracks) == 0

    real_res = execute_batch(proj, ops_good, dry_run=False)
    assert real_res["ok"] is True and len(proj.tracks) == 1


def test_builtin_plugins_return_ffmpeg_filters_and_broken_plugin_never_crashes(tmp_path: Path) -> None:
    broken_dir = tmp_path / "user_plugins" / "totally_broken"
    broken_dir.mkdir(parents=True)
    (broken_dir / "plugin.yaml").write_text(
        "name: totally_broken\nversion: '0.1.0'\ntype: effect\nentry: 'plugin.py:build_filter'\n",
        encoding="utf-8",
    )
    (broken_dir / "plugin.py").write_text("raise RuntimeError('Boom on import!')\n", encoding="utf-8")

    incompat_dir = tmp_path / "user_plugins" / "future_only"
    incompat_dir.mkdir(parents=True)
    (incompat_dir / "plugin.yaml").write_text(
        "name: future_only\nversion: '0.1.0'\ntype: effect\nrequires: '>=99.0.0'\nentry: 'plugin.py:build_filter'\n",
        encoding="utf-8",
    )
    (incompat_dir / "plugin.py").write_text("def build_filter(): return 'null'\n", encoding="utf-8")

    events: list[tuple[str, dict[str, object]]] = []
    bus = EventBus()
    bus.on("plugin.disabled", lambda name, data: events.append((name, data)))

    reg = discover_plugins(user_plugins_dir=tmp_path / "user_plugins", event_bus=bus)
    assert "fade_transition" in reg.enabled_names()
    assert "zoom_effect" in reg.enabled_names()
    assert "basic_captions" in reg.enabled_names()

    broken = reg.get("totally_broken")
    assert broken is not None and broken.enabled is False and "Boom on import" in (broken.error or "")
    future = reg.get("future_only")
    assert future is not None and future.enabled is False
    assert len(events) == 2

    fade_str = reg.require_enabled("fade_transition").invoke(side="in", start_time=0.0, duration=0.5)
    zoom_str = reg.require_enabled("zoom_effect").invoke(start_zoom=1.0, end_zoom=1.12, duration=2.0, fps=30)
    cap_str = reg.require_enabled("basic_captions").invoke(text="Hello: World", start=0.0, end=1.5)
    assert "fade=t=in" in fade_str
    assert "zoompan=" in zoom_str
    assert "drawtext=" in cap_str


def test_version_compatibility_checker() -> None:
    assert check_version_compatible(">=0.1.0,<1.0.0", "0.1.0") is True
    assert check_version_compatible(">0.2.0", "0.1.0") is False


def test_skills_discovery_selection_and_budgeted_context(tmp_path: Path) -> None:
    skills = discover_skills()
    names = {s.name for s in skills}
    assert {"pacing", "hooks", "captions", "audio_mixing", "shot_variety"}.issubset(names)

    hook_selected = select_skills(skills, tags=["hooks", "intro"], niche="shorts")
    assert hook_selected[0].name == "hooks"

    bundled = build_skill_context(skills, char_budget=900)
    assert 0 < len(bundled) <= 900
    assert "Skill:" in bundled

    bad_skill = tmp_path / "bad.md"
    bad_skill.write_text("No front matter at all", encoding="utf-8")
    with pytest.raises(SkillError):
        load_skill_file(bad_skill)
