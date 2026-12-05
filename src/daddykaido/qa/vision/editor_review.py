"""Holistic senior-editor review pass combining aggregated timeline telemetry + first-3-seconds hook montage strip."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.brain.prompts import discover_prompts, render_prompt
from daddykaido.config import AppConfig, load_config
from daddykaido.errors import NoVisionProviderError
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.inspect.report import InspectionReport
from daddykaido.qa.models import Issue, ShotVerdict, sanitize_untrusted_text
from daddykaido.qa.vision.judge import invoke_vision_json_with_repair
from daddykaido.qa.vision.prep import build_hook_montage_image
from daddykaido.render.plan import RenderPlan


class EditorReviewOutput(BaseModel):
    """Structured output returned by `prompts_builtin/qa_editor_review.md`."""

    editorial_summary: str = ""
    hook_score_0_to_10: float = Field(default=7.5, ge=0.0, le=10.0)
    arc_score_0_to_10: float = Field(default=7.5, ge=0.0, le=10.0)
    issues: list[Issue] = Field(default_factory=list)


def run_editor_review(
    plan: RenderPlan,
    inspection: InspectionReport,
    verdicts_by_shot: dict[str, ShotVerdict],
    hook_frames: list[tuple[float, np.ndarray]],
    baddy: AskEngineProtocol | None,
    *,
    config: AppConfig | None = None,
    budget: QABudgetTracker | None = None,
    work_dir: Path | None = None,
    vision_mode: str | None = None,
) -> tuple[EditorReviewOutput | None, list[str]]:
    """Run the holistic senior-editor review pass (degrading cleanly when offline or budget-limited)."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    mode = (vision_mode or cfg.qa.vision_mode or "auto").lower()
    if mode == "off" or baddy is None:
        return None, []

    only_local = (mode == "local") or bool(cfg.baddy.privacy_mode)
    hook_img = build_hook_montage_image(
        hook_frames,
        work_dir or (ws.cache / "qa_vision_grids"),
        max_seconds=3.0,
        max_px=cfg.qa.vision_max_px,
        jpeg_quality=cfg.qa.vision_jpeg_quality,
    )
    images = [hook_img] if hook_img is not None else []
    if budget is not None and not budget.can_call(calls=1, images=len(images)):
        return None, ["Editor review skipped due to QA call/image budget."]

    shots_summary = []
    for seg in plan.segments[:45]:
        v = verdicts_by_shot.get(seg.shot_id)
        shots_summary.append(
            {
                "shot_id": seg.shot_id,
                "dur_s": round(seg.timeline_duration, 2),
                "type": seg.shot_type,
                "motion": seg.motion,
                "narration": sanitize_untrusted_text(seg.narration_text, max_chars=90),
                "relevance": v.relevance if v else None,
                "quality": v.quality if v else None,
                "desc": sanitize_untrusted_text(v.visible_description, max_chars=90) if v else "",
            }
        )

    prompts = discover_prompts(user_dir=cfg.user_prompts_dir)
    tmpl = prompts["qa_editor_review"]
    sys_msg, usr_msg = render_prompt(
        tmpl,
        {
            "shots_summary_json": json.dumps(shots_summary, ensure_ascii=False),
            "pacing_json": json.dumps(inspection.pacing_stats, ensure_ascii=False),
            "audio_qc_json": json.dumps(inspection.audio_stats, ensure_ascii=False),
            "captions_json": json.dumps(inspection.captions_stats, ensure_ascii=False),
        },
    )
    try:
        out, _prov, _mdl, _lat = invoke_vision_json_with_repair(
            baddy,
            system_msg=sys_msg,
            user_msg=usr_msg,
            images=images,
            output_model=EditorReviewOutput,
            budget=budget,
            only_local=only_local,
        )
        for iss in out.issues:
            iss.source = "editor_review"
        return out, []
    except NoVisionProviderError:
        # Retry text-only editor review if vision attachment blocked the call!
        if images and (budget is None or budget.can_call(calls=1, images=0)):
            try:
                out2, _p2, _m2, _l2 = invoke_vision_json_with_repair(
                    baddy,
                    system_msg=sys_msg,
                    user_msg=usr_msg,
                    images=[],
                    output_model=EditorReviewOutput,
                    budget=budget,
                    only_local=only_local,
                )
                for iss in out2.issues:
                    iss.source = "editor_review"
                return out2, ["Editor review ran in text-only mode (no vision provider available)."]
            except Exception:
                pass
        return None, ["Editor review skipped (no eligible vision/text provider)."]
    except Exception as exc:
        return None, [f"Editor review failed ({exc}); continuing."]
