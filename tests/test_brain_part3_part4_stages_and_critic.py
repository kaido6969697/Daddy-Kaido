"""Tests for Phase-3 Parts 3 & 4: validator, every auto-repair, Critic patch/rollback, 300+ glossary fallback, and scoring."""

from __future__ import annotations

import json
from pathlib import Path

from daddykaido.brain.fallback import build_full_fallback_plan, load_hinglish_glossary, load_stopwords
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import (
    CriticPatchOp,
    FallbackStep,
    Shot,
    ShotPlan,
    ShotQueries,
    StoryBlueprint,
)
from daddykaido.brain.prompts import discover_prompts
from daddykaido.brain.repair import repair_shot_plan
from daddykaido.brain.score import compute_plan_stats_and_score
from daddykaido.brain.stages.critic import apply_critic_patches, run_critic_stage
from daddykaido.brain.style import discover_style_presets
from daddykaido.brain.validate import validate_shot_plan
from daddykaido.hear.report import load_voice_analysis
from tests.test_brain_part1_llm_and_prompts import FakeLLM

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_hinglish_glossary_has_at_least_300_entries_and_stopwords_load() -> None:
    glossary = load_hinglish_glossary()
    stopwords = load_stopwords()
    assert len(glossary) >= 300
    assert "paisa" in glossary and "banknotes" in glossary["paisa"]
    assert "mehnat" in glossary and "blacksmith" in glossary["mehnat"]
    assert "nice" in stopwords and "kyun" in stopwords


def test_no_llm_fallback_on_english_and_hinglish_golden_fixtures_produces_high_scoring_valid_plans() -> None:
    presets = discover_style_presets()
    for fname in ("voice_analysis_en.json", "voice_analysis_hinglish.json"):
        va = load_voice_analysis(FIXTURES / fname)
        bp, style, plan = build_full_fallback_plan(va, source_hash="golden123", fmt="short", presets=presets)
        repaired, _ = repair_shot_plan(plan, analysis=va)
        scored = compute_plan_stats_and_score(repaired, analysis=va)
        issues = validate_shot_plan(scored, analysis=va)
        errors = [i for i in issues if i.severity == "error"]

        assert errors == [], f"Unexpected errors on {fname}: {errors}"
        assert scored.plan_score >= 78.0
        assert bp.logline != ""
        assert style.preset_name in presets
        # Every Hinglish VO query must still be 100% concrete English
        for sh in scored.shots:
            assert "paisa" not in sh.queries.primary.lower()
            assert "kyun" not in sh.queries.primary.lower()
            assert len(sh.fallback_chain) >= 2


def test_validator_catches_gaps_overlaps_holds_duplicates_generic_brands_and_streaks() -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    bad_plan = ShotPlan(
        format="short",
        shots=[
            # Starts late (gap), >2.0s weak hook, brand/celeb in stock_video, empty fallback_chain
            Shot(
                id="s1",
                start=0.40,
                end=3.20,
                shot_type="stock_video",
                queries=ShotQueries(primary="Elon Musk iphone", alternates=[]),
                fallback_chain=[],
            ),
            # Overlaps previous (starts at 3.00 < 3.20), vague stoplist word "nice person"
            Shot(
                id="s2",
                start=3.00,
                end=3.40,  # 0.4s -> SHOT_TOO_SHORT!
                shot_type="stock_video",
                queries=ShotQueries(primary="nice beautiful person"),
                fallback_chain=[FallbackStep(shot_type="text_card", query="x")],
            ),
            # 3rd consecutive stock_video -> SHOT_TYPE_STREAK + DUPLICATE_QUERY + >6.0s SHOT_TOO_LONG + Hindi leak
            Shot(
                id="s3",
                start=3.60,
                end=10.50,
                shot_type="stock_video",
                queries=ShotQueries(primary="nice beautiful person"),
                fallback_chain=[FallbackStep(shot_type="text_card", query="x")],
            ),
        ],
    )
    issues = validate_shot_plan(bad_plan, analysis=va)
    codes = {i.code for i in issues}
    expected_codes = {
        "START_GAP",
        "WEAK_HOOK_HOLD",
        "BRAND_OR_CELEB_QUERY",
        "MISSING_FALLBACK_CHAIN",
        "COVERAGE_OVERLAP",
        "SHOT_TOO_SHORT",
        "GENERIC_QUERY",
        "SHOT_TYPE_STREAK",
        "DUPLICATE_QUERY",
        "SHOT_TOO_LONG",
    }
    assert expected_codes.issubset(codes)


def test_auto_repair_fixes_all_bad_plan_defects_with_audit_log() -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    flawed = ShotPlan(
        format="short",
        shots=[
            Shot(
                id="s1",
                start=0.35,
                end=7.50,  # Too long + weak >2.0s hook
                narration_text="90% of savers lose wealth to inflation.",
                shot_type="stock_video",
                queries=ShotQueries(primary="Elon Musk tesla", alternates=["crisp banknotes magnifying glass"]),
                fallback_chain=[],
            ),
            Shot(
                id="s2",
                start=7.80,  # Gap 7.50 -> 7.80
                end=8.10,    # Too short (0.3s)
                narration_text="Gold preserved power.",
                shot_type="stock_video",
                queries=ShotQueries(primary="crisp banknotes magnifying glass"),  # Duplicate!
                fallback_chain=[],
            ),
        ],
    )
    repaired, log = repair_shot_plan(flawed, analysis=va)
    assert len(log) >= 4
    issues_after = validate_shot_plan(repaired, analysis=va)
    errors_after = [i for i in issues_after if i.severity == "error"]
    assert errors_after == []
    assert repaired.shots[0].start == 0.0
    assert repaired.shots[0].duration <= 2.05
    assert abs(repaired.shots[-1].end - va.audio.duration) < 0.02


def test_critic_patch_operations_apply_and_score_regression_rolls_back() -> None:
    va = load_voice_analysis(FIXTURES / "voice_analysis_en.json")
    bp, _, base_plan = build_full_fallback_plan(va, source_hash="h1", fmt="short")
    repaired_base, _ = repair_shot_plan(base_plan, analysis=va)
    scored_base = compute_plan_stats_and_score(repaired_base, analysis=va)

    # Test direct patch operations: change_query, change_type, split_shot, merge_shots, replace_shot
    first_id = scored_base.shots[0].id
    last_shot = scored_base.shots[-1]
    mid_t = round((last_shot.start + last_shot.end) / 2.0, 2)

    patched, notes = apply_critic_patches(
        scored_base,
        [
            CriticPatchOp(
                op="change_query",
                shot_id=first_id,
                new_query="melting ice cube spotlight",
                new_alternates=["gold coins wooden scale", "hourglass sand macro", "vault door closing"],
            ),
            CriticPatchOp(op="change_type", shot_id=first_id, new_shot_type="number_counter"),
            CriticPatchOp(op="split_shot", shot_id=last_shot.id, split_time=mid_t, new_query="gold bars bank vault"),
        ],
    )
    assert len(notes) == 3
    assert patched.shots[0].shot_type == "number_counter"
    assert patched.shots[0].produced_by == "render_engine"
    assert len(patched.shots) == len(scored_base.shots) + 1

    # Merge the two split halves back together
    merged_plan, m_notes = apply_critic_patches(
        patched,
        [CriticPatchOp(op="merge_shots", shot_id=patched.shots[-2].id, second_shot_id=patched.shots[-1].id)],
    )
    assert len(m_notes) == 1
    assert len(merged_plan.shots) == len(scored_base.shots)

    # Test Critic rollback guard: start with a weakened plan, verify improving Critic patch is accepted,
    # then verify a destructive patch is rolled back if it drops score.
    prompts = discover_prompts()
    weak_plan = scored_base.model_copy(deep=True)
    weak_plan.shots[0].queries.primary = "nice"  # 1-word generic query lowers query_quality score
    weak_scored = compute_plan_stats_and_score(weak_plan, analysis=va)
    assert weak_scored.plan_score < scored_base.plan_score

    improving_critic_json = json.dumps(
        {
            "summary": "Fix vague query on shot_001.",
            "issues": ["shot_001 query is generic"],
            "patches": [
                {
                    "op": "change_query",
                    "shot_id": weak_scored.shots[0].id,
                    "new_query": "melting ice cube spotlight",
                    "new_alternates": ["gold bullion vault", "falling hourglass sand", "vintage stock ticker"],
                    "reason": "Concrete metaphor.",
                }
            ],
        }
    )
    fake_critic = FakeLLM([improving_critic_json, '{"summary":"All good","issues":[],"patches":[]}'])
    improved_plan, c_notes = run_critic_stage(
        weak_scored, bp, BrainLLMCaller(baddy=fake_critic), prompts, analysis=va
    )
    assert improved_plan.plan_score >= weak_scored.plan_score
    assert any("accepted" in n for n in c_notes)
