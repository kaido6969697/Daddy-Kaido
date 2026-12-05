"""Silence, breath, and configurable multilingual filler detection, Phase-1 cleanup plan, and TimeMap audio export."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from daddykaido.hear.models import TimeAnchor, TimeMap, Word
from daddykaido.hear.prep import write_mono_wav16k
from daddykaido.hear.translit import phonetic_key

DEFAULT_FILLERS_BY_LANG: dict[str, list[str]] = {
    "en": ["um", "uh", "erm", "uhh", "umm", "hmm", "hm"],
    "hi": ["अं", "उम", "हम्म", "मतलब", "यानी", "aa", "aah", "matlab", "yaani", "hmm", "umm"],
    "ur": ["ام", "ہمم", "مطلب", "یعنی", "matlab", "yaani", "hmm"],
}


def load_filler_keys(language: str = "auto", custom_filler_file: Path | None = None) -> set[str]:
    """Build normalized phonetic keys for spoken fillers from built-in lists plus optional YAML/text file."""
    raw_items: list[str] = []
    if language in ("", "auto"):
        for vals in DEFAULT_FILLERS_BY_LANG.values():
            raw_items.extend(vals)
    else:
        raw_items.extend(DEFAULT_FILLERS_BY_LANG.get("en", []))
        raw_items.extend(DEFAULT_FILLERS_BY_LANG.get(language[:2].lower(), []))

    if custom_filler_file is not None and Path(custom_filler_file).expanduser().is_file():
        loaded = yaml.safe_load(Path(custom_filler_file).expanduser().read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            for vals in loaded.values():
                if isinstance(vals, list):
                    raw_items.extend(str(x) for x in vals)
        elif isinstance(loaded, list):
            raw_items.extend(str(x) for x in loaded)

    return {phonetic_key(tok) for tok in raw_items if phonetic_key(tok)}


def tag_filler_words(
    words: list[Word],
    language: str = "auto",
    custom_filler_file: Path | None = None,
) -> list[Word]:
    """Flag isolated hesitation/filler tokens (note: 'matlab' is only flagged when surrounded by pauses or extra ASR)."""
    filler_keys = load_filler_keys(language=language, custom_filler_file=custom_filler_file)
    contextual_keys = {phonetic_key("matlab"), phonetic_key("yaani")}
    tagged: list[Word] = []

    for w in words:
        pk = phonetic_key(w.text)
        is_fil = False
        if pk in filler_keys:
            if pk in contextual_keys:
                # Only treat discourse words like 'matlab' as filler when unscripted or pause-isolated
                is_fil = (w.source == "asr") and (w.pause_before >= 0.18 or w.pause_after >= 0.18)
            else:
                is_fil = w.source != "script"
        tagged.append(w.model_copy(update={"is_filler": is_fil}))
    return tagged


def detect_silences_and_breaths(
    words: list[Word],
    samples: np.ndarray,
    sample_rate: int = 16000,
    noise_floor_db: float = -60.0,
    pause_threshold_s: float = 0.55,
) -> list[dict[str, Any]]:
    """Identify inter-word silence and audible breath spans exceeding pause_threshold_s."""
    spans: list[dict[str, Any]] = []
    if not words:
        return spans

    total_dur = len(samples) / float(max(1, sample_rate)) if len(samples) > 0 else (words[-1].end if words else 0.0)
    boundaries: list[tuple[float, float]] = []
    if words[0].start >= pause_threshold_s:
        boundaries.append((0.0, words[0].start))
    for idx in range(len(words) - 1):
        gap = words[idx + 1].start - words[idx].end
        if gap >= pause_threshold_s:
            boundaries.append((words[idx].end, words[idx + 1].start))
    if total_dur - words[-1].end >= pause_threshold_s:
        boundaries.append((words[-1].end, total_dur))

    for g0, g1 in boundaries:
        i0 = max(0, int(round(g0 * sample_rate)))
        i1 = min(len(samples), max(i0 + 1, int(round(g1 * sample_rate))))
        rms_db = -75.0
        if len(samples) > 0 and i1 > i0:
            seg = samples[i0:i1]
            rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
            rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 2)
        kind = "breath" if (noise_floor_db + 5.0 <= rms_db <= -26.0) else "silence"
        spans.append(
            {
                "kind": kind,
                "start": round(g0, 3),
                "end": round(g1, 3),
                "duration": round(g1 - g0, 3),
                "rms_db": rms_db,
            }
        )
    return spans


def build_cleanup_commands_plan(
    words: list[Word],
    silence_spans: list[dict[str, Any]],
    audio_clip_id: str = "vo_clip",
    target_pause_s: float = 0.35,
) -> list[dict[str, Any]]:
    """Produce a non-destructive, reviewable Phase-1 commands JSON plan (never applied silently).

    Emits timeline markers for detected fillers and long pauses/breaths plus split_clip/ripple_delete
    suggestions processed from end-to-start so timestamps stay aligned if the user chooses to apply it.
    """
    plan: list[dict[str, Any]] = []

    for w in words:
        if w.is_filler:
            plan.append(
                {
                    "command": "add_marker",
                    "args": {
                        "time": round(w.start, 3),
                        "label": f"Filler candidate: '{w.text}' ({w.end - w.start:.2f}s)",
                        "type": "cleanup_filler",
                    },
                }
            )

    # Sort long pauses right-to-left so optional split + ripple_delete operations preserve earlier timestamps
    excess_spans = [sp for sp in silence_spans if float(sp["duration"]) > target_pause_s + 0.15]
    for idx, sp in enumerate(sorted(excess_spans, key=lambda x: float(x["start"]), reverse=True)):
        trim_from = round(float(sp["start"]) + target_pause_s, 3)
        trim_to = round(float(sp["end"]), 3)
        if trim_to - trim_from < 0.08:
            continue
        gap_id = f"vo_gap_{idx + 1:03d}"
        tail_id = f"vo_tail_{idx + 1:03d}"
        plan.extend(
            [
                {
                    "command": "split_clip",
                    "args": {"clip_id": audio_clip_id, "split_time": trim_to, "new_clip_id": tail_id},
                },
                {
                    "command": "split_clip",
                    "args": {"clip_id": audio_clip_id, "split_time": trim_from, "new_clip_id": gap_id},
                },
                {
                    "command": "ripple_delete",
                    "args": {"clip_id": gap_id},
                },
            ]
        )
    return plan


def build_clean_audio_and_timemap(
    samples: np.ndarray,
    words: list[Word],
    sample_rate: int = 16000,
    pause_threshold_s: float = 0.55,
    target_pause_s: float = 0.35,
    crossfade_ms: float = 20.0,
    output_wav: Path | None = None,
) -> TimeMap:
    """Shorten inter-word pauses > pause_threshold_s down to target_pause_s with raised-cosine crossfades, returning TimeMap."""
    orig_dur = round(len(samples) / float(max(1, sample_rate)), 4)
    if len(samples) == 0 or not words:
        return TimeMap(
            original_duration=orig_dur,
            cleaned_duration=orig_dur,
            anchors=[TimeAnchor(orig_start=0.0, orig_end=orig_dur, clean_start=0.0, clean_end=orig_dur)] if orig_dur > 0 else [],
        )

    # Partition [0, orig_dur] into alternating kept speech/short-pause spans and compressed pause spans
    intervals: list[tuple[float, float, float]] = []  # (orig_start, orig_end, target_dur)
    cursor = 0.0
    for idx in range(len(words) - 1):
        gap_start = words[idx].end
        gap_end = words[idx + 1].start
        gap_dur = gap_end - gap_start
        if gap_dur > pause_threshold_s and gap_start > cursor:
            intervals.append((cursor, gap_start, gap_start - cursor))
            intervals.append((gap_start, gap_end, target_pause_s))
            cursor = gap_end
    if orig_dur > cursor:
        tail_gap_start = words[-1].end
        if orig_dur - tail_gap_start > pause_threshold_s and tail_gap_start >= cursor:
            if tail_gap_start > cursor:
                intervals.append((cursor, tail_gap_start, tail_gap_start - cursor))
            intervals.append((tail_gap_start, orig_dur, target_pause_s))
        else:
            intervals.append((cursor, orig_dur, orig_dur - cursor))

    xfade_n = max(1, int(round((crossfade_ms / 1000.0) * sample_rate)))
    anchors: list[TimeAnchor] = []
    out_chunks: list[np.ndarray] = []
    clean_cursor = 0.0

    for o0, o1, tgt_dur in intervals:
        s0 = max(0, int(round(o0 * sample_rate)))
        n_target = max(1, int(round(tgt_dur * sample_rate)))
        s1 = min(len(samples), s0 + n_target)
        piece = samples[s0:s1].copy()
        if len(piece) < n_target:
            piece = np.pad(piece, (0, n_target - len(piece)))

        if output_wav is not None:
            if out_chunks and len(out_chunks[-1]) >= xfade_n and len(piece) >= xfade_n:
                fade_out = np.linspace(1.0, 0.0, xfade_n, dtype=np.float32)
                fade_in = np.linspace(0.0, 1.0, xfade_n, dtype=np.float32)
                blended = out_chunks[-1][-xfade_n:] * fade_out + piece[:xfade_n] * fade_in
                out_chunks[-1] = np.concatenate([out_chunks[-1][:-xfade_n], blended])
                piece = piece[xfade_n:]
            out_chunks.append(piece)

        actual_clean_span = round(tgt_dur, 4)
        anchors.append(
            TimeAnchor(
                orig_start=round(o0, 4),
                orig_end=round(o1, 4),
                clean_start=round(clean_cursor, 4),
                clean_end=round(clean_cursor + actual_clean_span, 4),
            )
        )
        clean_cursor += actual_clean_span

    if output_wav is not None and out_chunks:
        rendered = np.concatenate(out_chunks)
        write_mono_wav16k(rendered, output_wav, sample_rate=sample_rate)

    return TimeMap(
        original_duration=orig_dur,
        cleaned_duration=round(clean_cursor, 4),
        anchors=anchors,
    )
