"""Phase 3 'Dimaag' (Brain) package exports."""

from daddykaido.brain.budget import BudgetEstimateModel, CallBudgetTracker, estimate_brain_budget
from daddykaido.brain.fallback import build_blueprint_fallback, build_full_fallback_plan
from daddykaido.brain.jsonfix import extract_json_payload
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import (
    CriticPatchOp,
    CriticReport,
    PlanValidationIssue,
    ScoreBreakdown,
    Shot,
    ShotPlan,
    StageFailure,
    StoryBlueprint,
)
from daddykaido.brain.plan_io import (
    format_shot_plan_markdown,
    load_shot_plan,
    load_story_blueprint,
    load_style_bible_json,
    run_brain_pipeline,
    save_brain_artifacts,
)
from daddykaido.brain.prompts import PromptTemplate, discover_prompts, load_prompt_file, render_prompt
from daddykaido.brain.repair import repair_shot_plan
from daddykaido.brain.score import compute_plan_stats_and_score
from daddykaido.brain.validate import validate_shot_plan
from daddykaido.brain.apply import ApplyShotPlanArgs, ApplyShotPlanCommand

__all__ = [
    "ApplyShotPlanArgs",
    "ApplyShotPlanCommand",
    "BrainLLMCaller",
    "BudgetEstimateModel",
    "CallBudgetTracker",
    "CriticPatchOp",
    "CriticReport",
    "PlanValidationIssue",
    "PromptTemplate",
    "ScoreBreakdown",
    "Shot",
    "ShotPlan",
    "StageFailure",
    "StoryBlueprint",
    "build_blueprint_fallback",
    "build_full_fallback_plan",
    "compute_plan_stats_and_score",
    "discover_prompts",
    "estimate_brain_budget",
    "extract_json_payload",
    "format_shot_plan_markdown",
    "load_prompt_file",
    "load_shot_plan",
    "load_story_blueprint",
    "load_style_bible_json",
    "render_prompt",
    "repair_shot_plan",
    "run_brain_pipeline",
    "save_brain_artifacts",
    "validate_shot_plan",
]
