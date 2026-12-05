"""Tests for Phase-3 Part 1: jsonfix, BrainLLMCaller repair/fallback/cache/redaction, prompts, and budget."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from daddykaido.brain.budget import CallBudgetTracker, estimate_brain_budget
from daddykaido.brain.jsonfix import (
    balance_truncated_brackets,
    extract_json_payload,
    find_outer_json_span,
    strip_json_comments,
    strip_markdown_fences,
)
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import StageFailure, StoryBlueprint
from daddykaido.brain.prompts import discover_prompts, render_prompt
from daddykaido.errors import AllProvidersFailed, ValidationError
from daddykaido.llm.adapters import LLMRequest, LLMResponse
from daddykaido.logging_setup import SecretRedactor
from daddykaido.storage.cache import ContentCache
from daddykaido.storage.db import StorageDB


class FakeLLM:
    """Programmable Baddy test double returning scripted outputs or raising provider failures."""

    def __init__(self, steps: list[Any], provider: str = "groq") -> None:
        self.steps = list(steps)
        self.provider = provider
        self.calls: list[LLMRequest] = []

    async def ask(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        if not self.steps:
            raise AllProvidersFailed("FakeLLM ran out of scripted steps.")
        nxt = self.steps.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        if isinstance(nxt, tuple):
            text, prov = nxt
            return LLMResponse(text=text, provider=prov, model="fake-model", latency_ms=12.0)
        return LLMResponse(text=str(nxt), provider=self.provider, model="fake-model", latency_ms=12.0)


def test_jsonfix_strips_fences_comments_and_surrounding_prose() -> None:
    messy = """Sure! Here is your JSON:
```json
{
  // comment line
  "schema_version": "1.0",
  "logline": "Inflation erodes cash", /* inline comment */
  "items": [1, 2, 3,],
}
```
Let me know if you want changes!"""
    parsed = extract_json_payload(messy)
    assert parsed["logline"] == "Inflation erodes cash"
    assert parsed["items"] == [1, 2, 3]


def test_jsonfix_handles_single_quotes_and_python_booleans() -> None:
    single_q = "{'logline': 'Mindset shift', 'active': True, 'extra': None}"
    parsed = extract_json_payload(single_q)
    assert parsed == {"logline": "Mindset shift", "active": True, "extra": None}


def test_jsonfix_repairs_truncated_brackets_and_dangling_keys() -> None:
    truncated = '{"logline": "Cut off mid object", "sections": [{"id": "s1", "start": 0.0, "end": 3.0}], "dangling_key"'
    repaired_str = balance_truncated_brackets(truncated)
    parsed = json.loads(repaired_str)
    assert parsed["logline"] == "Cut off mid object"
    assert len(parsed["sections"]) == 1


def test_jsonfix_raises_validation_error_on_total_refusal() -> None:
    with pytest.raises(ValidationError):
        extract_json_payload("I apologize, as an AI language model I cannot help with that request.")


def test_strip_helpers_preserve_urls_inside_strings() -> None:
    raw = '{"url": "https://example.com//path", "ok": true} // trailing comment'
    no_comments = strip_json_comments(raw)
    assert "https://example.com//path" in no_comments
    assert "trailing comment" not in no_comments
    assert find_outer_json_span(f"prefix {no_comments} suffix").startswith("{")
    assert strip_markdown_fences("```json\n{\"a\":1}\n```") == '{"a":1}'


def test_all_builtin_prompts_load_and_have_required_sections_and_hinglish_examples() -> None:
    prompts = discover_prompts()
    expected = {
        "understand_v1",
        "understand_fallback_v1",
        "style_select_v1",
        "strategy_v1",
        "shots_batch_v1",
        "shots_batch_fallback_v1",
        "critic_v1",
        "critic_fallback_v1",
    }
    assert expected.issubset(set(prompts.keys()))
    for p in prompts.values():
        assert "hinglish" in p.body.lower()


def test_prompt_rendering_trims_huge_inputs_to_budget_and_handles_braces_safely() -> None:
    prompts = discover_prompts()
    tmpl = prompts["understand_v1"]
    huge_md = "A" * 25000 + ' {"literal_json_braces": true}'
    sys_msg, usr_msg = render_prompt(
        tmpl,
        {"analysis_md": huge_md, "niche": "finance", "format": "short", "user_brief": "Keep {braces} safe"},
        niche="finance",
    )
    assert "JSON ONLY" in sys_msg
    assert len(usr_msg) < len(huge_md)
    assert "[trimmed for context budget]" in usr_msg
    assert "EDITORIAL SKILLS" in usr_msg


def test_llm_caller_repairs_wrong_schema_on_second_attempt_and_caches(tmp_path: Path) -> None:
    prompts = discover_prompts()
    bad_schema_json = '{"logline": "Missing wrong enum", "key_entities": [{"name": "Bob", "kind": "INVALID_ENUM"}]}'
    good_json = json.dumps({"schema_version": "1.0", "logline": "Repaired blueprint!", "niche": "finance"})

    fake = FakeLLM([bad_schema_json, good_json])
    cache = ContentCache(tmp_path / "cache", db=StorageDB(tmp_path / "dk.sqlite3"))
    budget = CallBudgetTracker()
    caller = BrainLLMCaller(baddy=fake, cache=cache, budget=budget, debug_dir=tmp_path / "dbg")

    res = caller.call_stage(
        stage="understand",
        template=prompts["understand_v1"],
        variables={"analysis_md": "90% of savers lose money.", "niche": "finance", "format": "short", "user_brief": ""},
        output_model=StoryBlueprint,
    )
    assert isinstance(res, StoryBlueprint)
    assert res.logline == "Repaired blueprint!"
    assert budget.calls_used == 2
    assert "validation" in fake.calls[1].messages[-1]["content"].lower()

    # Second identical call hits SQLite cache with 0 network calls
    res_cached = caller.call_stage(
        stage="understand",
        template=prompts["understand_v1"],
        variables={"analysis_md": "90% of savers lose money.", "niche": "finance", "format": "short", "user_brief": ""},
        output_model=StoryBlueprint,
    )
    assert isinstance(res_cached, StoryBlueprint)
    assert budget.calls_used == 2
    assert budget.cache_hits == 1


def test_llm_caller_falls_back_to_simpler_prompt_after_refusals(tmp_path: Path) -> None:
    prompts = discover_prompts()
    good_fb = json.dumps({"schema_version": "1.0", "logline": "Recovered via simpler fallback prompt"})
    # Primary + 2 repairs all refuse -> 4th call uses understand_fallback_v1 and succeeds
    fake = FakeLLM(["Sorry I refuse.", "Still refusing.", "Cannot output JSON.", (good_fb, "cerebras")])
    caller = BrainLLMCaller(baddy=fake, debug_dir=tmp_path / "dbg")

    res = caller.call_stage(
        stage="understand",
        template=prompts["understand_v1"],
        fallback_template=prompts["understand_fallback_v1"],
        variables={"analysis_md": "Test VO", "niche": "tech", "format": "short", "user_brief": ""},
        output_model=StoryBlueprint,
        max_repairs=2,
    )
    assert isinstance(res, StoryBlueprint)
    assert res.logline == "Recovered via simpler fallback prompt"
    assert caller.used_providers == ["groq", "cerebras"]


def test_llm_caller_returns_typed_stage_failure_when_all_attempts_fail_and_scrubs_secrets(tmp_path: Path) -> None:
    prompts = discover_prompts()
    secret_tok = "gsk_SuperSecretLeakToken123456789"
    fake = FakeLLM([f"Refusal leaking {secret_tok}", "Bad output 2"])
    redactor = SecretRedactor(known_secrets=[secret_tok])
    dbg_dir = tmp_path / "dbg_sec"
    caller = BrainLLMCaller(baddy=fake, debug_dir=dbg_dir, redactor=redactor)

    res = caller.call_stage(
        stage="understand",
        template=prompts["understand_v1"],
        variables={"analysis_md": f"Brief with {secret_tok}", "niche": "tech", "format": "short", "user_brief": ""},
        output_model=StoryBlueprint,
        max_repairs=1,
    )
    assert isinstance(res, StageFailure)
    assert secret_tok not in res.raw_excerpt
    for saved_file in dbg_dir.glob("*.json"):
        assert secret_tok not in saved_file.read_text(encoding="utf-8")


def test_budget_estimator_5min_vo_stays_in_15_to_30_calls_and_scales_on_tight_max_calls() -> None:
    # 5-minute VO (~96 beats, 8 sections) -> should estimate 15..30 calls via 6-beat batching
    est_5min = estimate_brain_budget(voiceover_duration_s=300.0, beat_count=96, section_count=8, analysis_md_chars=5500)
    assert 15 <= est_5min.estimated_total_calls <= 30

    est_tight = estimate_brain_budget(
        voiceover_duration_s=300.0, beat_count=96, section_count=8, analysis_md_chars=5500, max_calls=8
    )
    assert est_tight.degraded_batching is True
    assert est_tight.beats_per_batch > 6

    tracker = CallBudgetTracker(max_calls=4)
    assert tracker.choose_beats_per_batch(remaining_beats=24, reserve_for_critic=1) >= 8
