"""Tests for edge cases across Phase 3: budget exhaustion mid-batches, map-reduce understand, critic rollback, and explain errors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from daddykaido.brain.budget import CallBudgetTracker
from daddykaido.brain.fallback import extract_english_visual_queries, infer_niche_offline, load_hinglish_glossary, load_stopwords
from daddykaido.brain.jsonfix import extract_json_payload
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import ShotPlan, StoryBlueprint, infer_produced_by
from daddykaido.brain.plan_io import run_brain_pipeline
from daddykaido.brain.prompts import discover_prompts
from daddykaido.brain.stages.critic import run_critic_stage
from daddykaido.brain.stages.understand import run_understand_stage
from daddykaido.cli import app
from daddykaido.config import AppConfig
from daddykaido.errors import AllProvidersFailed
from daddykaido.hear.report import load_voice_analysis
from tests.test_brain_part1_llm_and_prompts import FakeLLM

runner = CliRunner()
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.mark.parametrize(
    ("shot_type", "expected_producer"),
    [
        ("stock_video", "asset_hunter"),
        ("stock_image", "asset_hunter"),
        ("archive_photo", "asset_hunter"),
        ("map", "render_engine"),
        ("text_card", "render_engine"),
        ("number_counter", "render_engine"),
        ("quote_card", "render_engine"),
        ("simple_diagram", "render_engine"),
        ("abstract_loop", "render_engine"),
        ("icon_scene", "render_engine"),
    ],
)
def test_infer_produced_by_for_all_10_shot_types(shot_type: str, expected_producer: str) -> None:
    assert infer_produced_by(shot_type) == expected_producer


@pytest.mark.parametrize(
    ("text", "expected_niche"),
    [
        ("How compound interest and bank inflation affect money", "finance"),
        ("Ancient Roman empire war in 4th century history", "history"),
        ("Quantum physics and deep space planet orbit", "science"),
        ("Python algorithm startup computer code", "tech"),
        ("Unsolved detective murder mystery case", "crime"),
        ("Daily habit discipline mehnat and focus", "motivational"),
    ],
)
def test_infer_niche_offline_categories(text: str, expected_niche: str) -> None:
    assert infer_niche_offline(text) == expected_niche


@pytest.mark.parametrize(
    "messy_json",
    [
        '```json\n{"a": 1, "b": [2, 3,]}\n```',
        'Here is the output:\n{"a": 1, // inline comment\n"b": [2, 3]}\nThanks!',
        "{'a': 1, 'b': [2, 3], 'ok': True}",
        '{"a": 1, "b": [2, 3',
        '/* header */ {"a": 1, "b": [2, 3]} /* footer */',
    ],
)
def test_jsonfix_parametrized_malformed_variants(messy_json: str) -> None:
    data = extract_json_payload(messy_json)
    assert data["a"] == 1 and data["b"] == [2, 3]


def test_understand_stage_map_reduce_on_oversized_analysis_markdown() -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    prompts = discover_prompts()
    sec1_bp = json.dumps({"schema_version": "1.0", "logline": "Section 1 summary", "key_numbers_and_facts": ["90%"]})
    sec2_bp = json.dumps({"schema_version": "1.0", "logline": "Section 2 summary", "key_numbers_and_facts": ["London"]})
    merged_bp = json.dumps({"schema_version": "1.0", "logline": "Merged global blueprint", "niche": "finance"})

    fake = FakeLLM([sec1_bp, sec2_bp, merged_bp])
    caller = BrainLLMCaller(baddy=fake, budget=CallBudgetTracker(max_calls=10))
    huge_md = "X" * 9500  # Exceeds understand_v1 max_input_chars (7600) -> triggers per-section map-reduce
    bp, warns = run_understand_stage(va, caller, prompts, analysis_md=huge_md, niche_hint="finance")
    assert bp.logline == "Merged global blueprint"
    assert caller.budget.calls_used == 3
    assert warns == []


def test_max_calls_budget_exhaustion_degrades_gracefully_to_fallback_without_crashing(tmp_path: Path) -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    bp_json = json.dumps({"schema_version": "1.0", "logline": "Tight budget blueprint", "niche": "finance"})
    # max_calls=1 allows Understand to run on LLM, then Style, Strategy, Shots, and Critic gracefully degrade!
    fake = FakeLLM([bp_json])
    bp, style, plan, est = run_brain_pipeline(
        va, fmt="long", max_calls=1, out_dir=tmp_path / "tight_out", config=cfg, baddy=fake
    )
    assert bp.logline == "Tight budget blueprint"
    assert len(plan.shots) >= 2
    assert plan.format == "long"
    assert plan.shots[0].queries.orientation == "landscape"
    assert est.degraded_batching is True


def test_provider_failure_in_stage_falls_back_cleanly_to_deterministic_plan(tmp_path: Path) -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_hinglish.json")
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    failing_llm = FakeLLM([AllProvidersFailed("Simulated total outage")] * 6)
    bp, style, plan, _ = run_brain_pipeline(
        va, fmt="short", out_dir=tmp_path / "outage_out", config=cfg, baddy=failing_llm
    )
    assert len(plan.shots) >= 3
    assert plan.plan_score >= 75.0
    assert any("fallback" in w.lower() for w in plan.warnings)


def test_critic_rolls_back_patch_that_lowers_plan_score() -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    prompts = discover_prompts()
    _, _, good_plan, _ = run_brain_pipeline(va, fmt="short", offline=True)
    # Critic tries to collapse all shots to the same shot_type & generic 1-word query, lowering variety/query score
    bad_patch_resp = json.dumps(
        {
            "summary": "Bad patch hurting variety and query specificity.",
            "issues": ["flatten shot types"],
            "patches": [
                {
                    "op": "change_type",
                    "shot_id": s.id,
                    "new_shot_type": "stock_video",
                    "reason": "Test rollback",
                }
                for s in good_plan.shots
            ]
            + [
                {
                    "op": "change_query",
                    "shot_id": good_plan.shots[0].id,
                    "new_query": "money",
                    "reason": "Generic 1-word query",
                }
            ],
        }
    )
    fake = FakeLLM([bad_patch_resp])
    after_plan, notes = run_critic_stage(
        good_plan, StoryBlueprint(logline="Hook test"), BrainLLMCaller(baddy=fake), prompts, analysis=va
    )
    assert after_plan.plan_score == good_plan.plan_score
    assert len(after_plan.shots) == len(good_plan.shots)
    assert any("rolled back" in n.lower() for n in notes)


def test_hinglish_devanagari_words_translate_to_english_queries() -> None:
    glossary = load_hinglish_glossary()
    stopwords = load_stopwords()
    used: set[str] = set()
    p, alts = extract_english_visual_queries("पैसा और समय बहुत ज़रूरी है", glossary, stopwords, used)
    assert all(ord(ch) < 128 for ch in p)
    assert len(alts) == 3


def test_cli_brain_explain_unknown_shot_returns_structured_json_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DK_CONFIG_PATH", str(tmp_path / "cfg.yaml"))
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
    sp = tmp_path / "empty_plan.json"
    sp.write_text(ShotPlan().model_dump_json(), encoding="utf-8")

    res = runner.invoke(app, ["brain", "explain", "nonexistent_shot", "--plan", str(sp), "--json"])
    assert res.exit_code == 1
    err = json.loads(res.stdout)
    assert err["ok"] is False and "fix_hint" in err["error"]
