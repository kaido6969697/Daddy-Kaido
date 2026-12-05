"""Diversity & freshness penalties: perceptual near-duplicates (dHash), same-source_id reuse, creator streaks, and recent-project reuse."""

from __future__ import annotations

from dataclasses import dataclass, field

from daddykaido.hunt.models import Candidate, RankingWeights
from daddykaido.hunt.rank.phash import hamming_distance_hex


@dataclass
class DiversityState:
    """Mutable per-hunt memory tracking already-selected clips in the current timeline + recent-project history."""

    used_source_keys: set[str] = field(default_factory=set)
    used_phashes: list[str] = field(default_factory=list)
    recent_authors: list[str] = field(default_factory=list)
    # Mapping of `source:source_id` -> number of recent projects (within last N) that used this asset
    recent_project_uses: dict[str, int] = field(default_factory=dict)

    def record_choice(self, candidate: Candidate) -> None:
        """Record a chosen candidate so subsequent shots avoid repeating it, its dHash, or its author."""
        self.used_source_keys.add(f"{candidate.source.lower()}:{candidate.source_id}")
        if candidate.phash:
            self.used_phashes.append(candidate.phash)
        if candidate.author.strip():
            self.recent_authors.append(candidate.author.strip().lower())


def compute_diversity_and_freshness_penalties(
    candidate: Candidate,
    state: DiversityState | None,
    weights: RankingWeights | None = None,
) -> tuple[float, float, list[str]]:
    """Return `(diversity_penalty_0_to_1, freshness_penalty_0_to_1, reasons)` for `candidate`."""
    if state is None:
        return (0.0, 0.0, [])
    w_cfg = weights or RankingWeights()
    div_pen = 0.0
    fresh_pen = 0.0
    notes: list[str] = []

    src_key = f"{candidate.source.lower()}:{candidate.source_id}"
    if src_key in state.used_source_keys:
        div_pen += 0.65
        notes.append("exact source_id already used in this video (-0.65)")

    if candidate.phash and state.used_phashes:
        min_dist = min(hamming_distance_hex(candidate.phash, h) for h in state.used_phashes)
        if min_dist <= w_cfg.phash_duplicate_distance:
            # Stronger penalty for closer perceptual matches
            scale = 1.0 - (min_dist / max(1.0, float(w_cfg.phash_duplicate_distance + 1)))
            p_add = round(0.25 + 0.30 * scale, 4)
            div_pen += p_add
            notes.append(f"near-duplicate frame dHash dist={min_dist} (-{p_add:.2f})")

    author_norm = candidate.author.strip().lower()
    if author_norm and state.recent_authors:
        if state.recent_authors[-1] == author_norm:
            streak = 1
            for prev_a in reversed(state.recent_authors[:-1]):
                if prev_a == author_norm:
                    streak += 1
                else:
                    break
            a_pen = min(0.28, 0.08 * streak)
            div_pen += a_pen
            notes.append(f"same-author streak x{streak} (-{a_pen:.2f})")

    past_uses = int(state.recent_project_uses.get(src_key, 0))
    if past_uses > 0:
        fresh_pen = min(0.30, round(0.09 * past_uses, 4))
        notes.append(f"used in {past_uses} recent project(s) (-{fresh_pen:.2f})")

    return (min(1.0, round(div_pen, 4)), min(1.0, round(fresh_pen, 4)), notes)
