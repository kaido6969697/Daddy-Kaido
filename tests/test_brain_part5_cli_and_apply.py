"""Tests for Phase-3 Part 5: end-to-end FakeLLM pipeline, mid-run failover, apply_shot_plan undo/validate, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from daddykaido.brain.plan_io import format_shot_plan_markdown, run_brain_pipeline
from daddykaido.cli import app
from daddykaido.commands import CommandRegistry, describe_commands
from daddykaido.config import AppConfig
from daddykaido.hear.report import load_voice_analysis
from daddykaido.plugins.loader import discover_plugins
from daddykaido.project.models import Project
from daddykaido.project.validate import validate_project
from daddykaido.skills import discover_skills
from tests.test_brain_part1_llm_and_prompts import FakeLLM

runner = CliRunner()
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_new_phase3_skills_and_apply_shot_plan_command_registered() -> None:
    skill_names = {s.name for s in discover_skills()}
    assert {"shot_planning", "visual_metaphors", "story_structure"}.issubset(skill_names)

    cmd_schema = describe_commands()
    assert "apply_shot_plan" in cmd_schema["commands"]


def test_full_brain_pipeline_with_fenced_json_and_midrun_provider_switch(tmp_path: Path) -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    cfg = AppConfig(workspace_dir=tmp_path / "ws")

    bp_fenced = """```json
{
  "schema_version": "1.0",
  "logline": "How silent inflation erodes 90% of cash savers.",
  "niche": "finance",
  "audience": "savers",
  "tone": "urgent",
  "language_of_narration": "en",
  "emotional_arc": [{"time": 0.0, "feeling": "alarm", "intensity": 0.85}],
  "hook_analysis": "Opens with 90% statistic.",
  "sections": [{"id": "sec_1", "start": 0.0, "end": 4.3, "purpose": "hook", "key_message": "90% lose wealth."}, {"id": "sec_2", "start": 4.8, "end": 9.0, "purpose": "payoff", "key_message": "Gold preserved value."}],
  "key_entities": [{"name": "London", "kind": "place", "first_time": 5.09}],
  "key_numbers_and_facts": ["90% of savers"],
  "claims_needing_visual_proof": ["90% loss"],
  "retention_risks": [],
}
```"""
    style_resp = '{"preset_name": "finance-bold", "motion_intensity": 0.72, "contrast": 1.18}'
    strat_resp = '{"strategies": [{"section_id": "sec_1", "visual_approach": "Bold counters", "pacing_target_s": 2.0, "intensity": 0.85, "hook_handling": "Fast cut", "preferred_shot_types": ["number_counter", "stock_video"]}]}'
    shots_resp = json.dumps(
        {
            "shots": [
                {
                    "id": "s1",
                    "beat_id": "beat_1",
                    "start": 0.0,
                    "end": 1.80,
                    "duration": 1.80,
                    "narration_text": "90% of savers lose wealth.",
                    "visual_intent": "90% stat counter",
                    "shot_type": "number_counter",
                    "produced_by": "render_engine",
                    "queries": {
                        "primary": "melting ice cube spotlight",
                        "alternates": ["coins falling dark table", "hourglass sand macro", "vault door steel"],
                        "negative_keywords": ["watermark"],
                        "orientation": "portrait",
                    },
                    "camera_motion": "push_in",
                    "transition_in": "cut",
                    "transition_out": "cut",
                    "caption_emphasis": ["w_01"],
                    "sfx_cue": "whoosh",
                    "mood": "tense",
                    "fallback_chain": [{"shot_type": "stock_image", "query": "coins stack"}],
                },
                {
                    "id": "s2",
                    "beat_id": "beat_2",
                    "start": 1.80,
                    "end": 4.30,
                    "duration": 2.50,
                    "narration_text": "Inflation melts idle cash",
                    "visual_intent": "Banknotes under heat",
                    "shot_type": "stock_video",
                    "produced_by": "asset_hunter",
                    "queries": {
                        "primary": "crisp banknotes magnifying glass",
                        "alternates": ["stock ticker red screen", "empty leather wallet", "candle burning down"],
                        "negative_keywords": ["cartoon"],
                        "orientation": "portrait",
                    },
                    "camera_motion": "drift",
                    "transition_in": "cut",
                    "transition_out": "cut",
                    "caption_emphasis": ["w_06"],
                    "sfx_cue": "none",
                    "mood": "tense",
                    "fallback_chain": [{"shot_type": "text_card", "query": "Inflation melts cash"}],
                },
                {
                    "id": "s3",
                    "beat_id": "beat_3",
                    "start": 4.30,
                    "end": 9.00,
                    "duration": 4.70,
                    "narration_text": "In London gold preserved purchasing power.",
                    "visual_intent": "London map + gold bars",
                    "shot_type": "map",
                    "produced_by": "render_engine",
                    "queries": {
                        "primary": "london financial district aerial",
                        "alternates": ["gleaming gold bullion bars", "vintage brass balance scale", "marble bank facade"],
                        "negative_keywords": ["blurry"],
                        "orientation": "portrait",
                    },
                    "camera_motion": "pull_out",
                    "transition_in": "fade_transition",
                    "transition_out": "cut",
                    "caption_emphasis": ["w_12"],
                    "sfx_cue": "none",
                    "mood": "authoritative",
                    "fallback_chain": [{"shot_type": "archive_photo", "query": "historic london bank"}],
                },
            ]
        }
    )
    critic_resp = '{"summary": "Strong varied plan.", "issues": [], "patches": []}'

    # Simulate Baddy switching providers mid-run (groq -> cerebras -> google_ai_studio)
    fake_llm = FakeLLM(
        [
            (bp_fenced, "groq"),
            (style_resp, "groq"),
            (strat_resp, "cerebras"),
            (shots_resp, "cerebras"),
            (critic_resp, "google_ai_studio"),
        ]
    )
    out_dir = tmp_path / "brain_out"
    bp, style, plan, est = run_brain_pipeline(va, fmt="short", out_dir=out_dir, config=cfg, baddy=fake_llm)

    assert (out_dir / "blueprint.json").is_file()
    assert (out_dir / "style_bible.json").is_file()
    assert (out_dir / "shot_plan.json").is_file()
    assert (out_dir / "shot_plan.md").is_file()
    assert style.preset_name == "finance-bold"
    assert plan.plan_score >= 85.0
    assert est.estimated_total_calls >= 4
    md = format_shot_plan_markdown(plan, bp, style)
    assert "melting ice cube spotlight" in md


def test_apply_shot_plan_command_creates_pending_assets_keyframes_and_undoes_cleanly(tmp_path: Path) -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_hinglish.json")
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    out_dir = tmp_path / "hinglish_plan"
    run_brain_pipeline(va, fmt="short", offline=True, out_dir=out_dir, config=cfg)

    proj = Project(name="Hinglish Edit")
    cmd = CommandRegistry().create(
        "apply_shot_plan",
        proj,
        shot_plan_path=str(out_dir / "shot_plan.json"),
        blueprint_path=str(out_dir / "blueprint.json"),
        style_bible_path=str(out_dir / "style_bible.json"),
        analysis_path=str(FIXTURES / "voice_analysis_hinglish.json"),
    )
    res = cmd.execute()
    assert res["ok"] is True
    assert res["pending_assets"] >= 3
    assert all(a.status == "pending" and a.shot_id for a in proj.assets.values())

    # Pending assets must pass Phase-1 logical validation even with check_files_exist=True!
    plugins = discover_plugins().enabled_names()
    val_issues = validate_project(proj, known_plugins=plugins, check_files_exist=True)
    assert [i for i in val_issues if i.severity == "error"] == []

    v_tracks = [t for t in proj.tracks if t.kind == "video"]
    assert len(v_tracks) == 1 and len(v_tracks[0].clips) >= 3
    assert any(len(c.keyframes) >= 2 for c in v_tracks[0].clips)

    cmd.undo()
    assert len(proj.assets) == 0
    assert len(proj.tracks) == 0
    assert len(proj.markers) == 0


def test_cli_brain_plan_offline_review_score_explain_style_and_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DK_CONFIG_PATH", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("DK_SECRETS_FILE", str(tmp_path / "secrets.yaml"))

    out_dir = tmp_path / "cli_brain_out"
    proj_file = tmp_path / "my.json"

    r_plan = runner.invoke(
        app,
        [
            "brain",
            "plan",
            str(FIXTURES / "voice_analysis_hinglish.json"),
            "--niche",
            "finance",
            "--format",
            "short",
            "--offline",
            "--project",
            str(proj_file),
            "--out",
            str(out_dir),
            "--json",
        ],
    )
    assert r_plan.exit_code == 0, r_plan.stdout
    plan_data = json.loads(r_plan.stdout)
    assert plan_data["ok"] is True
    assert plan_data["plan_score"] >= 75.0
    assert proj_file.is_file()

    sp_file = out_dir / "shot_plan.json"
    r_score = runner.invoke(app, ["brain", "score", str(sp_file), "--json"])
    assert r_score.exit_code == 0 and json.loads(r_score.stdout)["plan_score"] >= 75.0

    r_rev = runner.invoke(app, ["brain", "review", str(sp_file), "--offline", "--json"])
    assert r_rev.exit_code == 0 and json.loads(r_rev.stdout)["ok"] is True

    r_exp = runner.invoke(app, ["brain", "explain", "shot_001", "--plan", str(sp_file), "--json"])
    assert r_exp.exit_code == 0 and json.loads(r_exp.stdout)["shot"]["id"] == "shot_001"

    r_slist = runner.invoke(app, ["style", "list", "--json"])
    assert r_slist.exit_code == 0 and json.loads(r_slist.stdout)["count"] >= 10

    r_sshow = runner.invoke(app, ["style", "show", "documentary-dark", "--json"])
    assert r_sshow.exit_code == 0 and json.loads(r_sshow.stdout)["preset"]["preset_name"] == "documentary-dark"

    r_plist = runner.invoke(app, ["prompts", "list", "--json"])
    assert r_plist.exit_code == 0 and len(json.loads(r_plist.stdout)["prompts"]) >= 8

    r_pshow = runner.invoke(app, ["prompts", "show", "shots_batch_v1", "--json"])
    assert r_pshow.exit_code == 0 and json.loads(r_pshow.stdout)["prompt"]["stage"] == "shots"

    r_ptest = runner.invoke(app, ["prompts", "test", "understand_v1", "--niche", "finance", "--json"])
    assert r_ptest.exit_code == 0 and json.loads(r_ptest.stdout)["user_chars"] > 100


def test_edited_shot_plan_markdown_roundtrips_into_shot_plan_and_scores(tmp_path: Path) -> None:
    from daddykaido.brain.plan_io import load_shot_plan

    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    out_dir = tmp_path / "md_edit_plan"
    run_brain_pipeline(va, fmt="short", offline=True, out_dir=out_dir, config=cfg)

    md_path = out_dir / "shot_plan.md"
    md_text = md_path.read_text(encoding="utf-8")
    orig_q = load_shot_plan(out_dir / "shot_plan.json").shots[0].queries.primary
    edited_md = md_text.replace(f"**{orig_q}**", "**golden bullion vault macro**", 1)
    md_path.write_text(edited_md, encoding="utf-8")

    reloaded = load_shot_plan(md_path)
    assert reloaded.shots[0].queries.primary == "golden bullion vault macro"
    assert reloaded.plan_score >= 75.0

