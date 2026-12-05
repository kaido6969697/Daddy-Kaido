"""Chapters from sections: first at 00:00, >=3, >=10s apart, 2-6 word titles."""

from __future__ import annotations

import re
from typing import Any


def build_chapters(sections: list[dict[str, Any]], total_duration: float) -> list[dict[str, str]]:
    """Build chapters list respecting constraints."""
    if not sections:
        return [{"time": "00:00", "title": "Intro"}, {"time": "00:15", "title": "Main Story"}, {"time": "00:30", "title": "Conclusion"}]
    # ensure first at 00:00
    chaps: list[dict[str, str]] = []
    seen_times: set[float] = set()
    for sec in sections:
        t = float(sec.get("start", 0) or 0)
        title = str(sec.get("title") or sec.get("name") or "Section").strip()
        # 2-6 words
        words = title.split()
        if len(words) < 2:
            title = title + " Story"
        if len(words) > 6:
            title = " ".join(words[:6])
        # enforce >=10s gap
        if chaps and t - float(chaps[-1].get("_t", 0)) < 10.0:
            t = float(chaps[-1].get("_t", 0)) + 10.0
        if t > total_duration - 2:
            continue
        chaps.append({"time": format_ts(t), "title": title, "_t": t})  # type: ignore
        if len(chaps) >= 8:
            break
    if not chaps or chaps[0]["time"] != "00:00":
        if chaps:
            chaps[0]["time"] = "00:00"
        else:
            chaps = [{"time": "00:00", "title": "Intro"}]
    # ensure at least 3
    while len(chaps) < 3:
        extra_t = 10.0 * len(chaps)
        if extra_t >= total_duration:
            break
        chaps.append({"time": format_ts(extra_t), "title": f"Part {len(chaps)+1}"})
    # strip helper
    for c in chaps:
        c.pop("_t", None)
    return chaps


def format_ts(sec: float) -> str:
    m = int(sec // 60)
    s = int(sec % 60)
    h = int(m // 60)
    m = m % 60
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def chapters_to_text(chapters: list[dict[str, str]]) -> str:
    return "\n".join(f"{c['time']} - {c['title']}" for c in chapters)
