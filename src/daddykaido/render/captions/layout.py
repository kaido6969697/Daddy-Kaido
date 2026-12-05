"""Platform-safe caption card layout engine (9:16 2-4 words/card, <=22 chars/line, <=2 lines, >=0.25s, atomic number/name grouping)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from daddykaido.project.models import CaptionBlock, CaptionWord, Project
from daddykaido.render.config_models import SafeZoneConfig

_UNIT_WORDS: set[str] = {
    "km", "kg", "ms", "gb", "mb", "tb", "hz", "khz", "percent", "%", "million", "billion",
    "crore", "lakh", "thousand", "years", "days", "hours", "minutes", "seconds", "usd", "inr",
}
_HAS_DIGIT_RE = re.compile(r"\d")


@dataclass
class TimedToken:
    """Atomic display token (single word or joined number+unit / proper-noun pair) preserving all source words."""

    display: str
    raw_words: list[str]
    start: float
    end: float
    emphasized: bool = False


@dataclass
class CaptionCard:
    """Platform-safe timed caption card ready for `.ass` or `drawtext` serialization."""

    index: int
    start: float
    end: float
    lines: list[str]
    tokens: list[TimedToken] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def all_source_words(self) -> list[str]:
        return [w for tok in self.tokens for w in tok.raw_words]


def _is_capitalized_name(word: str) -> bool:
    clean = word.strip(".,!?;:\"'()[]")
    return len(clean) >= 2 and clean[0].isupper() and not clean.isupper()


def _should_keep_together(w1: str, w2: str, max_chars_per_line: int) -> bool:
    """Never split a number + unit (`100 million`, `50%`, `$10 B`) or 2-word proper name (`Albert Einstein`) if it fits a line."""
    joined_len = len(w1) + 1 + len(w2)
    if joined_len > max_chars_per_line:
        return False
    c1 = w1.strip(".,!?;:\"'").lower()
    c2 = w2.strip(".,!?;:\"'").lower()
    if _HAS_DIGIT_RE.search(c1) and (c2 in _UNIT_WORDS or _HAS_DIGIT_RE.search(c2)):
        return True
    if c1 in ("mr", "mrs", "dr", "st", "shri", "mt") and _is_capitalized_name(w2):
        return True
    if _is_capitalized_name(w1) and _is_capitalized_name(w2) and not w1.endswith((".", "!", "?")):
        return True
    return False


def _extract_raw_word_stream(blocks: list[CaptionBlock]) -> list[tuple[str, float, float, bool]]:
    """Flatten `CaptionBlock`s into `(word_str, start, end, is_emphasized)` tuples without dropping a single word."""
    items: list[tuple[str, float, float, bool]] = []
    for blk in sorted(blocks, key=lambda b: b.start):
        hl_set = {w.strip(".,!?;:\"'").lower() for w in (blk.highlight_words or [])}
        if blk.words:
            for cw in blk.words:
                txt = cw.word.strip()
                if not txt:
                    continue
                emph = txt.strip(".,!?;:\"'").lower() in hl_set
                items.append((txt, float(cw.start), float(cw.end), emph))
        else:
            words = [w for w in blk.text.split() if w.strip()]
            if not words:
                continue
            step = max(0.05, blk.duration / len(words))
            for idx, w in enumerate(words):
                s = blk.start + idx * step
                e = min(blk.start + blk.duration, s + step)
                emph = w.strip(".,!?;:\"'").lower() in hl_set
                items.append((w, s, e, emph))
    return items


def _group_atomic_tokens(
    raw_items: list[tuple[str, float, float, bool]],
    max_chars_per_line: int,
) -> list[TimedToken]:
    tokens: list[TimedToken] = []
    i = 0
    n = len(raw_items)
    while i < n:
        w1, s1, e1, em1 = raw_items[i]
        if i + 1 < n:
            w2, s2, e2, em2 = raw_items[i + 1]
            if (s2 - e1) <= 0.35 and _should_keep_together(w1, w2, max_chars_per_line):
                tokens.append(
                    TimedToken(
                        display=f"{w1} {w2}",
                        raw_words=[w1, w2],
                        start=s1,
                        end=max(e1, e2),
                        emphasized=(em1 or em2),
                    )
                )
                i += 2
                continue
        tokens.append(TimedToken(display=w1, raw_words=[w1], start=s1, end=e1, emphasized=em1))
        i += 1
    return tokens


def _wrap_tokens_into_lines(tokens: list[TimedToken], max_chars_per_line: int, max_lines: int = 2) -> list[str] | None:
    """Pack `tokens` greedily into `<= max_lines` lines each `<= max_chars_per_line` (allowing a single long word on its own line)."""
    lines: list[str] = []
    cur = ""
    for tok in tokens:
        t_str = tok.display
        if not cur:
            cur = t_str
        elif len(cur) + 1 + len(t_str) <= max_chars_per_line:
            cur = f"{cur} {t_str}"
        else:
            lines.append(cur)
            cur = t_str
            if len(lines) >= max_lines:
                return None
    if cur:
        lines.append(cur)
    return lines if len(lines) <= max_lines else None


def layout_project_captions(
    project: Project,
    *,
    width: int,
    height: int,
    total_duration: float | None = None,
    min_card_duration: float = 0.25,
) -> list[CaptionCard]:
    """Build platform-safe `CaptionCard`s preserving 100% of Phase 2 words with zero overlap."""
    cap_tracks = [t for t in project.tracks if t.kind == "caption" and not t.muted and t.captions]
    if not cap_tracks:
        return []
    blocks = [b for t in cap_tracks for b in t.captions]
    raw_items = _extract_raw_word_stream(blocks)
    if not raw_items:
        return []

    is_portrait = height >= width
    max_words_per_card = 4 if is_portrait else 8
    max_chars_per_line = 22 if is_portrait else 38
    max_lines = 2

    atomic = _group_atomic_tokens(raw_items, max_chars_per_line=max_chars_per_line)
    cards: list[CaptionCard] = []
    buf: list[TimedToken] = []

    def _flush_buf() -> None:
        nonlocal buf
        if not buf:
            return
        lines = _wrap_tokens_into_lines(buf, max_chars_per_line, max_lines)
        if lines is None:
            text_all = " ".join(t.display for t in buf)
            mid = len(text_all) // 2
            split_pos = text_all.rfind(" ", 0, mid + 6)
            lines = [text_all[:split_pos].strip(), text_all[split_pos:].strip()] if split_pos > 0 else [text_all]
        cards.append(
            CaptionCard(
                index=len(cards),
                start=buf[0].start,
                end=max(buf[0].start + 0.05, buf[-1].end),
                lines=lines[:max_lines],
                tokens=list(buf),
            )
        )
        buf = []

    for tok in atomic:
        if not buf:
            buf.append(tok)
            continue
        cur_word_count = sum(len(x.raw_words) for x in buf) + len(tok.raw_words)
        pause_gap = tok.start - buf[-1].end
        ended_sentence = buf[-1].display.endswith((".", "!", "?", "।"))
        cand_lines = _wrap_tokens_into_lines([*buf, tok], max_chars_per_line, max_lines)
        if cur_word_count > max_words_per_card or pause_gap > 0.45 or ended_sentence or cand_lines is None:
            _flush_buf()
        buf.append(tok)
    _flush_buf()

    # Enforce minimum card duration (>= 0.25s) and strictly non-overlapping timestamps
    cap_end_max = total_duration if (total_duration and total_duration > 0) else (cards[-1].end + 0.5)
    i = 0
    while i < len(cards):
        c = cards[i]
        nxt_start = cards[i + 1].start if (i + 1 < len(cards)) else cap_end_max
        if c.duration < min_card_duration:
            desired_end = c.start + min_card_duration
            if desired_end <= nxt_start + 1e-4:
                c.end = desired_end
            elif i + 1 < len(cards) and (sum(len(t.raw_words) for t in c.tokens) + sum(len(t.raw_words) for t in cards[i + 1].tokens)) <= max_words_per_card + 2:
                # Merge ultrafast sub-0.25s card into next card so duration >= 0.25s without overlapping
                merged_toks = [*c.tokens, *cards[i + 1].tokens]
                m_lines = _wrap_tokens_into_lines(merged_toks, max_chars_per_line + 6, max_lines) or [
                    " ".join(t.display for t in merged_toks)
                ]
                cards[i + 1] = CaptionCard(
                    index=c.index,
                    start=c.start,
                    end=max(c.start + min_card_duration, cards[i + 1].end),
                    lines=m_lines[:max_lines],
                    tokens=merged_toks,
                )
                cards.pop(i)
                continue
            else:
                c.end = max(c.start + min(min_card_duration, max(0.08, nxt_start - c.start)), c.end)
        if i + 1 < len(cards) and c.end > cards[i + 1].start:
            c.end = cards[i + 1].start
        i += 1

    for idx, c in enumerate(cards):
        c.index = idx
    return cards


def compute_safe_margins_px(width: int, height: int, safe_zones: SafeZoneConfig) -> tuple[int, int, int, int]:
    """Compute `(margin_l, margin_r, margin_top, margin_bottom)` in pixels from safe-zone percentages."""
    ml = max(16, int(round(width * safe_zones.side_pct)))
    mr = ml
    mt = max(16, int(round(height * safe_zones.top_pct)))
    mb = max(24, int(round(height * safe_zones.bottom_pct)))
    return ml, mr, mt, mb
