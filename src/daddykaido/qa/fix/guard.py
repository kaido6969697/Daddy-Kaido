"""Safety guards enforcing LockSet, <=25% shot-change cap per iteration, budget, and Phase 3/5 timeline validity."""

from __future__ import annotations

import math
from typing import Any

from daddykaido.errors import ValidationError
from daddykaido.project.models import Project
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.config_models import QAConfig
from daddykaido.qa.fix.vocabulary import SHOT_SCOPED_ACTIONS, validate_fix_action
from daddykaido.qa.locks import LockSet
from daddykaido.qa.models import FixAction
from daddykaido.render.plan import RenderPlan


def filter_fixes_with_guards(
    fixes: list[FixAction],
    project: Project,
    plan: RenderPlan,
    locks: LockSet,
    qa_cfg: QAConfig,
    budget: QABudgetTracker | None = None,
) -> tuple[list[FixAction], list[dict[str, Any]]]:
    """Filter `fixes` through lock, 25%-shot-cap, budget, and Phase 3/5 structural invariants, logging every rejection."""
    approved: list[FixAction] = []
    rejected: list[dict[str, Any]] = []

    valid_shots = {s.shot_id: s for s in plan.segments}
    total_shots = max(1, len(plan.segments))
    max_changed_shots = max(1, math.floor(total_shots * qa_cfg.max_changed_fraction)) if total_shots >= 4 else 1
    touched_shots: set[str] = set()

    for raw_fx in fixes:
        try:
            fx = validate_fix_action(raw_fx)
        except ValidationError as exc:
            rejected.append({"fix": raw_fx.model_dump(mode="json") if isinstance(raw_fx, FixAction) else raw_fx, "reason": exc.message})
            continue

        if budget is not None and budget.time_exhausted():
            rejected.append({"fix": fx.model_dump(mode="json"), "reason": "Wall-clock budget exhausted."})
            continue

        # 1) Global style / caption lock checks
        if fx.action in ("change_caption_style", "move_caption") and (locks.caption_style_locked or locks.style_locked):
            rejected.append({"fix": fx.model_dump(mode="json"), "reason": "Caption style is locked in locks.json."})
            continue
        if fx.action == "adjust_grade" and locks.style_locked:
            rejected.append({"fix": fx.model_dump(mode="json"), "reason": "Global StyleBible is locked in locks.json."})
            continue

        # 2) Shot-scoped lock, existence, asset-lock & 25% cap checks
        if fx.action in SHOT_SCOPED_ACTIONS:
            sid = fx.target
            if sid not in valid_shots:
                rejected.append({"fix": fx.model_dump(mode="json"), "reason": f"Target shot '{sid}' does not exist in RenderPlan."})
                continue
            seg = valid_shots[sid]
            if locks.is_shot_locked(sid):
                rejected.append({"fix": fx.model_dump(mode="json"), "reason": f"Shot '{sid}' is locked."})
                continue
            if locks.is_asset_locked(seg.asset_id):
                rejected.append({"fix": fx.model_dump(mode="json"), "reason": f"Asset '{seg.asset_id}' on shot '{sid}' is locked."})
                continue

            if fx.action == "merge_shots":
                other_sid = str(fx.params.get("with_shot_id", ""))
                if other_sid not in valid_shots or locks.is_shot_locked(other_sid):
                    rejected.append({"fix": fx.model_dump(mode="json"), "reason": f"Merge partner '{other_sid}' missing or locked."})
                    continue

            # Phase 3 / Phase 5 duration rules: split_shot requires >= 1.6s so halves stay >= 0.8s
            if fx.action == "split_shot" and seg.timeline_duration < 1.6:
                rejected.append({"fix": fx.model_dump(mode="json"), "reason": f"Cannot split '{sid}' ({seg.timeline_duration:.2f}s < 1.6s minimum)."})
                continue
            if fx.action == "adjust_shot_duration":
                new_d = seg.timeline_duration + float(fx.params.get("delta_seconds", 0.0))
                if new_d < 0.6 or new_d > 12.0:
                    rejected.append({"fix": fx.model_dump(mode="json"), "reason": f"Adjusted duration {new_d:.2f}s violates [0.6s, 12.0s] bounds."})
                    continue

            new_touched = set(touched_shots) | {sid}
            if fx.action == "merge_shots":
                new_touched.add(str(fx.params.get("with_shot_id", "")))
            if len(new_touched) > max_changed_shots:
                rejected.append(
                    {
                        "fix": fx.model_dump(mode="json"),
                        "reason": f"Per-iteration shot change cap reached ({max_changed_shots}/{total_shots} shots = {qa_cfg.max_changed_fraction:.0%}).",
                    }
                )
                continue
            touched_shots = new_touched

        approved.append(fx)

    _ = project
    return approved, rejected
