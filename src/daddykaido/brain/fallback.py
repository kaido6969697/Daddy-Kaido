"""Complete deterministic NO-LLM story, style, and shot planner (RAKE-like keywords + 320-word Hinglish glossary)."""

from __future__ import annotations

import re
from pathlib import Path

from daddykaido.brain.models import (
    BlueprintSection,
    CameraMotion,
    EmotionalArcPoint,
    FallbackStep,
    KeyEntity,
    Orientation,
    SectionStrategy,
    Shot,
    ShotPlan,
    ShotQueries,
    ShotType,
    StoryBlueprint,
    VideoFormat,
    VisualStrategyPlan,
    infer_produced_by,
)
from daddykaido.brain.style.bible import ExtendedStyleBible, pick_preset_for_niche
from daddykaido.hear.models import VoiceAnalysis, Word
from daddykaido.hear.translit import contains_devanagari, devanagari_to_roman

_HERE = Path(__file__).resolve().parent
_NUMBER_RE = re.compile(r"(?:\b\d+(?:\.\d+)?%|\b(?:18|19|20)\d{2}\b|\b\d{2,}\b|[$₹€£]\s*\d+)")
_PLACE_HINTS = {
    "india", "bharat", "delhi", "mumbai", "jaipur", "america", "usa", "london", "china",
    "japan", "europe", "russia", "dubai", "ocean", "himalaya", "world", "city", "country",
}
_MOTIONS: list[CameraMotion] = ["push_in", "drift", "pull_out", "pan_right", "pan_left", "static"]
_SAFE_STOCK_POOL: list[str] = [
    "hourglass sand falling macro", "chess piece wooden board", "blacksmith hammering glowing steel",
    "aerial city highway night", "watchmaker gears tweezers closeup", "ocean waves crashing rocks",
    "compass needle antique map", "flashlight beam dusty archive", "raindrops hitting glass window",
    "mountain ridge golden sunrise", "printing press newspapers rolling", "server rack blinking lights",
    "sprinter blocks stadium track", "candle flame dark room", "diverging forest path mist",
    "magnifying glass vintage document",
]


def load_stopwords() -> set[str]:
    """Load English + Hinglish + Devanagari stopwords from plain-text file."""
    words: set[str] = set()
    path = _HERE / "stopwords_en_hi.txt"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                words.update(t.lower() for t in re.split(r"[\s,]+", s) if t)
    return words


def load_hinglish_glossary() -> dict[str, str]:
    """Load 300+ Hinglish/Devanagari -> concrete English visual noun phrases."""
    mapping: dict[str, str] = {}
    path = _HERE / "hinglish_glossary.txt"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and ":" in s:
                k, v = (part.strip() for part in s.split(":", 1))
                if k and v:
                    mapping[k.lower()] = v
                    if contains_devanagari(k):
                        mapping[devanagari_to_roman(k).lower()] = v
    return mapping


def _extract_entities_and_numbers(analysis: VoiceAnalysis) -> tuple[list[KeyEntity], list[str]]:
    entities, seen_ent, facts = [], set(), []
    for sent in analysis.sentences:
        for num_m in _NUMBER_RE.findall(sent.text):
            fact = f"{num_m} ({sent.text[:60].strip()})"
            if fact not in facts:
                facts.append(fact)
    for idx, w in enumerate(analysis.words):
        clean = re.sub(r"[^\w]", "", w.text)
        low = clean.lower()
        if not clean or low in seen_ent:
            continue
        if re.match(r"^(?:18|19|20)\d{2}$", clean):
            seen_ent.add(low)
            entities.append(KeyEntity(name=clean, kind="date", first_time=w.start))
        elif low in _PLACE_HINTS:
            seen_ent.add(low)
            entities.append(KeyEntity(name=clean.title(), kind="place", first_time=w.start))
        elif idx > 0 and clean[0].isupper() and len(clean) >= 4 and analysis.words[idx - 1].pause_after < 0.3:
            seen_ent.add(low)
            entities.append(KeyEntity(name=clean, kind="person", first_time=w.start))
    return entities[:15], facts[:12]


def extract_english_visual_queries(
    text: str, glossary: dict[str, str], stopwords: set[str], used_queries: set[str], seed_idx: int = 0
) -> tuple[str, list[str]]:
    """RAKE-like keyword + Hinglish-glossary translator producing a unique primary + 3 ranked English queries."""
    candidates: list[str] = []
    tokens = re.findall(r"[\w\u0900-\u097f]+", text)
    for tok in tokens:
        low = tok.lower()
        rom = devanagari_to_roman(low).lower() if contains_devanagari(low) else low
        for probe in (low, rom, rom.rstrip("aeo")):
            if probe in glossary and glossary[probe] not in candidates:
                candidates.append(glossary[probe])

    en_phrase, en_scored = [], []
    for tok in tokens:
        low = tok.lower()
        if not contains_devanagari(tok) and low.isalpha() and len(low) >= 3 and low not in stopwords and low not in glossary:
            en_phrase.append(low)
        elif en_phrase:
            en_scored.append(" ".join(en_phrase[:3]))
            en_phrase = []
    if en_phrase:
        en_scored.append(" ".join(en_phrase[:3]))

    for ph in en_scored:
        wn = len(ph.split())
        padded = f"{ph} close up detail" if wn == 1 else (f"{ph} cinematic shot" if wn == 2 else ph)
        trimmed = " ".join(padded.split()[:5])
        if trimmed not in candidates:
            candidates.append(trimmed)

    for offset in range(len(_SAFE_STOCK_POOL)):
        pool_q = _SAFE_STOCK_POOL[(seed_idx + offset) % len(_SAFE_STOCK_POOL)]
        if pool_q not in candidates:
            candidates.append(pool_q)
        if len(candidates) >= 6:
            break

    primary = " ".join(next((q for q in candidates if q.lower() not in used_queries), f"{candidates[0]} detail {seed_idx + 1}").split()[:5])
    used_queries.add(primary.lower())
    alternates = [q for q in candidates if q.lower() != primary.lower()][:3]
    while len(alternates) < 3:
        alternates.append(_SAFE_STOCK_POOL[(seed_idx + len(alternates) + 3) % len(_SAFE_STOCK_POOL)])
    return primary, alternates


def infer_niche_offline(text: str, explicit_niche: str = "") -> str:
    """Infer video niche from transcript keywords when no LLM is used."""
    if explicit_niche and explicit_niche not in ("all", "general", ""):
        return explicit_niche
    low = text.lower()
    for label, kws in (
        ("finance", ("money", "paisa", "invest", "inflation", "bank", "market", "wealth", "rupee", "dollar")),
        ("history", ("history", "itihas", "ancient", "empire", "king", "raja", "war", "century")),
        ("science", ("science", "vigyan", "space", "planet", "quantum", "brain", "physics", "biology")),
        ("tech", ("code", "software", "algorithm", "phone", "computer", "internet", "startup")),
        ("crime", ("murder", "crime", "police", "detective", "mystery", "disappeared", "case")),
        ("motivational", ("discipline", "focus", "habit", "mehnat", "success", "goal", "mindset")),
    ):
        if any(k in low for k in kws):
            return label
    return "documentary"


def build_blueprint_fallback(analysis: VoiceAnalysis, niche_hint: str = "", user_brief: str = "") -> StoryBlueprint:
    """Construct a complete, validated StoryBlueprint deterministically without any LLM."""
    full_text = " ".join(s.text for s in analysis.sentences) or " ".join(w.text for w in analysis.words)
    niche = infer_niche_offline(f"{niche_hint} {user_brief} {full_text}", niche_hint)
    first_sent = analysis.sentences[0].text if analysis.sentences else (full_text[:110] or "Voiceover narrative.")
    lang = "hi" if contains_devanagari(full_text) and analysis.language.detected_language == "hi" else analysis.language.detected_language
    entities, facts = _extract_entities_and_numbers(analysis)

    bp_sections = [
        BlueprintSection(
            id=sec.id, start=sec.start, end=sec.end,
            purpose=("hook" if i == 0 else ("payoff" if i == len(analysis.sections) - 1 else f"part_{i + 1}")),
            key_message=next((s.text[:120] for s in analysis.sentences if s.start >= sec.start - 0.1 and s.end <= sec.end + 0.1), first_sent[:120]),
        )
        for i, sec in enumerate(analysis.sections)
    ] or [BlueprintSection(id="sec_01", start=0.0, end=max(1.0, analysis.audio.duration), purpose="main", key_message=first_sent[:120])]

    arc = [EmotionalArcPoint(time=round(b.start, 2), feeling=b.label, intensity=round(min(1.0, max(0.2, b.intensity)), 2)) for b in analysis.beats[:8]] or [
        EmotionalArcPoint(time=0.0, feeling="curious", intensity=0.7)
    ]
    risks = [f"Long pause ({w.pause_after:.2f}s) after '{w.text}' at {w.end:.2f}s" for w in analysis.words if w.pause_after > 0.75][:5]
    return StoryBlueprint(
        logline=user_brief.strip() or f"{niche.title()} breakdown: {devanagari_to_roman(first_sent)[:120]}",
        niche=niche, audience=f"{niche} viewers", tone="focused editorial", language_of_narration=lang,
        emotional_arc=arc, hook_analysis=f"Opens with: {devanagari_to_roman(first_sent)[:100]}", sections=bp_sections,
        key_entities=entities, key_numbers_and_facts=facts, claims_needing_visual_proof=facts[:6], retention_risks=risks,
    )


def build_strategy_fallback(blueprint: StoryBlueprint, fmt: VideoFormat = "short") -> VisualStrategyPlan:
    """Build deterministic per-section pacing and shot-type strategies without an LLM."""
    base_pace = 2.4 if fmt == "short" else 4.2
    return VisualStrategyPlan(
        strategies=[
            SectionStrategy(
                section_id=sec.id, visual_approach="Concrete English B-roll alternated with data/text proof cards",
                pacing_target_s=round(max(1.6, base_pace - 0.5) if i == 0 else base_pace, 2),
                intensity=0.82 if i == 0 else 0.65,
                hook_handling="Cut before 2.0s pattern interrupt" if i == 0 else "Match sentence breath cuts",
                preferred_shot_types=["stock_video", "number_counter", "stock_image", "text_card"],
            )
            for i, sec in enumerate(blueprint.sections)
        ]
    )


def _choose_rule_shot_type(text: str, idx: int, prev_types: list[ShotType]) -> ShotType:
    low = text.lower()
    chosen: ShotType = "number_counter" if _NUMBER_RE.search(text) else (
        "quote_card" if ('"' in text or "said" in low or "kaha" in low) else (
            "map" if any(p in low for p in _PLACE_HINTS) else (
                ("stock_image" if idx % 2 == 0 else "text_card") if idx % 3 == 2 else "stock_video"
            )
        )
    )
    if len(prev_types) >= 2 and prev_types[-1] == chosen and prev_types[-2] == chosen:
        chosen = "text_card" if chosen == "stock_video" else "stock_video"
    return chosen


def plan_shots_window_fallback(
    analysis: VoiceAnalysis, window_start: float, window_end: float, fmt: VideoFormat,
    style: ExtendedStyleBible, used_queries: set[str], start_index: int = 0,
) -> list[Shot]:
    """Deterministically partition `[window_start, window_end]` along CutCandidates and generate valid English-query Shots."""
    glossary, stopwords = load_hinglish_glossary(), load_stopwords()
    orientation: Orientation = "portrait" if fmt == "short" else "landscape"
    target_dur, min_dur, max_dur = (2.3, 0.85, 5.5) if fmt == "short" else (4.2, 1.4, 9.0)

    cands = sorted({round(c.time, 4) for c in analysis.cut_candidates if window_start + min_dur <= c.time <= window_end - min_dur})
    boundaries, cursor = [round(window_start, 4)], window_start
    if window_start <= 0.05 and (window_end - window_start) > 2.2:
        hook_cands = [t for t in cands if 0.85 <= t <= 1.95]
        cursor = hook_cands[0] if hook_cands else round(min(1.8, window_end - min_dur), 4)
        boundaries.append(cursor)

    while (window_end - cursor) > max_dur:
        w_cands = [t for t in cands if (cursor + min_dur) <= t <= min(cursor + max_dur, window_end - min_dur)]
        cursor = min(w_cands, key=lambda t: abs(t - (cursor + target_dur))) if w_cands else round(min(cursor + target_dur, window_end - min_dur), 4)
        boundaries.append(cursor)

    if (window_end - cursor) > target_dur * 1.45:
        mid_cands = [t for t in cands if (cursor + min_dur) <= t <= (window_end - min_dur)]
        if mid_cands:
            boundaries.append(min(mid_cands, key=lambda t: abs(t - (cursor + window_end) / 2.0)))
    boundaries.append(round(window_end, 4))

    shots, prev_types = [], []
    trans = style.transition_set[0] if style.transition_set else "cut"
    for i in range(len(boundaries) - 1):
        s0, s1 = boundaries[i], boundaries[i + 1]
        idx = start_index + i
        span_words: list[Word] = [w for w in analysis.words if w.end > s0 + 0.02 and w.start < s1 - 0.02]
        narration = " ".join(w.text for w in span_words).strip() or "Visual transition beat"
        emph_ids = [w.id for w in span_words if w.emphasis >= 0.68][:3]
        beat_match = next((b.id for b in analysis.beats if b.end > s0 and b.start < s1), "")
        stype = _choose_rule_shot_type(narration, idx, prev_types)
        prev_types.append(stype)
        primary_q, alt_qs = extract_english_visual_queries(narration, glossary, stopwords, used_queries, seed_idx=idx)
        motion: CameraMotion = "push_in" if (idx == 0 or emph_ids) else _MOTIONS[idx % len(_MOTIONS)]
        shots.append(
            Shot(
                id=f"shot_{idx + 1:03d}", beat_id=beat_match, start=s0, end=s1, duration=round(s1 - s0, 4),
                narration_text=narration, visual_intent=f"Show {primary_q} matching spoken beat",
                shot_type=stype, produced_by=infer_produced_by(stype),
                queries=ShotQueries(primary=primary_q, alternates=alt_qs, orientation=orientation),
                camera_motion=motion, transition_in="cut" if idx == 0 else trans, transition_out="cut",
                caption_emphasis=emph_ids, sfx_cue="subtle_hit" if idx == 0 else "none", mood=style.music_mood,
                fallback_chain=[FallbackStep(shot_type="stock_image", query=alt_qs[0]), FallbackStep(shot_type="text_card", query=devanagari_to_roman(narration)[:48])],
                confidence=0.76, rationale="Deterministic keyword + Hinglish-glossary fallback.",
            )
        )
    return shots


def build_full_fallback_plan(
    analysis: VoiceAnalysis, source_hash: str, fmt: VideoFormat = "short", style: ExtendedStyleBible | None = None,
    presets: dict[str, ExtendedStyleBible] | None = None, niche_hint: str = "", user_brief: str = "",
) -> tuple[StoryBlueprint, ExtendedStyleBible, ShotPlan]:
    """End-to-end zero-LLM planner guaranteed to produce valid StoryBlueprint, ExtendedStyleBible, and ShotPlan."""
    blueprint = build_blueprint_fallback(analysis, niche_hint=niche_hint, user_brief=user_brief)
    chosen_style = style or (presets[pick_preset_for_niche(blueprint.niche, user_brief, available=presets)] if presets else ExtendedStyleBible())
    total_dur = max(1.0, analysis.audio.duration or (analysis.words[-1].end if analysis.words else 4.0))
    shots = plan_shots_window_fallback(analysis, 0.0, total_dur, fmt=fmt, style=chosen_style, used_queries=set(), start_index=0)
    plan = ShotPlan(source_analysis_hash=source_hash, format=fmt, style_preset=chosen_style.preset_name, shots=shots, warnings=["Generated with deterministic no-LLM fallback planner."])
    return blueprint, chosen_style, plan
