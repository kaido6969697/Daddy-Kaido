"""Deterministic ShotPlan validator checking coverage, cut alignment, holds, queries, streaks, and hook rules."""

from __future__ import annotations

import re

from daddykaido.brain.models import PlanValidationIssue, ShotPlan, VideoFormat
from daddykaido.hear.models import VoiceAnalysis
from daddykaido.hear.translit import contains_devanagari

CUT_TOLERANCE_S = 0.15
GENERIC_QUERY_STOPLIST: set[str] = {
    "nice", "beautiful", "good", "great", "awesome", "amazing", "cool",
    "person", "people", "someone", "thing", "things", "stuff", "video", "clip", "footage",
}
BRAND_OR_CELEB_STOPLIST: set[str] = {
    "apple", "iphone", "google", "microsoft", "tesla", "netflix", "amazon", "nike", "cocacola",
    "elon musk", "trump", "modi", "taylor swift", "ronaldo", "messi", "kohli", "mrbeast",
}
HINDI_ROMAN_LEAK_WORDS: set[str] = {
    "paisa", "kyun", "kya", "nahi", "bahut", "doston", "कहानी", "log", "waqt", "dimag", "mehnat",
}


def is_cut_aligned(ts: float, cut_times: list[float], total_duration: float, tolerance: float = CUT_TOLERANCE_S) -> bool:
    """Return True if timestamp lands at 0.0, voiceover end, or within `tolerance` of a CutCandidate."""
    if ts <= tolerance or abs(ts - total_duration) <= tolerance:
        return True
    return any(abs(ts - ct) <= tolerance for ct in cut_times)


def validate_shot_plan(
    plan: ShotPlan,
    analysis: VoiceAnalysis | None = None,
) -> list[PlanValidationIssue]:
    """Run all deterministic Phase-3 quality checks on a ShotPlan."""
    issues: list[PlanValidationIssue] = []
    fmt: VideoFormat = plan.format
    min_hold = 0.8 if fmt == "short" else 1.2
    max_hold = 6.0 if fmt == "short" else 10.0

    vo_dur = (
        analysis.audio.duration
        if (analysis is not None and analysis.audio.duration > 0)
        else (plan.shots[-1].end if plan.shots else 0.0)
    )
    cut_times = [c.time for c in analysis.cut_candidates] if analysis is not None else []

    if not plan.shots:
        issues.append(
            PlanValidationIssue(
                code="EMPTY_SHOT_PLAN",
                severity="error",
                message="ShotPlan contains zero shots.",
                fix_hint="Run shot planner or fallback planner to cover voiceover.",
            )
        )
        return issues

    # 1. Start-at-zero, end-at-VO-duration, gaps & overlaps
    first = plan.shots[0]
    if first.start > 0.05:
        issues.append(
            PlanValidationIssue(
                code="START_GAP",
                severity="error",
                shot_id=first.id,
                message=f"First shot starts at {first.start:.3f}s instead of 0.0s.",
                fix_hint="Snap first shot start to 0.0s.",
            )
        )
    if first.duration > 2.05 and vo_dur > 2.5:
        issues.append(
            PlanValidationIssue(
                code="WEAK_HOOK_HOLD",
                severity="warning",
                shot_id=first.id,
                message=f"First shot holds for {first.duration:.2f}s (> 2.0s pattern-interrupt target).",
                fix_hint="Split or trim Shot 1 to cut within the first 2.0 seconds.",
            )
        )

    seen_queries: dict[str, str] = {}
    streak_type = ""
    streak_len = 0

    for idx, shot in enumerate(plan.shots):
        dur = round(shot.end - shot.start, 4)
        if dur < min_hold - 1e-3:
            issues.append(
                PlanValidationIssue(
                    code="SHOT_TOO_SHORT",
                    severity="error",
                    shot_id=shot.id,
                    message=f"Shot '{shot.id}' duration {dur:.2f}s is below {min_hold:.1f}s minimum for {fmt}.",
                    fix_hint="Merge with adjacent shot.",
                )
            )
        elif dur > max_hold + 1e-3:
            issues.append(
                PlanValidationIssue(
                    code="SHOT_TOO_LONG",
                    severity="error",
                    shot_id=shot.id,
                    message=f"Shot '{shot.id}' duration {dur:.2f}s exceeds {max_hold:.1f}s maximum for {fmt}.",
                    fix_hint="Split shot at the highest-ranked CutCandidate inside its span.",
                )
            )

        if idx > 0:
            prev = plan.shots[idx - 1]
            delta = shot.start - prev.end
            if delta > 0.02:
                issues.append(
                    PlanValidationIssue(
                        code="COVERAGE_GAP",
                        severity="error",
                        shot_id=shot.id,
                        message=f"Gap of {delta:.3f}s between '{prev.id}' ({prev.end:.3f}s) and '{shot.id}' ({shot.start:.3f}s).",
                        fix_hint="Close timeline gap so shots touch seamlessly.",
                    )
                )
            elif delta < -0.02:
                issues.append(
                    PlanValidationIssue(
                        code="COVERAGE_OVERLAP",
                        severity="error",
                        shot_id=shot.id,
                        message=f"Overlap of {abs(delta):.3f}s between '{prev.id}' and '{shot.id}'.",
                        fix_hint="Snap shot boundaries so prev.end == next.start.",
                    )
                )

        if cut_times and not is_cut_aligned(shot.end, cut_times, vo_dur):
            issues.append(
                PlanValidationIssue(
                    code="UNALIGNED_CUT",
                    severity="warning",
                    shot_id=shot.id,
                    message=f"Shot '{shot.id}' end ({shot.end:.3f}s) is >150ms from any Phase-2 CutCandidate.",
                    fix_hint="Snap boundary to nearest CutCandidate within hold bounds.",
                )
            )

        # Shot type streak check (max 2 consecutive identical shot_type)
        if shot.shot_type == streak_type:
            streak_len += 1
            if streak_len > 2:
                issues.append(
                    PlanValidationIssue(
                        code="SHOT_TYPE_STREAK",
                        severity="warning",
                        shot_id=shot.id,
                        message=f"Shot '{shot.id}' extends a {streak_len}-shot streak of '{shot.shot_type}' (max 2).",
                        fix_hint="Alternate with stock_image, number_counter, map, or text_card.",
                    )
                )
        else:
            streak_type = shot.shot_type
            streak_len = 1

        # Query validation (English, 2-5 words, no duplicates, no generic stoplist, no brands/celebs)
        q_raw = shot.queries.primary.strip()
        q_low = q_raw.lower()
        q_words = [w for w in re.findall(r"[a-zA-Z0-9]+", q_low) if w]

        if not q_raw or len(q_words) < 2 or len(q_words) > 6:
            issues.append(
                PlanValidationIssue(
                    code="QUERY_LENGTH",
                    severity="warning",
                    shot_id=shot.id,
                    message=f"Primary query '{q_raw}' has {len(q_words)} word(s); target is 2-5 concrete English words.",
                    fix_hint="Rewrite query to 2-5 concrete English visual nouns.",
                )
            )
        if contains_devanagari(q_raw) or any(w in HINDI_ROMAN_LEAK_WORDS for w in q_words):
            issues.append(
                PlanValidationIssue(
                    code="NON_ENGLISH_QUERY",
                    severity="error",
                    shot_id=shot.id,
                    message=f"Query '{q_raw}' contains non-English/Hinglish tokens.",
                    fix_hint="Translate stock search queries into concrete English words.",
                )
            )
        if any(w in GENERIC_QUERY_STOPLIST for w in q_words):
            issues.append(
                PlanValidationIssue(
                    code="GENERIC_QUERY",
                    severity="warning",
                    shot_id=shot.id,
                    message=f"Query '{q_raw}' uses vague stoplist words.",
                    fix_hint="Replace vague adjectives/nouns with physical filmable objects.",
                )
            )
        if any(b in q_low for b in BRAND_OR_CELEB_STOPLIST) and shot.shot_type == "stock_video":
            issues.append(
                PlanValidationIssue(
                    code="BRAND_OR_CELEB_QUERY",
                    severity="error",
                    shot_id=shot.id,
                    message=f"Stock video query '{q_raw}' mentions a brand or famous person.",
                    fix_hint="Switch shot_type to 'archive_photo' or 'text_card' and remove brand/celebrity names from stock queries.",
                )
            )
        if q_low in seen_queries:
            issues.append(
                PlanValidationIssue(
                    code="DUPLICATE_QUERY",
                    severity="error",
                    shot_id=shot.id,
                    message=f"Duplicate primary query '{q_raw}' (already used in '{seen_queries[q_low]}').",
                    fix_hint="Promote a ranked alternate query.",
                )
            )
        else:
            seen_queries[q_low] = shot.id

        if not shot.fallback_chain:
            issues.append(
                PlanValidationIssue(
                    code="MISSING_FALLBACK_CHAIN",
                    severity="error",
                    shot_id=shot.id,
                    message=f"Shot '{shot.id}' has an empty fallback_chain.",
                    fix_hint="Populate at least 2 fallback steps.",
                )
            )

    last = plan.shots[-1]
    if vo_dur > 0 and abs(last.end - vo_dur) > 0.08:
        issues.append(
            PlanValidationIssue(
                code="END_COVERAGE_MISMATCH",
                severity="error",
                shot_id=last.id,
                message=f"Last shot ends at {last.end:.3f}s instead of voiceover duration {vo_dur:.3f}s.",
                fix_hint="Extend or trim final shot to match voiceover end.",
            )
        )

    # Overall shot-count vs pace sanity check
    avg_dur = vo_dur / max(1, len(plan.shots))
    if fmt == "short" and vo_dur >= 6.0 and (avg_dur < 1.0 or avg_dur > 4.8):
        issues.append(
            PlanValidationIssue(
                code="PACE_IMBALANCE",
                severity="warning",
                message=f"Short-form average shot length is {avg_dur:.2f}s (ideal 1.8s - 3.5s).",
                fix_hint="Split sluggish shots or merge frantic micro-cuts.",
            )
        )
    return issues
