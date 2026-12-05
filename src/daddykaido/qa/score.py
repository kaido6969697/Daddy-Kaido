"""Composite 0-100 `VideoScore` calculator with configurable weights, per-shot scores, and deterministic renormalization."""

from __future__ import annotations

from daddykaido.qa.config_models import QAScoreWeightsConfig
from daddykaido.qa.inspect.report import InspectionReport
from daddykaido.qa.models import Issue, ScoreComponent, ShotVerdict, VideoScore
from daddykaido.qa.vision.editor_review import EditorReviewOutput
from daddykaido.render.plan import RenderPlan
from daddykaido.render.qc import RenderReport

_SEVERITY_PENALTY = {"blocker": 34.0, "major": 15.0, "minor": 5.5}


def _clamp100(val: float) -> float:
    return round(max(0.0, min(100.0, float(val))), 2)


def compute_video_score(
    plan: RenderPlan,
    inspection: InspectionReport,
    *,
    qc_report: RenderReport | None = None,
    verdicts_by_shot: dict[str, ShotVerdict] | None = None,
    editor_review: EditorReviewOutput | None = None,
    weights: QAScoreWeightsConfig | None = None,
) -> VideoScore:
    """Compute `VideoScore` (0..100) + per-shot scores, renormalizing weights when vision relevance is not assessed."""
    w = weights or QAScoreWeightsConfig()
    verdicts = verdicts_by_shot or {}
    has_vision = len(verdicts) > 0

    all_issues: list[Issue] = list(inspection.issues)
    for v in verdicts.values():
        all_issues.extend(v.issues)
    if editor_review is not None:
        all_issues.extend(editor_review.issues)

    # Deduplicate same (shot_id, type) keeping highest severity penalty
    dedup_map: dict[tuple[str, str], Issue] = {}
    rank = {"blocker": 3, "major": 2, "minor": 1}
    for iss in all_issues:
        k = (iss.shot_id or f"__{iss.scope}", iss.type)
        if k not in dedup_map or rank.get(iss.severity, 0) > rank.get(dedup_map[k].severity, 0):
            dedup_map[k] = iss
    unique_issues = list(dedup_map.values())

    # 1) Per-shot scores (0..100) so fixes and non-regression checks can target individual shots
    shot_scores: dict[str, float] = {}
    issues_by_shot: dict[str, list[Issue]] = {}
    for iss in unique_issues:
        if iss.shot_id:
            issues_by_shot.setdefault(iss.shot_id, []).append(iss)

    for seg in plan.segments:
        sid = seg.shot_id
        base = 96.0
        v = verdicts.get(sid)
        if v is not None:
            vis_100 = ((0.50 * v.relevance + 0.30 * v.quality + 0.20 * v.mood_match) / 5.0) * 100.0
            base = 0.35 * base + 0.65 * vis_100
        pen = sum(_SEVERITY_PENALTY.get(i.severity, 5.0) for i in issues_by_shot.get(sid, []))
        shot_scores[sid] = _clamp100(base - pen)

    # 2) Component raw scores (0..100)
    # 2a. Technical QC (20)
    tech_raw = 100.0
    if qc_report is not None and qc_report.gates:
        failed_gates = [g for g in qc_report.gates if not g.passed]
        tech_raw -= 22.0 * len(failed_gates)
    for iss in unique_issues:
        if iss.type in ("black_or_freeze", "sync_drift", "asset_too_short"):
            tech_raw -= _SEVERITY_PENALTY.get(iss.severity, 8.0) * 0.8
    tech_raw = _clamp100(tech_raw)

    # 2b. Visual Relevance (25) — assessed ONLY when vision verdicts exist!
    if has_vision:
        rel_vals = [((0.75 * v.relevance + 0.25 * v.mood_match) / 5.0) * 100.0 for v in verdicts.values()]
        rel_raw = float(sum(rel_vals) / len(rel_vals))
        for iss in unique_issues:
            if iss.type in ("irrelevant_visual", "era_mismatch", "wrong_mood", "nsfw_or_graphic"):
                rel_raw -= _SEVERITY_PENALTY.get(iss.severity, 8.0) * 0.45
        rel_raw = _clamp100(rel_raw)
        rel_notes: list[str] = []
    else:
        rel_raw = 0.0
        rel_notes = ["not assessed (no vision model active; weights renormalized across assessed components)"]

    # 2c. Visual Quality (15)
    qual_raw = 96.0
    if has_vision:
        q_vals = [(v.quality / 5.0) * 100.0 for v in verdicts.values()]
        qual_raw = 0.5 * qual_raw + 0.5 * (sum(q_vals) / len(q_vals))
    for iss in unique_issues:
        if iss.type in ("low_quality_blur", "exposure_problem", "watermark_or_logo", "brand_or_text_in_frame", "color_jump", "near_duplicate"):
            qual_raw -= _SEVERITY_PENALTY.get(iss.severity, 6.0) * 0.9
    qual_raw = _clamp100(qual_raw)

    # 2d. Pacing & Variety (15)
    pace_raw = 96.0
    if editor_review is not None:
        pace_raw = 0.6 * pace_raw + 0.4 * (editor_review.arc_score_0_to_10 * 10.0)
    for iss in unique_issues:
        if iss.type in ("pacing_too_slow", "pacing_too_fast", "repetitive_motion"):
            pace_raw -= _SEVERITY_PENALTY.get(iss.severity, 6.0)
    pace_raw = _clamp100(pace_raw)

    # 2e. Hook (10)
    first_sid = plan.segments[0].shot_id if plan.segments else ""
    hook_raw = shot_scores.get(first_sid, 92.0)
    if editor_review is not None:
        hook_raw = 0.5 * hook_raw + 0.5 * (editor_review.hook_score_0_to_10 * 10.0)
    for iss in unique_issues:
        if iss.type == "weak_hook":
            hook_raw -= _SEVERITY_PENALTY.get(iss.severity, 10.0)
    hook_raw = _clamp100(hook_raw)

    # 2f. Captions (5)
    cap_raw = 98.0
    for iss in unique_issues:
        if iss.type in ("caption_overlap", "caption_low_contrast", "caption_unsafe_zone"):
            cap_raw -= _SEVERITY_PENALTY.get(iss.severity, 8.0) * 1.3
    cap_raw = _clamp100(cap_raw)

    # 2g. Audio (10)
    aud_raw = 98.0
    for iss in unique_issues:
        if iss.type in ("music_masks_voice", "loudness_off"):
            aud_raw -= _SEVERITY_PENALTY.get(iss.severity, 8.0) * 1.2
    aud_raw = _clamp100(aud_raw)

    raw_defs = [
        ("technical_qc", tech_raw, w.technical_qc, True, []),
        ("visual_relevance", rel_raw, w.visual_relevance, has_vision, rel_notes),
        ("visual_quality", qual_raw, w.visual_quality, True, []),
        ("pacing_and_variety", pace_raw, w.pacing_and_variety, True, []),
        ("hook", hook_raw, w.hook, True, []),
        ("captions", cap_raw, w.captions, True, []),
        ("audio", aud_raw, w.audio, True, []),
    ]
    assessed_weight_sum = sum(wt for _, _, wt, ok, _ in raw_defs if ok) or 1.0
    norm_factor = 100.0 / assessed_weight_sum

    breakdown: dict[str, ScoreComponent] = {}
    weighted_total = 0.0
    for name, r_val, wt, ok, nts in raw_defs:
        eff_w = round(wt * norm_factor, 3) if ok else 0.0
        weighted_total += r_val * (eff_w / 100.0)
        breakdown[name] = ScoreComponent(
            name=name,
            raw_0_to_100=r_val,
            weight=wt,
            effective_weight=eff_w,
            assessed=ok,
            notes=nts,
        )

    notes: list[str] = []
    if not has_vision:
        notes.append(
            "Deterministic-only mode: visual_relevance not assessed; remaining weights renormalized to 100%."
        )

    return VideoScore(
        total=_clamp100(weighted_total),
        vision_assessed=has_vision,
        breakdown=breakdown,
        shot_scores=shot_scores,
        blocker_count=sum(1 for i in unique_issues if i.severity == "blocker"),
        major_count=sum(1 for i in unique_issues if i.severity == "major"),
        minor_count=sum(1 for i in unique_issues if i.severity == "minor"),
        notes=notes,
    )
