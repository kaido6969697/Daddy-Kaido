"""Editorial segmentation (sentences, 1.5-6s beats, sections), pause classification, stats, and cut candidates."""

from __future__ import annotations

from daddykaido.hear.models import (
    AnalysisStats,
    Beat,
    BeatLabel,
    CutCandidate,
    CutReason,
    PauseClass,
    Section,
    Sentence,
    Word,
    WpmPoint,
)

_SENT_PUNCT = (".", "?", "!", "।", "॥", "…")
_CLAUSE_PUNCT = (",", ";", ":", "—", "-")


def classify_pause(pause_seconds: float) -> PauseClass:
    """Classify inter-word pause duration into micro (<150ms), short, natural, or long (>600ms)."""
    if pause_seconds < 0.15:
        return "micro"
    if pause_seconds < 0.32:
        return "short"
    if pause_seconds <= 0.60:
        return "natural"
    return "long"


def build_sentences(words: list[Word], explicit_end_ids: set[str] | None = None) -> list[Sentence]:
    """Group words into Sentence spans using script punctuation hints or natural/long pause boundaries."""
    if not words:
        return []
    forced_ends = explicit_end_ids or set()
    sentences: list[Sentence] = []
    bucket: list[Word] = []

    for idx, w in enumerate(words):
        bucket.append(w)
        stripped = w.text.rstrip("\"'”’)]}")
        has_end_punct = stripped.endswith(_SENT_PUNCT) or stripped.endswith("...")
        is_forced = w.id in forced_ends
        long_pause_break = (not forced_ends) and w.pause_after >= 0.55 and len(bucket) >= 3
        max_len_break = len(bucket) >= 22 and w.pause_after >= 0.22
        is_last = idx == len(words) - 1

        if has_end_punct or is_forced or long_pause_break or max_len_break or is_last:
            s_start = bucket[0].start
            s_end = max(s_start + 0.05, bucket[-1].end)
            dur_min = max(1e-4, (s_end - s_start) / 60.0)
            wpm = round(len(bucket) / dur_min, 1)
            peak_emp = round(max(item.emphasis for item in bucket), 3)
            sentences.append(
                Sentence(
                    id=f"sent_{len(sentences) + 1:03d}",
                    text=" ".join(item.text for item in bucket),
                    start=round(s_start, 3),
                    end=round(s_end, 3),
                    word_ids=[item.id for item in bucket],
                    wpm=wpm,
                    emphasis_peak=peak_emp,
                )
            )
            bucket = []
    return sentences


def build_beats(sentences: list[Sentence], words_by_id: dict[str, Word]) -> list[Beat]:
    """Build 1.5s - 6.0s rhythm Beat units by merging short sentences and splitting long ones on clauses/pauses."""
    if not sentences:
        return []

    raw_groups: list[tuple[float, float, list[str], float]] = []
    acc_sids: list[str] = []
    acc_start = 0.0
    acc_end = 0.0
    acc_peaks: list[float] = []

    def _flush() -> None:
        if not acc_sids:
            return
        raw_groups.append((acc_start, acc_end, list(acc_sids), max(acc_peaks) if acc_peaks else 0.5))
        acc_sids.clear()
        acc_peaks.clear()

    for sent in sentences:
        sent_dur = sent.end - sent.start
        if sent_dur > 6.2 and len(sent.word_ids) >= 6:
            _flush()
            # Split long sentence on clause punctuation or largest internal pause into 1.5-6s sub-beats
            s_words = [words_by_id[wid] for wid in sent.word_ids if wid in words_by_id]
            sub_start = s_words[0].start
            sub_peak = 0.0
            for wi, sw in enumerate(s_words):
                sub_peak = max(sub_peak, sw.emphasis)
                elapsed = sw.end - sub_start
                is_clause = sw.text.endswith(_CLAUSE_PUNCT) or sw.pause_after >= 0.20
                if (elapsed >= 2.2 and is_clause and (sent.end - sw.end) >= 1.4) or elapsed >= 5.5:
                    raw_groups.append((sub_start, sw.end, [sent.id], sub_peak))
                    if wi + 1 < len(s_words):
                        sub_start = s_words[wi + 1].start
                        sub_peak = 0.0
            if s_words and s_words[-1].end > sub_start + 0.05:
                raw_groups.append((sub_start, s_words[-1].end, [sent.id], sub_peak))
            continue

        if not acc_sids:
            acc_start = sent.start
        projected_dur = sent.end - acc_start
        if acc_sids and projected_dur > 6.0:
            _flush()
            acc_start = sent.start

        acc_sids.append(sent.id)
        acc_end = sent.end
        acc_peaks.append(sent.emphasis_peak)
        if (acc_end - acc_start) >= 1.5:
            _flush()

    _flush()

    total_b = len(raw_groups)
    beats: list[Beat] = []
    for idx, (b0, b1, sids, inten) in enumerate(raw_groups):
        label = _heuristic_beat_label(idx, total_b, inten, raw_groups[idx - 1][3] if idx > 0 else inten)
        beats.append(
            Beat(
                id=f"beat_{idx + 1:03d}",
                start=round(b0, 3),
                end=round(max(b0 + 0.1, b1), 3),
                sentence_ids=sids,
                label=label,
                intensity=round(min(1.0, max(0.0, inten)), 3),
            )
        )
    return beats


def _heuristic_beat_label(idx: int, total: int, intensity: float, prev_intensity: float) -> BeatLabel:
    if idx == 0:
        return "hook"
    if total >= 2 and idx == total - 1:
        return "outro"
    if idx == 1 and total >= 4:
        return "setup"
    if total >= 4 and idx == total - 2 and intensity >= 0.65:
        return "payoff"
    if abs(intensity - prev_intensity) >= 0.22:
        return "turn"
    return "build"


def build_sections(beats: list[Beat], words: list[Word]) -> list[Section]:
    """Split Beats into macro Sections on long pauses (>=0.75s) or sharp intensity shifts."""
    if not beats:
        return []
    long_pause_times = {round(w.end, 2) for w in words if w.pause_after >= 0.75}

    sections: list[Section] = []
    cur_bids: list[str] = []
    sec_start = beats[0].start
    prev_int = beats[0].intensity

    for idx, beat in enumerate(beats):
        gap_from_prev = (beat.start - beats[idx - 1].end) if idx > 0 else 0.0
        near_long_pause = any(abs(beat.start - pt) <= 0.85 for pt in long_pause_times) if idx > 0 else False
        intensity_jump = idx > 0 and abs(beat.intensity - prev_int) >= 0.30
        long_span = (beat.end - sec_start) >= 22.0

        if cur_bids and (gap_from_prev >= 0.70 or near_long_pause or (intensity_jump and len(cur_bids) >= 2) or long_span):
            sections.append(
                Section(
                    id=f"sec_{len(sections) + 1:02d}",
                    start=round(sec_start, 3),
                    end=round(beats[idx - 1].end, 3),
                    beat_ids=list(cur_bids),
                )
            )
            cur_bids = []
            sec_start = beat.start

        cur_bids.append(beat.id)
        prev_int = beat.intensity

    if cur_bids:
        sections.append(
            Section(
                id=f"sec_{len(sections) + 1:02d}",
                start=round(sec_start, 3),
                end=round(beats[-1].end, 3),
                beat_ids=list(cur_bids),
            )
        )
    return sections


def rank_cut_candidates(
    words: list[Word],
    sentences: list[Sentence],
    sections: list[Section],
    average_wpm: float,
) -> list[CutCandidate]:
    """Score candidate cut points across word boundaries and compute pace-aware min_hold/max_hold."""
    if not words:
        return []
    sent_end_times = {round(s.end, 2) for s in sentences}
    sec_start_times = {round(sec.start, 2) for sec in sections[1:]}

    # Faster speaking rate -> tighter shot hold bounds (referencing skills_builtin/pacing.md)
    pace_scale = 155.0 / max(90.0, min(230.0, average_wpm or 155.0))
    min_hold = round(max(1.1, min(2.5, 1.5 * pace_scale)), 2)
    max_hold = round(max(2.6, min(6.0, 3.8 * pace_scale)), 2)

    candidates: list[CutCandidate] = []
    for idx, w in enumerate(words[:-1]):
        cut_t = round(w.end + min(0.08, w.pause_after * 0.4), 3)
        reasons: list[CutReason] = []
        score = 0.0

        if any(abs(w.end - st) <= 0.06 for st in sent_end_times):
            reasons.append("sentence_end")
            score += 0.38
        if w.pause_after > 0.60:
            reasons.append("long_pause")
            score += 0.32
        elif w.pause_after >= 0.25:
            reasons.append("breath")
            score += 0.18

        next_w = words[idx + 1]
        if (w.emphasis - next_w.emphasis) >= 0.18:
            reasons.append("emphasis_drop")
            score += 0.20
        if any(abs(next_w.start - sec_t) <= 0.15 for sec_t in sec_start_times):
            reasons.append("topic_shift")
            score += 0.28

        if reasons and score >= 0.22:
            candidates.append(
                CutCandidate(
                    time=cut_t,
                    score=round(min(1.0, score), 3),
                    reasons=reasons,
                    min_hold=min_hold,
                    max_hold=max_hold,
                )
            )

    candidates.sort(key=lambda c: (-c.score, c.time))
    return candidates


def compute_analysis_stats(words: list[Word], duration: float, intensity_1s: list[float]) -> AnalysisStats:
    """Compute average WPM, 5-second WPM curve, pause class histogram, and speech ratio."""
    dur = max(0.01, duration)
    spoken_s = sum(max(0.0, w.end - w.start) for w in words)
    speech_ratio = round(min(1.0, spoken_s / dur), 3)
    avg_wpm = round((len(words) / (dur / 60.0)), 1) if words else 0.0

    hist: dict[PauseClass, int] = {"micro": 0, "short": 0, "natural": 0, "long": 0}
    for w in words[:-1]:
        hist[classify_pause(w.pause_after)] += 1

    curve: list[WpmPoint] = []
    t = 0.0
    while t < dur - 1e-3:
        w_end = min(dur, t + 5.0)
        span_min = max(1e-4, (w_end - t) / 60.0)
        cnt = sum(1 for w in words if t <= 0.5 * (w.start + w.end) < w_end)
        curve.append(WpmPoint(time=round(t, 2), wpm=round(cnt / span_min, 1)))
        t += 5.0

    return AnalysisStats(
        average_wpm=avg_wpm,
        wpm_curve_5s=curve,
        pause_histogram=hist,
        speech_ratio=speech_ratio,
        intensity_curve_1s=intensity_1s,
    )
