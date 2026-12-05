"""Needleman-Wunsch phonetic script-to-ASR aligner and 'hear fix' correction rebuilder."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from daddykaido.hear.models import AlignmentReport, VoiceAnalysis, Word
from daddykaido.hear.translit import convert_output_script, phonetic_key

_SENTENCE_END_CHARS = (".", "?", "!", "।", "॥", "…")


@dataclass
class ScriptToken:
    """Single word parsed from a user script preserving punctuation and paragraph/sentence boundary hints."""

    text: str
    key: str
    ends_sentence: bool = False
    ends_paragraph: bool = False


def extract_initial_prompt(script_text: str, max_chars: int = 200) -> str:
    """Return the first ~200 cleaned characters of the script to prime Whisper vocabulary."""
    compact = " ".join(script_text.strip().split())
    if len(compact) <= max_chars:
        return compact
    clipped = compact[:max_chars]
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return clipped


def tokenize_script(script_text: str) -> list[ScriptToken]:
    """Tokenize plain-text script handling '.', '?', '!', '...', '।', and blank/line breaks as sentence hints."""
    tokens: list[ScriptToken] = []
    raw_lines = script_text.splitlines()
    for line_idx, raw_line in enumerate(raw_lines):
        line = raw_line.strip()
        if not line:
            if tokens:
                tokens[-1].ends_sentence = True
                tokens[-1].ends_paragraph = True
            continue
        words_in_line = line.split()
        for w_i, raw_word in enumerate(words_in_line):
            cleaned_punct = raw_word.rstrip("\"'”’)]}")
            ends_sent = cleaned_punct.endswith(_SENTENCE_END_CHARS) or cleaned_punct.endswith("...")
            pkey = phonetic_key(raw_word)
            if not pkey:
                if ends_sent and tokens:
                    tokens[-1].ends_sentence = True
                continue
            is_line_end = w_i == len(words_in_line) - 1
            next_blank = (line_idx + 1 < len(raw_lines)) and (not raw_lines[line_idx + 1].strip())
            tokens.append(
                ScriptToken(
                    text=raw_word,
                    key=pkey,
                    ends_sentence=ends_sent or (is_line_end and next_blank),
                    ends_paragraph=is_line_end and next_blank,
                )
            )
    if tokens:
        tokens[-1].ends_sentence = True
    return tokens


def _char_similarity(a: str, b: str) -> float:
    """Fast character-bigram Dice similarity in [0.0, 1.0] for near-homophone matching."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) == 1 or len(b) == 1:
        return 1.0 if a[0] == b[0] else 0.0
    bg_a = {a[i : i + 2] for i in range(len(a) - 1)}
    bg_b = {b[i : i + 2] for i in range(len(b) - 1)}
    overlap = len(bg_a & bg_b)
    return (2.0 * overlap) / (len(bg_a) + len(bg_b))


def _pair_score(key_s: str, key_a: str) -> float:
    if not key_s or not key_a:
        return -2.0
    if key_s == key_a:
        return 3.0
    sim = _char_similarity(key_s, key_a)
    if sim >= 0.65:
        return 2.0 * sim
    if key_s[0] == key_a[0] and sim >= 0.45:
        return 0.8
    return -1.5


def align_script_to_asr(
    script_text: str,
    asr_words: list[Word],
    audio_duration: float,
    output_script: str = "as_asr",
) -> tuple[list[Word], AlignmentReport, set[str]]:
    """Align script tokens to ASR words via Needleman-Wunsch DP on phonetic keys.

    Returns (aligned_words, alignment_report, sentence_end_word_ids).
    - Matched pairs keep script spelling + ASR timing (source='script').
    - Unmatched script words receive interpolated timing between neighbors (source='interpolated').
    - Extra ASR words (fillers, repeats, ad-libs) are kept with source='asr' and flagged.
    """
    s_tokens = tokenize_script(script_text)
    if not s_tokens:
        return list(asr_words), AlignmentReport(used_script=False), set()

    m = len(s_tokens)
    n = len(asr_words)
    asr_keys = [phonetic_key(w.text) for w in asr_words]
    gap_penalty = -1.0

    # DP matrix (m+1) x (n+1): 0=diag, 1=up (script only / interpolated), 2=left (extra ASR)
    scores = [[0.0] * (n + 1) for _ in range(m + 1)]
    moves = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        scores[i][0] = i * gap_penalty
        moves[i][0] = 1
    for j in range(1, n + 1):
        scores[0][j] = j * gap_penalty
        moves[0][j] = 2

    for i in range(1, m + 1):
        sk = s_tokens[i - 1].key
        row_prev = scores[i - 1]
        row_curr = scores[i]
        m_row = moves[i]
        for j in range(1, n + 1):
            diag = row_prev[j - 1] + _pair_score(sk, asr_keys[j - 1])
            up = row_prev[j] + gap_penalty
            left = row_curr[j - 1] + gap_penalty
            if diag >= up and diag >= left:
                row_curr[j] = diag
                m_row[j] = 0
            elif up >= left:
                row_curr[j] = up
                m_row[j] = 1
            else:
                row_curr[j] = left
                m_row[j] = 2

    ops: list[tuple[str, int | None, int | None]] = []
    i, j = m, n
    while i > 0 or j > 0:
        mv = moves[i][j] if (i > 0 and j > 0) else (1 if i > 0 else 2)
        if mv == 0:
            pair_sc = _pair_score(s_tokens[i - 1].key, asr_keys[j - 1])
            if pair_sc > 0.0:
                ops.append(("match", i - 1, j - 1))
            else:
                ops.append(("extra_asr", None, j - 1))
                ops.append(("interp_script", i - 1, None))
            i -= 1
            j -= 1
        elif mv == 1:
            ops.append(("interp_script", i - 1, None))
            i -= 1
        else:
            ops.append(("extra_asr", None, j - 1))
            j -= 1
    ops.reverse()

    out_words: list[Word] = []
    pending_interp_indices: list[tuple[int, ScriptToken]] = []
    sentence_end_ids: set[str] = set()
    matched_count = 0
    interp_count = 0
    extra_count = 0
    uncertain_spans: list[dict[str, Any]] = []

    def _flush_interpolated(left_t: float, right_t: float) -> None:
        nonlocal interp_count
        if not pending_interp_indices:
            return
        k = len(pending_interp_indices)
        span = max(0.04 * k, right_t - left_t)
        step = span / k
        span_start = round(left_t, 3)
        for idx_p, (_, stok) in enumerate(pending_interp_indices):
            ws = round(left_t + idx_p * step, 3)
            we = round(min(max(audio_duration, ws + 0.04), left_t + (idx_p + 1) * step), 3)
            formatted_txt = convert_output_script(stok.text, output_script)
            w_obj = Word(
                text=formatted_txt,
                start=ws,
                end=max(ws + 0.02, we),
                confidence=0.5,
                source="interpolated",
            )
            out_words.append(w_obj)
            if stok.ends_sentence:
                sentence_end_ids.add(w_obj.id)
            interp_count += 1
        uncertain_spans.append(
            {
                "start": span_start,
                "end": round(left_t + span, 3),
                "reason": "interpolated_unmatched_script_words",
                "words": [st.text for _, st in pending_interp_indices],
            }
        )
        pending_interp_indices.clear()

    for op_kind, s_idx, a_idx in ops:
        if op_kind == "interp_script" and s_idx is not None:
            pending_interp_indices.append((s_idx, s_tokens[s_idx]))
        elif op_kind == "match" and s_idx is not None and a_idx is not None:
            aw = asr_words[a_idx]
            prev_end = out_words[-1].end if out_words else 0.0
            _flush_interpolated(prev_end, max(prev_end + 0.04, aw.start))
            stok = s_tokens[s_idx]
            formatted_txt = convert_output_script(stok.text, output_script)
            merged_w = aw.model_copy(update={"text": formatted_txt, "source": "script"})
            out_words.append(merged_w)
            if stok.ends_sentence:
                sentence_end_ids.add(merged_w.id)
            matched_count += 1
        elif op_kind == "extra_asr" and a_idx is not None:
            aw = asr_words[a_idx]
            prev_end = out_words[-1].end if out_words else 0.0
            _flush_interpolated(prev_end, max(prev_end + 0.04, aw.start))
            formatted_txt = convert_output_script(aw.text, output_script)
            extra_w = aw.model_copy(update={"text": formatted_txt, "source": "asr"})
            out_words.append(extra_w)
            extra_count += 1

    if pending_interp_indices:
        prev_end = out_words[-1].end if out_words else 0.0
        _flush_interpolated(prev_end, max(prev_end + 0.25, audio_duration))

    pct = round((matched_count / max(1, len(s_tokens))) * 100.0, 2)
    report = AlignmentReport(
        used_script=True,
        percent_matched=pct,
        matched_words=matched_count,
        interpolated_words=interp_count,
        extra_asr_words=extra_count,
        uncertain_spans=uncertain_spans,
    )
    return out_words, report, sentence_end_ids


def apply_word_corrections(
    analysis: VoiceAnalysis,
    corrections: dict[str, str],
) -> tuple[VoiceAnalysis, int]:
    """Update word texts by word_id from a user corrections map without re-running ASR."""
    updated_words: list[Word] = []
    changed = 0
    for w in analysis.words:
        if w.id in corrections:
            new_txt = str(corrections[w.id]).strip()
            if new_txt:
                updated_words.append(w.model_copy(update={"text": new_txt, "source": "script"}))
                changed += 1
                continue
            # Empty string deletes a misrecognized filler/ghost token
            changed += 1
            continue
        updated_words.append(w)

    cloned = analysis.model_copy(deep=True)
    cloned.words = updated_words
    return cloned, changed
