"""Stage 2: Per-section visual treatment & pacing strategy planner."""

from __future__ import annotations

import json

from daddykaido.brain.fallback import build_strategy_fallback
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import StageFailure, StoryBlueprint, VideoFormat, VisualStrategyPlan
from daddykaido.brain.prompts import PromptTemplate
from daddykaido.brain.style.bible import ExtendedStyleBible


def run_strategy_stage(
    blueprint: StoryBlueprint,
    style: ExtendedStyleBible,
    llm_caller: BrainLLMCaller,
    prompts: dict[str, PromptTemplate],
    fmt: VideoFormat = "short",
) -> tuple[VisualStrategyPlan, list[str]]:
    """Plan visual approach, pacing target, and preferred shot types for every section."""
    warnings: list[str] = []
    tmpl = prompts.get("strategy_v1")

    if llm_caller.offline or tmpl is None or not llm_caller.budget.can_spend(2):
        return build_strategy_fallback(blueprint, fmt=fmt), warnings

    bp_compact = json.dumps(
        {
            "logline": blueprint.logline,
            "niche": blueprint.niche,
            "tone": blueprint.tone,
            "hook_analysis": blueprint.hook_analysis,
            "claims_needing_visual_proof": blueprint.claims_needing_visual_proof[:6],
        },
        ensure_ascii=False,
    )
    sections_compact = json.dumps([s.model_dump(mode="json") for s in blueprint.sections], ensure_ascii=False)

    res = llm_caller.call_stage(
        stage="strategy",
        template=tmpl,
        variables={
            "format": fmt,
            "style_preset": style.preset_name,
            "blueprint_json": bp_compact,
            "sections_json": sections_compact,
        },
        output_model=VisualStrategyPlan,
        niche=blueprint.niche,
        temperature=0.25,
        max_tokens=1100,
        max_repairs=1,
    )
    if isinstance(res, StageFailure) or not res.strategies:
        warnings.append("Strategy stage fell back to deterministic section pacing rules.")
        return build_strategy_fallback(blueprint, fmt=fmt), warnings
    return res, warnings
