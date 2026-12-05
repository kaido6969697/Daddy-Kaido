"""Stage 4: Senior-editor Critic review & score-guarded patch loop (prefers distinct provider, rolls back regressions)."""

from __future__ import annotations

import json
from typing import Any

from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import (
    CriticPatchOp,
    CriticReport,
    Shot,
    ShotPlan,
    StageFailure,
    StoryBlueprint,
    infer_produced_by,
)
from daddykaido.brain.prompts import PromptTemplate
from daddykaido.brain.repair import repair_shot_plan
from daddykaido.brain.score import compute_plan_stats_and_score
from daddykaido.brain.validate import validate_shot_plan
from daddykaido.hear.models import VoiceAnalysis


def apply_critic_patches(plan: ShotPlan, patches: list[CriticPatchOp]) -> tuple[ShotPlan, list[str]]:
    """Apply structured CriticPatchOps (`replace_shot`, `split_shot`, `merge_shots`, `change_query`, `change_type`) safely."""
    updated = plan.model_copy(deep=True)
    applied_notes: list[str] = []

    for patch in patches:
        shots = updated.shots
        idx = next((i for i, s in enumerate(shots) if s.id == patch.shot_id), -1)
        if idx == -1:
            continue
        target = shots[idx]

        if patch.op == "change_query" and patch.new_query.strip():
            target.queries.primary = patch.new_query.strip()
            if patch.new_alternates:
                target.queries.alternates = [a.strip() for a in patch.new_alternates if a.strip()][:3]
            if patch.visual_intent:
                target.visual_intent = patch.visual_intent
            applied_notes.append(f"Critic changed query on '{target.id}' -> '{target.queries.primary}'.")

        elif patch.op == "change_type" and patch.new_shot_type is not None:
            target.shot_type = patch.new_shot_type
            target.produced_by = infer_produced_by(patch.new_shot_type)
            applied_notes.append(f"Critic changed shot_type on '{target.id}' -> '{patch.new_shot_type}'.")

        elif patch.op == "replace_shot":
            if patch.new_query.strip():
                target.queries.primary = patch.new_query.strip()
            if patch.new_alternates:
                target.queries.alternates = [a.strip() for a in patch.new_alternates if a.strip()][:3]
            if patch.new_shot_type is not None:
                target.shot_type = patch.new_shot_type
                target.produced_by = infer_produced_by(patch.new_shot_type)
            if patch.visual_intent:
                target.visual_intent = patch.visual_intent
            if patch.camera_motion is not None:
                target.camera_motion = patch.camera_motion
            applied_notes.append(f"Critic replaced shot '{target.id}'.")

        elif patch.op == "split_shot":
            mid = patch.split_time if patch.split_time is not None else round((target.start + target.end) / 2.0, 4)
            if (target.start + 0.6) <= mid <= (target.end - 0.6):
                right: Shot = target.model_copy(deep=True)
                orig_end = target.end
                target.end = mid
                target.duration = round(target.end - target.start, 4)
                right.id = f"{target.id}_b"
                right.start = mid
                right.end = orig_end
                right.duration = round(right.end - right.start, 4)
                if patch.new_query.strip():
                    right.queries.primary = patch.new_query.strip()
                if patch.new_shot_type is not None:
                    right.shot_type = patch.new_shot_type
                    right.produced_by = infer_produced_by(patch.new_shot_type)
                shots.insert(idx + 1, right)
                applied_notes.append(f"Critic split '{target.id}' at {mid:.2f}s.")

        elif patch.op == "merge_shots":
            sec_idx = (
                next((i for i, s in enumerate(shots) if s.id == patch.second_shot_id), -1)
                if patch.second_shot_id
                else (idx + 1 if idx + 1 < len(shots) else -1)
            )
            if sec_idx == idx + 1:
                nxt = shots[sec_idx]
                target.end = nxt.end
                target.duration = round(target.end - target.start, 4)
                target.narration_text = f"{target.narration_text} {nxt.narration_text}".strip()
                shots.pop(sec_idx)
                applied_notes.append(f"Critic merged '{target.id}' and '{nxt.id}'.")

    return updated, applied_notes


def _prefer_alternate_provider_order(baddy: Any, used_providers: list[str]) -> tuple[list[str] | None, Any]:
    """Temporarily rotate Baddy's priority_order so Critic prefers a fresh provider when multiple are configured."""
    cfg = getattr(baddy, "config", None)
    baddy_cfg = getattr(cfg, "baddy", None) if cfg is not None else None
    if baddy_cfg is None or not used_providers:
        return None, None
    orig_order = list(baddy_cfg.priority_order)
    fresh = [p for p in orig_order if p not in used_providers]
    used = [p for p in orig_order if p in used_providers]
    if fresh:
        baddy_cfg.priority_order = fresh + used
    return orig_order, baddy_cfg


def _compact_plan_for_critic(plan: ShotPlan) -> str:
    rows = [
        {
            "id": s.id,
            "t": f"{s.start:.2f}-{s.end:.2f}",
            "type": s.shot_type,
            "motion": s.camera_motion,
            "query": s.queries.primary,
            "vo": s.narration_text[:70],
        }
        for s in plan.shots[:45]
    ]
    return json.dumps(rows, ensure_ascii=False)


def run_critic_stage(
    plan: ShotPlan,
    blueprint: StoryBlueprint,
    llm_caller: BrainLLMCaller,
    prompts: dict[str, PromptTemplate],
    analysis: VoiceAnalysis | None = None,
    max_rounds: int = 2,
) -> tuple[ShotPlan, list[str]]:
    """Run up to 2 rounds of senior-editor Critic review, rolling back any round that lowers `plan_score`."""
    current = compute_plan_stats_and_score(plan, analysis=analysis)
    notes: list[str] = []

    primary_tmpl = prompts.get("critic_v1")
    fb_tmpl = prompts.get("critic_fallback_v1")
    if llm_caller.offline or primary_tmpl is None or not llm_caller.budget.can_spend(1):
        return current, notes

    orig_order, baddy_cfg = _prefer_alternate_provider_order(llm_caller.baddy, llm_caller.used_providers)
    try:
        for rnd in range(max_rounds):
            if not llm_caller.budget.can_spend(1):
                break
            issues = validate_shot_plan(current, analysis=analysis)
            warn_text = "; ".join(f"{i.code}({i.shot_id}): {i.message}" for i in issues[:12]) or "none"

            rep = llm_caller.call_stage(
                stage=f"critic_r{rnd + 1}",
                template=primary_tmpl,
                variables={
                    "logline": blueprint.logline,
                    "validation_warnings": warn_text,
                    "shot_plan_compact": _compact_plan_for_critic(current),
                },
                output_model=CriticReport,
                fallback_template=fb_tmpl,
                niche=blueprint.niche,
                temperature=0.25,
                max_tokens=1400,
                max_repairs=1,
            )
            if isinstance(rep, StageFailure) or not rep.patches:
                if not isinstance(rep, StageFailure) and rep.summary:
                    notes.append(f"Critic round {rnd + 1}: {rep.summary} (no patches needed).")
                break

            patched, patch_log = apply_critic_patches(current, rep.patches)
            if not patch_log:
                break
            repaired_cand, _ = repair_shot_plan(patched, analysis=analysis)
            scored_cand = compute_plan_stats_and_score(repaired_cand, analysis=analysis)

            if scored_cand.plan_score + 1e-6 < current.plan_score:
                notes.append(
                    f"Critic round {rnd + 1} rolled back (score {scored_cand.plan_score:.2f} < baseline {current.plan_score:.2f})."
                )
                break

            notes.extend(patch_log)
            notes.append(f"Critic round {rnd + 1} accepted ({current.plan_score:.2f} -> {scored_cand.plan_score:.2f}).")
            current = scored_cand
    finally:
        if orig_order is not None and baddy_cfg is not None:
            baddy_cfg.priority_order = orig_order

    return current, notes
