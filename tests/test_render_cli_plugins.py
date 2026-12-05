"""Phase 5 Part 5 CLI, commands undo/redo, built-in plugins & skills verification tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from daddykaido.cli import app
from daddykaido.commands import CommandRegistry
from daddykaido.plugins.loader import discover_plugins
from daddykaido.project.io import save_project
from daddykaido.skills.loader import discover_skills
from tests.test_render_e2e_qc_cli import build_20_shot_project

runner = CliRunner()


def test_phase5_commands_undo_redo_plugins_skills_and_cli_subcommands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DK_CONFIG_PATH", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("DK_SECRETS_FILE", str(tmp_path / "secrets.yaml"))

    reg = discover_plugins()
    p_names = {p.name for p in reg.list_all() if p.enabled}
    assert {
        "preset_shorts_1080p",
        "effect_ken_burns",
        "transition_slide_left",
        "caption_karaoke_sweep",
        "audio_source_procedural",
    } <= p_names

    skills = discover_skills()
    s_names = {s.name for s in skills}
    assert {"transitions_guide", "color_consistency", "caption_design", "motion_restraint", "audio_polish"} <= s_names

    proj = build_20_shot_project(tmp_path)
    cmd = CommandRegistry().create(
        "set_export", proj, preset="youtube_1080p", caption_style="karaoke_sweep", progress_bar=True
    )
    res_exec = cmd.execute()
    assert res_exec["ok"] is True and proj.export["preset"] == "youtube_1080p"
    cmd.undo()
    assert proj.export.get("preset") != "youtube_1080p"
    cmd.redo()
    assert proj.export["preset"] == "youtube_1080p"

    proj_file = tmp_path / "cli_proj.json"
    save_project(proj, proj_file)

    r_doc = runner.invoke(app, ["render", "doctor", "--json"])
    assert r_doc.exit_code == 0 and json.loads(r_doc.stdout)["ok"] is True

    r_pre = runner.invoke(app, ["export", "presets", "--json"])
    assert r_pre.exit_code == 0 and len(json.loads(r_pre.stdout)["presets"]) >= 4

    r_fnt = runner.invoke(app, ["fonts", "list", "--json"])
    assert r_fnt.exit_code == 0 and len(json.loads(r_fnt.stdout)["fonts"]) >= 6

    r_aud = runner.invoke(app, ["audio", "hunt", str(proj_file), "--mood", "uplifting", "--json"])
    assert r_aud.exit_code == 0 and json.loads(r_aud.stdout)["ok"] is True

    r_plan = runner.invoke(app, ["render", "plan", str(proj_file), "--draft", "--json"])
    assert r_plan.exit_code == 0 and len(json.loads(r_plan.stdout)["plan"]["segments"]) == 20

    cli_mp4 = tmp_path / "cli_out" / "short_preview.mp4"
    r_ren = runner.invoke(app, ["render", str(proj_file), "--out", str(cli_mp4), "--draft", "--shots", "s01,s02", "--json"])
    assert r_ren.exit_code == 0, r_ren.stdout
    assert json.loads(r_ren.stdout)["passed_qc"] is True and cli_mp4.is_file()

    r_qc = runner.invoke(app, ["render", "qc", str(cli_mp4), "--strict", "--json"])
    assert r_qc.exit_code == 0 and json.loads(r_qc.stdout)["ok"] is True
