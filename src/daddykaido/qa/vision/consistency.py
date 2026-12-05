"""Second-opinion consistency checker for borderline vision verdicts across independent Baddy providers."""

from __future__ import annotations

from pathlib import Path

from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.brain.prompts import discover_prompts
from daddykaido.config import AppConfig, load_config
from daddykaido.errors import NoVisionProviderError
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.inspect.frames import ExtractedShotFrames
from daddykaido.qa.models import ShotVerdict
from daddykaido.qa.vision.judge import judge_single_batch
from daddykaido.qa.vision.prep import build_shot_grid_batches
from daddykaido.render.plan import RenderPlan


def is_borderline_verdict(verdict: ShotVerdict, band: tuple[float, float] = (2.3, 3.4)) -> bool:
    """Return True when a verdict's average 0-5 score falls inside the borderline uncertainty band."""
    avg = (verdict.relevance + verdict.quality + verdict.mood_match) / 3.0
    return band[0] <= avg <= band[1]


def merge_two_verdicts(primary: ShotVerdict, second: ShotVerdict, max_disagreement: float = 1.6) -> ShotVerdict:
    """Average two independent provider verdicts and flag `needs_human_review` when they strongly disagree."""
    rel_diff = abs(primary.relevance - second.relevance)
    qual_diff = abs(primary.quality - second.quality)
    mood_diff = abs(primary.mood_match - second.mood_match)
    disagrees = max(rel_diff, qual_diff, mood_diff) >= max_disagreement

    merged_issues = list(primary.issues)
    seen_types = {i.type for i in merged_issues}
    for iss in second.issues:
        if iss.type not in seen_types:
            merged_issues.append(iss)
            seen_types.add(iss.type)

    merged_queries = list(dict.fromkeys([*primary.suggested_queries, *second.suggested_queries]))[:5]
    merged_flags = list(dict.fromkeys([*primary.risk_flags, *second.risk_flags]))

    return ShotVerdict(
        shot_id=primary.shot_id,
        visible_description=f"{primary.visible_description} | [2nd opinion: {second.visible_description}]"[:450],
        relevance=round(0.5 * (primary.relevance + second.relevance), 2),
        quality=round(0.5 * (primary.quality + second.quality), 2),
        mood_match=round(0.5 * (primary.mood_match + second.mood_match), 2),
        risk_flags=merged_flags,
        issues=merged_issues,
        suggested_queries=merged_queries,
        judge_provider=f"{primary.judge_provider}+{second.judge_provider}",
        judge_model=f"{primary.judge_model}+{second.judge_model}",
        confidence=round(0.45 if disagrees else 0.5 * (primary.confidence + second.confidence), 2),
        needs_human_review=disagrees or primary.needs_human_review or second.needs_human_review,
        contradiction_note=primary.contradiction_note or second.contradiction_note,
    )


def resolve_borderline_verdicts(
    verdicts_by_shot: dict[str, ShotVerdict],
    shot_frames: list[ExtractedShotFrames],
    plan: RenderPlan,
    baddy: AskEngineProtocol | None,
    *,
    story_context: str = "",
    config: AppConfig | None = None,
    budget: QABudgetTracker | None = None,
    work_dir: Path | None = None,
    only_local: bool = False,
) -> dict[str, ShotVerdict]:
    """Request a second opinion from a DIFFERENT provider (`exclude_providers=[first]`) for borderline shots."""
    if baddy is None or not verdicts_by_shot:
        return verdicts_by_shot

    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    band = cfg.qa.borderline_score_band
    borderline_ids = [sid for sid, v in verdicts_by_shot.items() if is_borderline_verdict(v, band=band)]
    if not borderline_ids:
        return verdicts_by_shot

    if budget is not None and not budget.can_call(calls=1, images=1):
        return verdicts_by_shot

    frames_sub = [sf for sf in shot_frames if sf.shot_id in set(borderline_ids)]
    if not frames_sub:
        return verdicts_by_shot

    first_providers = list(
        {verdicts_by_shot[sid].judge_provider for sid in borderline_ids if verdicts_by_shot[sid].judge_provider}
    )
    batches = build_shot_grid_batches(
        frames_sub,
        (work_dir or (ws.cache / "qa_vision_grids")) / "second_opinion",
        tiles_per_grid=cfg.qa.vision_grid_tiles,
        max_px=cfg.qa.vision_max_px,
        jpeg_quality=cfg.qa.vision_jpeg_quality,
    )
    tmpl = discover_prompts(user_dir=cfg.user_prompts_dir)["qa_judge_shots"]
    seg_by_shot = {s.shot_id: s for s in plan.segments}

    updated = dict(verdicts_by_shot)
    for batch in batches:
        try:
            second_list = judge_single_batch(
                batch,
                seg_by_shot,
                baddy,
                tmpl,
                story_context=story_context,
                cache=None,
                budget=budget,
                only_local=only_local or bool(cfg.baddy.privacy_mode),
                exclude_providers=first_providers,
            )
            for sv in second_list:
                if sv.shot_id in updated:
                    updated[sv.shot_id] = merge_two_verdicts(updated[sv.shot_id], sv)
        except (NoVisionProviderError, Exception):
            # Only 1 vision provider configured — keep primary verdict cleanly
            break
    return updated
