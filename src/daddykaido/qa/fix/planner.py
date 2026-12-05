"""Deterministic-first + LLM-assisted QA Fix Planner (closed vocabulary validated, prioritized by gain/cost)."""

from __future__ import annotations

import json
import math
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.brain.prompts import discover_prompts, render_prompt
from daddykaido.config import AppConfig, load_config
from daddykaido.errors import ValidationError
from daddykaido.project.models import Project
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.fix.vocabulary import validate_fix_action
from daddykaido.qa.locks import LockSet
from daddykaido.qa.models import FixAction, Issue, ShotVerdict, sanitize_untrusted_text
from daddykaido.qa.vision.judge import invoke_vision_json_with_repair
from daddykaido.render.captions.layout import compute_safe_margins_px
from daddykaido.render.plan import RenderPlan
from daddykaido.storage.db import StorageDB

_COST_PENALTY = {"free": 0.0, "rerender": 0.6, "rehunt": 1.6}


class FixPlanLLMOutput(BaseModel):
    """Raw LLM output wrapper before per-action closed-vocabulary validation."""

    fixes: list[dict[str, Any]] = Field(default_factory=list)


def _has_backup_in_hunt_state(db: StorageDB | None, project_id: str, shot_id: str) -> bool:
    if db is None or not shot_id:
        return False
    with db.connection() as conn:
        row = conn.execute("SELECT result_json FROM hunt_state WHERE project_id = ? AND shot_id = ?", (project_id, shot_id)).fetchone()
    if row is None:
        return False
    try:
        data = json.loads(str(row["result_json"]))
        return bool(data.get("backup_asset_ids") or data.get("backups"))
    except Exception:
        return False


def _deterministic_rule_for_issue(
    iss: Issue,
    project: Project,
    plan: RenderPlan,
    verdicts_by_shot: dict[str, ShotVerdict],
    db: StorageDB | None,
    config: AppConfig,
) -> FixAction | None:
    """Map well-understood technical/caption/audio/duplicate issues directly to deterministic FixActions."""
    sid = iss.shot_id or ""
    seg = next((s for s in plan.segments if s.shot_id == sid), None)
    cur_aid = seg.asset_id if seg else ""
    v = verdicts_by_shot.get(sid)
    has_bkp = _has_backup_in_hunt_state(db, project.id, sid)

    def _rehunt_or_swap(gain: float, reason: str) -> FixAction:
        if has_bkp:
            return FixAction(
                action="swap_to_backup_asset", target=sid, params={"backup_index": 0},
                rationale=reason, expected_gain=gain, cost_tier="rerender", source_issue_id=iss.id,
            )
        sug_q = list(v.suggested_queries) if (v and v.suggested_queries) else []
        if not sug_q and seg and (seg.on_screen_text or seg.narration_text):
            words = [w.strip(".,!?;:") for w in (seg.narration_text or seg.on_screen_text).split() if w.isascii() and len(w) > 2]
            if words:
                sug_q = [" ".join(words[:4])]
        return FixAction(
            action="rehunt_shot", target=sid, params={"queries": sug_q[:3], "exclude_asset_ids": [cur_aid] if cur_aid else []},
            rationale=reason, expected_gain=gain, cost_tier="rehunt", source_issue_id=iss.id,
        )

    if iss.type == "caption_low_contrast":
        return FixAction(
            action="change_caption_style", target="global", params={"style_id": "highlight_box"},
            rationale="Switch captions to opaque dark pill backing ('highlight_box') to guarantee contrast.",
            expected_gain=6.5, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type in ("caption_unsafe_zone", "caption_overlap"):
        _, _, _, mb = compute_safe_margins_px(plan.preset.width, plan.preset.height, config.render.safe_zones)
        safe_v = min(850, max(mb + 48, int(plan.preset.height * 0.18)))
        return FixAction(
            action="move_caption", target="global", params={"margin_v": safe_v},
            rationale="Move caption vertical margin comfortably inside platform safe zone away from lower overlays.",
            expected_gain=5.5, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type == "music_masks_voice":
        return FixAction(
            action="adjust_music_gain", target="global", params={"delta_db": -6.0},
            rationale="Lower background music stem by -6 dB so spoken voiceover keeps >=12 dB margin.",
            expected_gain=7.5, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type == "loudness_off":
        return FixAction(
            action="adjust_sfx_density", target="global", params={"density_scale": 0.5},
            rationale="Reduce SFX transient density and re-run 2-pass EBU R128 loudness normalization.",
            expected_gain=6.0, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type == "repetitive_motion":
        return FixAction(
            action="reorder_motion_directions", target="global", params={},
            rationale="Alternate camera motion directions across consecutive shots.",
            expected_gain=4.5, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type == "weak_hook" and sid:
        return FixAction(
            action="change_camera_motion", target=sid, params={"motion": "push_in"},
            rationale="Add energetic push_in camera motion to opening hook shot.",
            expected_gain=5.5, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type == "pacing_too_slow" and sid and seg and seg.timeline_duration >= 2.2:
        return FixAction(
            action="split_shot", target=sid, params={"ratio": 0.5},
            rationale=f"Split sluggish {seg.timeline_duration:.1f}s shot '{sid}' in half to restore editorial cadence.",
            expected_gain=5.0, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type in ("low_quality_blur", "watermark_or_logo", "brand_or_text_in_frame", "near_duplicate", "black_or_freeze", "asset_too_short") and sid:
        return _rehunt_or_swap(8.5, f"Replace shot '{sid}' due to '{iss.type}'.")
    if iss.type in ("exposure_problem", "color_jump") and sid:
        if has_bkp and iss.severity != "minor":
            return _rehunt_or_swap(6.0, f"Swap '{sid}' to clean backup clip.")
        return FixAction(
            action="adjust_grade", target="global",
            params={"brightness_delta": 0.03, "contrast_delta": 0.04, "saturation_delta": 0.0},
            rationale="Harmonize global exposure/contrast grade.", expected_gain=3.5, cost_tier="rerender", source_issue_id=iss.id,
        )
    if iss.type in ("irrelevant_visual", "era_mismatch", "wrong_mood", "nsfw_or_graphic") and sid and v and v.suggested_queries:
        return FixAction(
            action="rehunt_shot", target=sid,
            params={"queries": list(v.suggested_queries)[:3], "exclude_asset_ids": [cur_aid] if cur_aid else []},
            rationale=f"Re-hunt '{sid}' using judge-suggested queries for '{iss.type}'.",
            expected_gain=9.5, cost_tier="rehunt", source_issue_id=iss.id,
        )
    return None


def _append_fallback_rehunt(
    unhandled: list[Issue],
    plan: RenderPlan,
    proposed: list[FixAction],
    seen: set[tuple[str, str]],
) -> None:
    for iss in unhandled:
        if not iss.shot_id:
            continue
        seg = next((s for s in plan.segments if s.shot_id == iss.shot_id), None)
        cur_aid = seg.asset_id if seg else ""
        fb = FixAction(
            action="rehunt_shot", target=iss.shot_id,
            params={"queries": [], "exclude_asset_ids": [cur_aid] if cur_aid else []},
            rationale=f"Fallback rehunt for '{iss.type}'.", expected_gain=6.0, cost_tier="rehunt", source_issue_id=iss.id,
        )
        try:
            v_fb = validate_fix_action(fb)
            if (v_fb.target, v_fb.action) not in seen:
                seen.add((v_fb.target, v_fb.action))
                proposed.append(v_fb)
        except ValidationError:
            pass


def plan_fixes_for_issues(
    issues: list[Issue],
    project: Project,
    plan: RenderPlan,
    locks: LockSet,
    *,
    verdicts_by_shot: dict[str, ShotVerdict] | None = None,
    baddy: AskEngineProtocol | None = None,
    db: StorageDB | None = None,
    config: AppConfig | None = None,
    budget: QABudgetTracker | None = None,
    only_local: bool = False,
) -> tuple[list[FixAction], list[dict[str, Any]]]:
    """Convert issues into validated, prioritized `FixAction`s (deterministic rules first, LLM fallback for remaining)."""
    cfg = config or load_config()
    verdicts = verdicts_by_shot or {}
    proposed: list[FixAction] = []
    rejected: list[dict[str, Any]] = []
    unhandled: list[Issue] = []
    seen_targets_action: set[tuple[str, str]] = set()

    for iss in issues:
        det = _deterministic_rule_for_issue(iss, project, plan, verdicts, db, cfg)
        if det is None:
            unhandled.append(iss)
            continue
        try:
            valid = validate_fix_action(det)
            if (valid.target, valid.action) not in seen_targets_action:
                seen_targets_action.add((valid.target, valid.action))
                proposed.append(valid)
        except ValidationError as exc:
            rejected.append({"fix": det.model_dump(mode="json"), "reason": exc.message})

    if unhandled and baddy is not None and (budget is None or budget.can_call(calls=1, images=0)):
        max_shots = max(1, math.ceil(len(plan.segments) * cfg.qa.max_changed_fraction))
        tmpl = discover_prompts(user_dir=cfg.user_prompts_dir)["qa_fix_planner"]
        sanitized = [
            {"id": i.id, "shot_id": i.shot_id, "type": i.type, "severity": i.severity, "evidence": sanitize_untrusted_text(i.evidence, max_chars=180)}
            for i in unhandled[:12]
        ]
        sys_msg, usr_msg = render_prompt(
            tmpl,
            {
                "locked_items_json": json.dumps(locks.model_dump(mode="json")),
                "max_shots_to_change": str(max_shots),
                "issues_json": json.dumps(sanitized, ensure_ascii=False),
            },
        )
        try:
            llm_out, _, _, _ = invoke_vision_json_with_repair(
                baddy, system_msg=sys_msg, user_msg=usr_msg, images=[],
                output_model=FixPlanLLMOutput, budget=budget, only_local=only_local or bool(cfg.baddy.privacy_mode),
            )
            for raw_fx in llm_out.fixes:
                try:
                    valid_fx = validate_fix_action(raw_fx)
                    if (valid_fx.target, valid_fx.action) not in seen_targets_action:
                        seen_targets_action.add((valid_fx.target, valid_fx.action))
                        proposed.append(valid_fx)
                except ValidationError as exc:
                    rejected.append({"fix": raw_fx, "reason": exc.message})
        except Exception:
            _append_fallback_rehunt(unhandled, plan, proposed, seen_targets_action)
    elif unhandled:
        _append_fallback_rehunt(unhandled, plan, proposed, seen_targets_action)

    proposed.sort(key=lambda fx: -(fx.expected_gain - _COST_PENALTY.get(fx.cost_tier, 0.5)))
    return proposed, rejected
