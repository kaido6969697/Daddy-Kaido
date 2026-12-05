"""Stage 3: Beat-batched Shot planner with budget-aware batch sizing and deterministic window fallback."""

from __future__ import annotations

import json
from pydantic import BaseModel, Field

from daddykaido.brain.fallback import plan_shots_window_fallback
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import (
    FallbackStep,
    Orientation,
    Shot,
    StageFailure,
    StoryBlueprint,
    VideoFormat,
    VisualStrategyPlan,
    infer_produced_by,
)
from daddykaido.brain.prompts import PromptTemplate
from daddykaido.brain.style.bible import ExtendedStyleBible
from daddykaido.hear.models import Beat, VoiceAnalysis


class ShotBatchOutput(BaseModel):
    """Pydantic wrapper for a single batch of LLM-planned shots."""

    shots: list[Shot] = Field(default_factory=list)


def _ensure_fallback_chain_and_orientation(shot: Shot, orientation: Orientation, idx: int) -> Shot:
    shot.id = f"shot_{idx + 1:03d}"
    shot.produced_by = infer_produced_by(shot.shot_type)
    shot.queries.orientation = orientation
    if not shot.queries.negative_keywords:
        shot.queries.negative_keywords = ["watermark", "blurry", "text overlay", "cartoon"]
    while len(shot.queries.alternates) < 3:
        shot.queries.alternates.append(f"{shot.queries.primary} angle {len(shot.queries.alternates) + 1}")
    if len(shot.fallback_chain) < 2:
        alt0 = shot.queries.alternates[0]
        shot.fallback_chain = [
            FallbackStep(shot_type="stock_image", query=alt0),
            FallbackStep(shot_type="text_card", query=(shot.narration_text or shot.visual_intent)[:48] or alt0),
        ]
    return shot


def _serialize_beat_window(analysis: VoiceAnalysis, beats: list[Beat], w_start: float, w_end: float) -> tuple[str, str]:
    beat_items = []
    for b in beats:
        b_words = [
            {"id": w.id, "t": w.text, "s": round(w.start, 2), "e": round(w.end, 2), "emph": round(w.emphasis, 2)}
            for w in analysis.words
            if w.end > b.start and w.start < b.end
        ]
        beat_items.append(
            {
                "beat_id": b.id,
                "start": round(b.start, 3),
                "end": round(b.end, 3),
                "label": b.label,
                "intensity": round(b.intensity, 2),
                "words": b_words[:40],
            }
        )
    cuts = [
        {
            "time": round(c.time, 3),
            "score": round(c.score, 2),
            "reasons": c.reasons,
            "min_hold": c.min_hold,
            "max_hold": c.max_hold,
        }
        for c in analysis.cut_candidates
        if (w_start - 0.1) <= c.time <= (w_end + 0.1)
    ]
    return json.dumps(beat_items, ensure_ascii=False), json.dumps(cuts[:35], ensure_ascii=False)


def run_shots_stage(
    analysis: VoiceAnalysis,
    blueprint: StoryBlueprint,
    style: ExtendedStyleBible,
    strategy: VisualStrategyPlan,
    llm_caller: BrainLLMCaller,
    prompts: dict[str, PromptTemplate],
    fmt: VideoFormat = "short",
    rejected_assets_hint: list[str] | None = None,
) -> tuple[list[Shot], list[str]]:
    """Plan shots across beat batches (~6 beats/call, scaling dynamically when --max-calls is tight)."""
    warnings: list[str] = []
    orientation: Orientation = "portrait" if fmt == "short" else "landscape"
    total_dur = round(max(1.0, analysis.audio.duration or (analysis.words[-1].end if analysis.words else 4.0)), 4)

    primary_tmpl = prompts.get("shots_batch_v1")
    fb_tmpl = prompts.get("shots_batch_fallback_v1")
    used_queries: set[str] = {q.lower().strip() for q in (rejected_assets_hint or []) if q.strip()}

    if llm_caller.offline or primary_tmpl is None or not analysis.beats:
        shots = plan_shots_window_fallback(analysis, 0.0, total_dur, fmt=fmt, style=style, used_queries=used_queries, start_index=0)
        return shots, warnings

    style_summary = (
        f"preset={style.preset_name}, motion={style.motion_style} ({style.motion_intensity}), "
        f"transitions={','.join(style.transition_set)}, mix={style.shot_type_mix}, strategies={len(strategy.strategies)}"
    )

    all_shots: list[Shot] = []
    beats = list(analysis.beats)
    cursor_idx = 0
    batch_num = 0

    while cursor_idx < len(beats):
        remaining_beats = len(beats) - cursor_idx
        batch_size = llm_caller.budget.choose_beats_per_batch(remaining_beats, reserve_for_critic=1)
        batch_beats = beats[cursor_idx : cursor_idx + batch_size]
        w_start = 0.0 if cursor_idx == 0 else round(batch_beats[0].start, 4)
        w_end = total_dur if (cursor_idx + batch_size) >= len(beats) else round(batch_beats[-1].end, 4)
        if w_end <= w_start:
            w_end = round(w_start + 1.5, 4)

        if not llm_caller.budget.can_spend(1):
            warnings.append(
                f"Call budget reached at beat {cursor_idx + 1}/{len(beats)}; planned remaining window [{w_start:.2f}s..{w_end:.2f}s] via deterministic fallback."
            )
            fb_tail = plan_shots_window_fallback(
                analysis, w_start, total_dur, fmt=fmt, style=style, used_queries=used_queries, start_index=len(all_shots)
            )
            all_shots.extend(fb_tail)
            break

        beats_json, cuts_json = _serialize_beat_window(analysis, batch_beats, w_start, w_end)
        res = llm_caller.call_stage(
            stage=f"shots_batch_{batch_num + 1:02d}",
            template=primary_tmpl,
            variables={
                "format": fmt,
                "orientation": orientation,
                "is_first_batch": "true" if batch_num == 0 else "false",
                "batch_start": f"{w_start:.3f}",
                "batch_end": f"{w_end:.3f}",
                "style_summary": style_summary,
                "logline": blueprint.logline,
                "used_queries": ", ".join(sorted(list(used_queries))[-30:]) or "none",
                "cut_candidates_json": cuts_json,
                "beats_json": beats_json,
            },
            output_model=ShotBatchOutput,
            fallback_template=fb_tmpl,
            niche=blueprint.niche,
            temperature=0.3,
            max_tokens=2200,
            max_repairs=2,
        )

        if isinstance(res, StageFailure) or not res.shots:
            reason = res.reason if isinstance(res, StageFailure) else "empty shots array"
            warnings.append(f"Shot batch {batch_num + 1} ([{w_start:.1f}s..{w_end:.1f}s]) fell back to deterministic rules: {reason}")
            batch_shots = plan_shots_window_fallback(
                analysis, w_start, w_end, fmt=fmt, style=style, used_queries=used_queries, start_index=len(all_shots)
            )
        else:
            batch_shots = []
            for s in res.shots:
                norm_s = _ensure_fallback_chain_and_orientation(s, orientation, len(all_shots) + len(batch_shots))
                used_queries.add(norm_s.queries.primary.lower().strip())
                batch_shots.append(norm_s)

        all_shots.extend(batch_shots)
        cursor_idx += batch_size
        batch_num += 1

    for final_i, sh in enumerate(all_shots):
        sh.id = f"shot_{final_i + 1:03d}"
    return all_shots, warnings
