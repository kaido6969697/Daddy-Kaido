"""Deterministic ShotPlan auto-repairer: closes gaps/overlaps, snaps to cuts, splits/merges holds, dedupes queries, breaks streaks."""

from __future__ import annotations

import re

from daddykaido.brain.fallback import extract_english_visual_queries, load_hinglish_glossary, load_stopwords
from daddykaido.brain.models import (
    FallbackStep,
    Orientation,
    Shot,
    ShotPlan,
    ShotType,
    infer_produced_by,
)
from daddykaido.brain.validate import (
    BRAND_OR_CELEB_STOPLIST,
    CUT_TOLERANCE_S,
    GENERIC_QUERY_STOPLIST,
    HINDI_ROMAN_LEAK_WORDS,
)
from daddykaido.hear.models import VoiceAnalysis
from daddykaido.hear.translit import contains_devanagari


def _refresh_narration_and_emphasis(shot: Shot, analysis: VoiceAnalysis | None) -> None:
    if analysis is None or not analysis.words:
        return
    span_words = [w for w in analysis.words if w.end > shot.start + 0.02 and w.start < shot.end - 0.02]
    if span_words:
        shot.narration_text = " ".join(w.text for w in span_words)
        shot.caption_emphasis = [w.id for w in span_words if w.emphasis >= 0.68][:3]


def _is_bad_query(q: str, shot_type: str) -> bool:
    clean = q.strip()
    words = re.findall(r"[a-zA-Z0-9]+", clean.lower())
    if len(words) < 2 or len(words) > 6:
        return True
    if contains_devanagari(clean) or any(w in HINDI_ROMAN_LEAK_WORDS for w in words):
        return True
    if any(w in GENERIC_QUERY_STOPLIST for w in words):
        return True
    if shot_type == "stock_video" and any(b in clean.lower() for b in BRAND_OR_CELEB_STOPLIST):
        return True
    return False


def repair_shot_plan(plan: ShotPlan, analysis: VoiceAnalysis | None = None) -> tuple[ShotPlan, list[str]]:
    """Repair timing gaps/overlaps, min/max holds, hook cut, duplicate/bad queries, and >2 type streaks."""
    repaired = plan.model_copy(deep=True)
    log: list[str] = list(repaired.repair_log)
    if not repaired.shots:
        return repaired, log

    fmt = repaired.format
    orientation: Orientation = "portrait" if fmt == "short" else "landscape"
    min_hold = 0.8 if fmt == "short" else 1.2
    max_hold = 6.0 if fmt == "short" else 10.0
    target_hold = 2.4 if fmt == "short" else 4.2

    vo_dur = round(
        analysis.audio.duration
        if (analysis is not None and analysis.audio.duration > 0)
        else repaired.shots[-1].end,
        4,
    )
    cut_times = sorted({round(c.time, 4) for c in analysis.cut_candidates}) if analysis is not None else []

    # 1. Sort by start, clamp start[0]=0.0, end[-1]=vo_dur, and close all gaps/overlaps + snap interior cuts
    shots = sorted(repaired.shots, key=lambda s: (s.start, s.end))
    if abs(shots[0].start) > 1e-4:
        log.append(f"Snapped first shot '{shots[0].id}' start {shots[0].start:.3f}s -> 0.0s.")
        shots[0].start = 0.0

    for i in range(len(shots) - 1):
        boundary = shots[i].end
        if cut_times:
            near = [ct for ct in cut_times if abs(ct - boundary) <= CUT_TOLERANCE_S and (shots[i].start + min_hold) <= ct]
            if near:
                snapped = min(near, key=lambda ct: abs(ct - boundary))
                if abs(snapped - boundary) > 1e-4:
                    log.append(f"Snapped boundary after '{shots[i].id}' {boundary:.3f}s -> CutCandidate {snapped:.3f}s.")
                    boundary = snapped
        boundary = round(max(shots[i].start + 0.2, min(vo_dur - 0.2, boundary)), 4)
        if abs(shots[i + 1].start - boundary) > 1e-4:
            log.append(f"Closed gap/overlap between '{shots[i].id}' and '{shots[i + 1].id}' at {boundary:.3f}s.")
        shots[i].end = boundary
        shots[i + 1].start = boundary

    if abs(shots[-1].end - vo_dur) > 1e-4:
        log.append(f"Aligned final shot '{shots[-1].id}' end {shots[-1].end:.3f}s -> {vo_dur:.3f}s.")
        shots[-1].end = vo_dur

    # 2. Enforce first-shot <= 2.0s pattern interrupt when total VO > 2.8s
    if shots[0].end > 2.05 and vo_dur > 2.8:
        hook_cands = [ct for ct in cut_times if 0.85 <= ct <= 1.95 and (shots[0].end - ct) >= min_hold]
        split_at = hook_cands[0] if hook_cands else round(min(1.8, shots[0].end - min_hold), 4)
        if split_at >= min_hold and (shots[0].end - split_at) >= min_hold:
            second = shots[0].model_copy(deep=True)
            orig_end = shots[0].end
            shots[0].end = split_at
            second.start = split_at
            second.end = orig_end
            second.camera_motion = "drift" if shots[0].camera_motion == "push_in" else "push_in"
            shots.insert(1, second)
            log.append(f"Split opening shot at {split_at:.2f}s to create a <=2.0s hook pattern interrupt.")

    # 3. Split any shot exceeding max_hold at best CutCandidate (or midpoint)
    split_pass: list[Shot] = []
    for sh in shots:
        cur = sh
        while (cur.end - cur.start) > max_hold + 1e-3:
            ideal = cur.start + target_hold
            valid_cuts = [
                ct for ct in cut_times if (cur.start + min_hold) <= ct <= min(cur.start + max_hold, cur.end - min_hold)
            ]
            cut_pt = (
                min(valid_cuts, key=lambda ct: abs(ct - ideal))
                if valid_cuts
                else round(min(cur.start + max_hold * 0.6, cur.end - min_hold), 4)
            )
            left = cur.model_copy(deep=True)
            left.end = cut_pt
            left.duration = round(left.end - left.start, 4)
            _refresh_narration_and_emphasis(left, analysis)
            split_pass.append(left)

            right = cur.model_copy(deep=True)
            right.start = cut_pt
            right.duration = round(right.end - right.start, 4)
            _refresh_narration_and_emphasis(right, analysis)
            log.append(f"Split long shot '{cur.id}' at {cut_pt:.3f}s to stay within {max_hold:.1f}s max_hold.")
            cur = right
        cur.duration = round(cur.end - cur.start, 4)
        split_pass.append(cur)
    shots = split_pass

    # 4. Merge any shot shorter than min_hold into its shorter neighbor
    idx = 0
    while idx < len(shots) and len(shots) > 1:
        dur = shots[idx].end - shots[idx].start
        if dur < min_hold - 1e-3:
            if idx == 0:
                shots[1].start = shots[0].start
                shots[1].duration = round(shots[1].end - shots[1].start, 4)
                _refresh_narration_and_emphasis(shots[1], analysis)
                log.append(f"Merged too-short opening shot ({dur:.2f}s) into next shot.")
                shots.pop(0)
                continue
            shots[idx - 1].end = shots[idx].end
            shots[idx - 1].duration = round(shots[idx - 1].end - shots[idx - 1].start, 4)
            _refresh_narration_and_emphasis(shots[idx - 1], analysis)
            log.append(f"Merged too-short shot '{shots[idx].id}' ({dur:.2f}s) into '{shots[idx - 1].id}'.")
            shots.pop(idx)
            continue
        idx += 1

    # 5. Break >2 consecutive shot_type streaks, fix brand/celeb/non-English/duplicate queries, ensure fallbacks
    glossary = load_hinglish_glossary()
    stopwords = load_stopwords()
    used_queries: set[str] = set()
    alt_cycle: list[ShotType] = ["stock_image", "text_card", "number_counter", "archive_photo"]

    for i, sh in enumerate(shots):
        sh.id = f"shot_{i + 1:03d}"
        sh.duration = round(sh.end - sh.start, 4)
        sh.queries.orientation = orientation

        # If brand/celebrity detected on stock_video, convert to archive_photo
        if sh.shot_type == "stock_video" and any(b in sh.queries.primary.lower() for b in BRAND_OR_CELEB_STOPLIST):
            sh.shot_type = "archive_photo"
            log.append(f"Changed '{sh.id}' to 'archive_photo' due to named figure/brand in query.")

        if i >= 2 and sh.shot_type == shots[i - 1].shot_type == shots[i - 2].shot_type:
            replacement = next((t for t in alt_cycle if t != sh.shot_type), "text_card")
            log.append(f"Broke 3x '{sh.shot_type}' streak at '{sh.id}' -> '{replacement}'.")
            sh.shot_type = replacement
        sh.produced_by = infer_produced_by(sh.shot_type)

        # Dedupe or sanitize primary query by promoting ranked alternates first, then glossary/RAKE
        cand_pool = [sh.queries.primary, *sh.queries.alternates]
        chosen_q = next(
            (q.strip() for q in cand_pool if not _is_bad_query(q, sh.shot_type) and q.strip().lower() not in used_queries),
            "",
        )
        if not chosen_q:
            gen_p, gen_alts = extract_english_visual_queries(sh.narration_text or sh.visual_intent, glossary, stopwords, used_queries, seed_idx=i)
            chosen_q = gen_p
            sh.queries.alternates = gen_alts
            log.append(f"Replaced invalid/duplicate query on '{sh.id}' with '{chosen_q}'.")
        else:
            if chosen_q.lower() != sh.queries.primary.strip().lower():
                log.append(f"Promoted alternate query '{chosen_q}' on '{sh.id}' to eliminate duplicate/weak query.")
            used_queries.add(chosen_q.lower())

        sh.queries.primary = chosen_q
        clean_alts = [a for a in sh.queries.alternates if a.strip().lower() != chosen_q.lower() and not _is_bad_query(a, sh.shot_type)]
        while len(clean_alts) < 3:
            _, extra_alts = extract_english_visual_queries(sh.visual_intent, glossary, stopwords, set(), seed_idx=i + len(clean_alts) + 5)
            for ea in extra_alts:
                if ea.lower() != chosen_q.lower() and ea not in clean_alts:
                    clean_alts.append(ea)
                    break
        sh.queries.alternates = clean_alts[:3]

        if not sh.fallback_chain:
            sh.fallback_chain = [
                FallbackStep(shot_type="stock_image", query=sh.queries.alternates[0]),
                FallbackStep(shot_type="text_card", query=(sh.narration_text or sh.visual_intent)[:48] or chosen_q),
            ]
            log.append(f"Added 2-step fallback_chain to '{sh.id}'.")

    repaired.shots = shots
    repaired.repair_log = log
    return repaired, log
