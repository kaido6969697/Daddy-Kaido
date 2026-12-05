"""Deterministic 0-100 ShotPlan scorer & coverage/variety statistics calculator."""

from __future__ import annotations

import re
from collections import Counter

from daddykaido.brain.models import CoverageStats, ScoreBreakdown, ShotPlan, VarietyStats
from daddykaido.brain.validate import (
    BRAND_OR_CELEB_STOPLIST,
    GENERIC_QUERY_STOPLIST,
    HINDI_ROMAN_LEAK_WORDS,
    is_cut_aligned,
)
from daddykaido.hear.models import VoiceAnalysis
from daddykaido.hear.translit import contains_devanagari


def compute_plan_stats_and_score(
    plan: ShotPlan,
    analysis: VoiceAnalysis | None = None,
) -> ShotPlan:
    """Populate `coverage_stats`, `variety_stats`, `score_breakdown`, and `plan_score` (0..100) on a ShotPlan.

    Documented 100-point Breakdown:
    - Coverage (0..20): Seamless timeline coverage ratio minus penalties for gaps/overlaps.
    - Timing (0..15): Compliance with format hold bounds and ideal average shot duration.
    - Cut Alignment (0..15): Fraction of shot boundaries landing within 150ms of Phase-2 CutCandidates.
    - Variety (0..15): Diversity of shot_types, camera_motions, and streak compliance (<=2).
    - Query Quality (0..15): Unique 2-5 word concrete English queries + 3 ranked alternates.
    - Hook (0..10): Shot 1 pattern-interrupt timing (<=2.0s), dynamic motion, and visual specificity.
    - Fallback Readiness (0..10): Complete fallback_chain (>=2 steps) + negative_keywords on every shot.
    """
    scored = plan.model_copy(deep=True)
    shots = scored.shots
    if not shots:
        scored.plan_score = 0.0
        scored.score_breakdown = ScoreBreakdown(notes=["Empty shot plan."])
        return scored

    vo_dur = (
        analysis.audio.duration
        if (analysis is not None and analysis.audio.duration > 0)
        else shots[-1].end
    )
    vo_dur = max(0.1, vo_dur)
    cut_times = [c.time for c in analysis.cut_candidates] if analysis is not None else []

    # 1. Coverage Stats & Score (0..20)
    covered = 0.0
    gaps = 0
    overlaps = 0
    if shots[0].start > 0.03:
        gaps += 1
    for i, sh in enumerate(shots):
        covered += max(0.0, min(vo_dur, sh.end) - max(0.0, sh.start))
        if i > 0:
            delta = sh.start - shots[i - 1].end
            if delta > 0.02:
                gaps += 1
            elif delta < -0.02:
                overlaps += 1
    if abs(shots[-1].end - vo_dur) > 0.06:
        gaps += 1

    cov_ratio = min(1.0, covered / vo_dur)
    cov_pts = max(0.0, round(20.0 * cov_ratio - 4.0 * gaps - 4.0 * overlaps, 2))

    # 2. Cut Alignment (0..15)
    aligned_count = sum(1 for sh in shots if is_cut_aligned(sh.end, cut_times, vo_dur)) if cut_times else len(shots)
    cut_ratio = aligned_count / float(len(shots))
    cut_pts = round(15.0 * cut_ratio, 2)

    scored.coverage_stats = CoverageStats(
        voiceover_duration=round(vo_dur, 3),
        covered_duration=round(covered, 3),
        coverage_ratio=round(cov_ratio, 4),
        gap_count=gaps,
        overlap_count=overlaps,
        cut_aligned_ratio=round(cut_ratio, 4),
    )

    # 3. Timing Score (0..15)
    min_h = 0.8 if scored.format == "short" else 1.2
    max_h = 6.0 if scored.format == "short" else 10.0
    in_bounds = sum(1 for sh in shots if (min_h - 0.02) <= (sh.end - sh.start) <= (max_h + 0.02))
    bounds_ratio = in_bounds / float(len(shots))
    avg_dur = sum(sh.end - sh.start for sh in shots) / float(len(shots))
    ideal_low, ideal_high = (1.6, 3.6) if scored.format == "short" else (2.8, 6.2)
    pace_bonus = 3.0 if ideal_low <= avg_dur <= ideal_high else max(0.0, 3.0 - abs(avg_dur - (ideal_low + ideal_high) / 2.0))
    timing_pts = round(min(15.0, 12.0 * bounds_ratio + pace_bonus), 2)

    # 4. Variety Stats & Score (0..15)
    type_counts = Counter(sh.shot_type for sh in shots)
    motion_counts = Counter(sh.camera_motion for sh in shots)
    max_streak = 0
    cur_streak = 0
    last_t = ""
    for sh in shots:
        cur_streak = (cur_streak + 1) if sh.shot_type == last_t else 1
        last_t = sh.shot_type
        max_streak = max(max_streak, cur_streak)

    uniq_q = len({sh.queries.primary.strip().lower() for sh in shots if sh.queries.primary.strip()})
    scored.variety_stats = VarietyStats(
        shot_count=len(shots),
        average_shot_duration=round(avg_dur, 3),
        unique_shot_types=len(type_counts),
        max_type_streak=max_streak,
        unique_primary_queries=uniq_q,
        shot_type_counts=dict(type_counts),
        motion_counts=dict(motion_counts),
    )

    type_div = min(1.0, len(type_counts) / min(3.0, float(len(shots))))
    mot_div = min(1.0, len(motion_counts) / min(3.0, float(len(shots))))
    streak_pen = max(0, max_streak - 2) * 2.5
    variety_pts = max(0.0, round(8.0 * type_div + 7.0 * mot_div - streak_pen, 2))

    # 5. Query Quality Score (0..15)
    good_q = 0
    seen_q: set[str] = set()
    for sh in shots:
        q = sh.queries.primary.strip()
        ql = q.lower()
        w_toks = re.findall(r"[a-zA-Z0-9]+", ql)
        ok = (
            2 <= len(w_toks) <= 6
            and ql not in seen_q
            and not contains_devanagari(q)
            and not any(w in HINDI_ROMAN_LEAK_WORDS for w in w_toks)
            and not any(w in GENERIC_QUERY_STOPLIST for w in w_toks)
            and not (sh.shot_type == "stock_video" and any(b in ql for b in BRAND_OR_CELEB_STOPLIST))
            and len(sh.queries.alternates) >= 3
        )
        seen_q.add(ql)
        if ok:
            good_q += 1
    query_pts = round(15.0 * (good_q / float(len(shots))), 2)

    # 6. Hook Score (0..10)
    s0 = shots[0]
    hook_pts = 4.0
    if s0.duration <= 2.05 or vo_dur <= 2.5:
        hook_pts += 3.5
    if s0.camera_motion in ("push_in", "pull_out"):
        hook_pts += 1.5
    if len(s0.queries.primary.split()) >= 2:
        hook_pts += 1.0
    hook_pts = round(min(10.0, hook_pts), 2)

    # 7. Fallback Readiness Score (0..10)
    fb_ready = sum(
        1 for sh in shots if len(sh.fallback_chain) >= 2 and len(sh.queries.negative_keywords) >= 1
    )
    fb_pts = round(10.0 * (fb_ready / float(len(shots))), 2)

    total = round(min(100.0, cov_pts + timing_pts + cut_pts + variety_pts + query_pts + hook_pts + fb_pts), 2)
    notes: list[str] = []
    if gaps or overlaps:
        notes.append(f"Coverage issues: {gaps} gap(s), {overlaps} overlap(s).")
    if max_streak > 2:
        notes.append(f"Max consecutive shot_type streak is {max_streak} (target <= 2).")
    if good_q < len(shots):
        notes.append(f"{len(shots) - good_q} shot(s) have duplicate, non-English, or vague queries.")

    scored.score_breakdown = ScoreBreakdown(
        total=total,
        coverage=cov_pts,
        timing=timing_pts,
        cut_alignment=cut_pts,
        variety=variety_pts,
        query_quality=query_pts,
        hook=hook_pts,
        fallback_readiness=fb_pts,
        notes=notes,
    )
    scored.plan_score = total
    return scored
