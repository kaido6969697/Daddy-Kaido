"""Controlled A/B Variant Generator (hook/pace/style/music recipes, deterministic + optional LLM planner)."""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.brain.prompts import discover_prompts, render_prompt
from daddykaido.config import AppConfig, load_config
from daddykaido.project.models import Project
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.fix.vocabulary import validate_fix_action
from daddykaido.qa.inspect.report import run_deterministic_inspection
from daddykaido.qa.models import FixAction, QA_SCHEMA_VERSION
from daddykaido.qa.score import compute_video_score
from daddykaido.qa.vision.judge import invoke_vision_json_with_repair
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.plan import build_render_plan
from daddykaido.storage.db import StorageDB

VariantAxis = Literal["hook", "pace", "style", "music"]
_VARIANT_RECIPES: dict[str, list[dict[str, Any]]] = {
    "hook": [
        {"action": "change_camera_motion", "target": "__first__", "params": {"motion": "push_in"}, "rationale": "Hook variant A: push_in on opening shot.", "expected_gain": 5.0, "cost_tier": "rerender"},
        {"action": "change_camera_motion", "target": "__first__", "params": {"motion": "pan_right"}, "rationale": "Hook variant B: lateral motion contrast.", "expected_gain": 5.0, "cost_tier": "rerender"},
    ],
    "pace": [
        {"action": "adjust_shot_duration", "target": "__first__", "params": {"delta_seconds": -0.6}, "rationale": "Faster hook cut.", "expected_gain": 4.5, "cost_tier": "rerender"},
        {"action": "adjust_shot_duration", "target": "__first__", "params": {"delta_seconds": 0.6}, "rationale": "Extended hook linger.", "expected_gain": 4.5, "cost_tier": "rerender"},
    ],
    "style": [
        {"action": "change_caption_style", "target": "global", "params": {"style_id": "highlight_box"}, "rationale": "Opaque pill style.", "expected_gain": 4.0, "cost_tier": "rerender"},
        {"action": "change_caption_style", "target": "global", "params": {"style_id": "minimal"}, "rationale": "Minimal caption style.", "expected_gain": 4.0, "cost_tier": "rerender"},
    ],
    "music": [
        {"action": "adjust_music_gain", "target": "global", "params": {"delta_db": -6.0}, "rationale": "Quieter bed for voice clarity.", "expected_gain": 5.0, "cost_tier": "rerender"},
        {"action": "adjust_music_gain", "target": "global", "params": {"delta_db": 3.0}, "rationale": "Louder bed for energy.", "expected_gain": 4.5, "cost_tier": "rerender"},
    ],
}


class VariantSpec(BaseModel):
    """Single A/B variant definition with ordered fix recipe."""

    id: str = Field(default_factory=lambda: f"var_{uuid.uuid4().hex[:6]}")
    axis: VariantAxis
    label: str = ""
    fixes: list[FixAction] = Field(default_factory=list)


class VariantScore(BaseModel):
    """Rendered & scored outcome for one variant."""

    variant_id: str
    axis: str
    label: str
    score: float = 0.0
    video_path: str = ""
    fixes_applied: int = 0


class VariantComparisonReport(BaseModel):
    """Ranked A/B comparison report plus recommendation."""

    schema_version: str = QA_SCHEMA_VERSION
    project_id: str
    baseline_score: float = 0.0
    variants: list[VariantScore] = Field(default_factory=list)
    winner: VariantSpec | None = None
    ranking: list[str] = Field(default_factory=list)


class _VariantLLMOutput(BaseModel):
    variants: list[dict[str, Any]] = Field(default_factory=list)


def _resolve_target_placeholder(fx: FixAction, project: Project) -> FixAction:
    if fx.target == "__first__":
        v_tracks = [t for t in project.tracks if t.kind == "video" and t.clips]
        if v_tracks and v_tracks[0].clips:
            first_clip = v_tracks[0].clips[0]
            sid = (project.assets.get(first_clip.asset_id).shot_id if first_clip.asset_id in project.assets else None) or first_clip.id
            fx.target = sid
        else:
            fx.target = "global"
    return fx


def _deterministic_variant_specs(axes: list[VariantAxis], project: Project) -> list[VariantSpec]:
    specs: list[VariantSpec] = []
    for axis in axes:
        for idx, raw in enumerate(_VARIANT_RECIPES.get(axis, []), start=1):
            try:
                fx = _resolve_target_placeholder(validate_fix_action(dict(raw)), project)
                specs.append(VariantSpec(axis=axis, label=f"{axis}_{idx}", fixes=[fx]))
            except Exception:
                continue
    return specs


def plan_variants(
    axes: list[VariantAxis],
    project: Project,
    *,
    baddy: AskEngineProtocol | None = None,
    config: AppConfig | None = None,
    budget: QABudgetTracker | None = None,
    only_local: bool = False,
) -> list[VariantSpec]:
    """Plan variant specs (deterministic recipes first, LLM `qa_variant_planner` refines when budget allows)."""
    specs = _deterministic_variant_specs(axes, project)
    if baddy is None or budget is not None and not budget.can_call(calls=1, images=0):
        return specs
    cfg = config or load_config()
    try:
        tmpl = discover_prompts(user_dir=cfg.user_prompts_dir)["qa_variant_planner"]
        sys_msg, usr_msg = render_prompt(tmpl, {"axes_json": json.dumps(axes), "shot_count": str(len([t for t in project.tracks if t.kind == "video" for _ in t.clips]))})
        out, _, _, _ = invoke_vision_json_with_repair(
            baddy, system_msg=sys_msg, user_msg=usr_msg, images=[], output_model=_VariantLLMOutput,
            budget=budget, only_local=only_local or bool(cfg.baddy.privacy_mode),
        )
        llm_specs: list[VariantSpec] = []
        for raw_var in out.variants:
            axis = str(raw_var.get("axis", "hook"))
            if axis not in ("hook", "pace", "style", "music"):
                continue
            fixes: list[FixAction] = []
            for raw_fx in raw_var.get("fixes") or []:
                try:
                    fixes.append(_resolve_target_placeholder(validate_fix_action(raw_fx), project))
                except Exception:
                    continue
            if fixes:
                llm_specs.append(VariantSpec(axis=axis, label=str(raw_var.get("label", axis)), fixes=fixes))
        if llm_specs:
            return llm_specs
    except Exception:
        pass
    return specs


def run_variant_render_and_score(
    spec: VariantSpec,
    base_project: Project,
    *,
    config: AppConfig | None = None,
    db: StorageDB | None = None,
    work_dir: Path | None = None,
) -> VariantScore:
    """Apply `spec.fixes` onto a project copy, render draft, and return its VideoScore (no LLM needed)."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace() if work_dir is None else work_dir
    proj_copy = Project.model_validate(copy.deepcopy(base_project.model_dump(mode="json")))
    for fx in spec.fixes:
        try:
            from daddykaido.qa.fix.executor import apply_single_fix_action
            apply_single_fix_action(fx, proj_copy, config=cfg, db=db)
        except Exception:
            continue
    caps = detect_render_capabilities()
    plan = build_render_plan(proj_copy, cfg, caps, draft=True)
    video_path: Path | None = None
    try:
        from daddykaido.render.engine import render_project_to_mp4
        out = render_project_to_mp4(proj_copy, cfg, output_mp4=ws / f"{spec.id}_draft.mp4", draft=True, enforce_qc=False, generate_artifacts=False)
        video_path = out.final_mp4
    except Exception:
        pass
    inspection, _, _ = run_deterministic_inspection(proj_copy, video_path=video_path, plan=plan, config=cfg)
    vscore = compute_video_score(plan, inspection, weights=cfg.qa.weights)
    return VariantScore(variant_id=spec.id, axis=spec.axis, label=spec.label, score=vscore.total, video_path=str(video_path) if video_path else "", fixes_applied=len(spec.fixes))


def plan_and_run_variants(
    axes: list[VariantAxis],
    project: Project,
    *,
    config: AppConfig | None = None,
    db: StorageDB | None = None,
    baddy: AskEngineProtocol | None = None,
    budget: QABudgetTracker | None = None,
    work_dir: Path | None = None,
    only_local: bool = False,
) -> VariantComparisonReport:
    """Full A/B pipeline: plan variant recipes, render each draft, score deterministically, and rank."""
    cfg = config or load_config()
    store_db = db or StorageDB(cfg.resolved_sqlite_path())
    specs = plan_variants(axes, project, baddy=baddy, config=cfg, budget=budget, only_local=only_local)
    caps = detect_render_capabilities()
    baseline_plan = build_render_plan(project, cfg, caps, draft=True)
    baseline_inspection, _, _ = run_deterministic_inspection(project, plan=baseline_plan, config=cfg)
    baseline_score = compute_video_score(baseline_plan, baseline_inspection, weights=cfg.qa.weights).total

    scored: list[VariantScore] = []
    for sp in specs:
        v_dir = (work_dir or cfg.ensure_workspace().cache / "variants" / project.id / sp.id)
        v_dir.mkdir(parents=True, exist_ok=True)
        try:
            scored.append(run_variant_render_and_score(sp, project, config=cfg, db=store_db, work_dir=v_dir))
        except Exception:
            scored.append(VariantScore(variant_id=sp.id, axis=sp.axis, label=sp.label, score=0.0))

    scored.sort(key=lambda v: v.score, reverse=True)
    winner_spec = None
    if scored:
        top_id = scored[0].variant_id
        winner_spec = next((s for s in specs if s.id == top_id), specs[0] if specs else None)

    report = VariantComparisonReport(
        project_id=project.id, baseline_score=baseline_score, variants=scored,
        winner=winner_spec, ranking=[v.variant_id for v in scored],
    )
    # Persist report
    out_dir = work_dir or cfg.ensure_workspace().cache / "variants" / project.id if work_dir else cfg.ensure_workspace() / "variants" / project.id
    try:
        out_dir = Path(out_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "variant_report.json").write_text(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return report
