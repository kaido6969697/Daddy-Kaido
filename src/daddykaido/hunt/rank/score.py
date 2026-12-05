"""Master candidate scoring combiner producing explainable `[0, 1]` `ScoredCandidate` lists."""

from __future__ import annotations

from pathlib import Path

import httpx

from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.brain.models import Shot
from daddykaido.brain.style.bible import ExtendedStyleBible
from daddykaido.hunt.models import Candidate, CandidateScoreBreakdown, OrientationKind, RankingWeights, ScoredCandidate
from daddykaido.hunt.rank.diversity import DiversityState, compute_diversity_and_freshness_penalties
from daddykaido.hunt.rank.rerank import RerankBudget, apply_llm_rerank, should_trigger_rerank
from daddykaido.hunt.rank.stylefit import enrich_top_k_style_and_phash
from daddykaido.hunt.rank.technical import score_technical_fit
from daddykaido.hunt.rank.text import score_text_relevance


async def rank_candidates_for_shot(
    candidates: list[Candidate],
    shot: Shot,
    active_query: str,
    style: ExtendedStyleBible | None = None,
    weights: RankingWeights | None = None,
    diversity_state: DiversityState | None = None,
    preview_dir: Path | None = None,
    http_client: httpx.AsyncClient | None = None,
    enable_rerank: bool = False,
    shot_index: int = 1,
    baddy: AskEngineProtocol | None = None,
    rerank_budget: RerankBudget | None = None,
) -> list[ScoredCandidate]:
    """Score, enrich top-K previews (stylefit + dHash), apply diversity/freshness penalties, and optionally LLM-rerank."""
    if not candidates:
        return []
    w = weights or RankingWeights()
    target_orient: OrientationKind = shot.queries.orientation

    # Step 1: Pure-Python BM25 text relevance + technical fitness pre-ranking across all candidates
    text_results = score_text_relevance(
        candidates,
        query=active_query,
        visual_intent=shot.visual_intent,
        negative_keywords=shot.queries.negative_keywords,
        weights=w,
    )
    tech_results = [
        score_technical_fit(c, shot_duration=shot.duration, target_orientation=target_orient, weights=w)
        for c in candidates
    ]

    prelim_order: list[tuple[float, int]] = []
    for idx in range(len(candidates)):
        t_score, s_prior, _ = text_results[idx]
        tech_score, _, _, _ = tech_results[idx]
        if tech_score <= 0.0:
            prelim = 0.0
        else:
            prelim = w.text_weight * t_score + w.technical_weight * tech_score + w.source_prior_weight * s_prior
        prelim_order.append((prelim, idx))

    prelim_order.sort(key=lambda pair: -pair[0])
    ordered_cands = [candidates[idx] for _, idx in prelim_order]

    # Step 2: Fetch small preview frames & compute FFmpeg/NumPy stylefit + 64-bit dHash ONLY for top-K
    style_scores: dict[str, tuple[float, str]] = {}
    if preview_dir is not None and w.top_k_style_previews > 0:
        style_scores = await enrich_top_k_style_and_phash(
            ordered_cands,
            style=style,
            preview_dir=preview_dir,
            top_k=w.top_k_style_previews,
            client=http_client,
        )

    # Step 3: Combine weighted base score minus diversity/freshness penalties (computed AFTER dHash enrichment!)
    scored_list: list[ScoredCandidate] = []
    idx_map = {id(c): i for i, c in enumerate(candidates)}
    w_sum = max(1e-6, w.text_weight + w.technical_weight + w.style_weight + w.source_prior_weight)

    for cand in ordered_cands:
        orig_i = idx_map[id(cand)]
        t_score, s_prior, t_note = text_results[orig_i]
        tech_score, chosen_url, tech_note, tech_warns = tech_results[orig_i]
        ckey = f"{cand.source}:{cand.source_id}"
        st_score, st_note = style_scores.get(ckey, (0.55, "style=0.55 (default)"))

        div_pen, fresh_pen, div_notes = compute_diversity_and_freshness_penalties(cand, diversity_state, weights=w)

        if tech_score <= 0.0:
            final_val = 0.0
        else:
            weighted = (
                w.text_weight * t_score
                + w.technical_weight * tech_score
                + w.style_weight * st_score
                + w.source_prior_weight * s_prior
            ) / w_sum
            final_val = max(0.0, min(1.0, weighted - div_pen - fresh_pen))

        warns = list(tech_warns)
        for extra_key in ("policy_warning", "third_party_credit_warning"):
            if cand.raw_ref.get(extra_key):
                warns.append(str(cand.raw_ref[extra_key]))

        reasons = [t_note, tech_note, st_note, f"prior={s_prior:.2f} ({cand.source})", *div_notes]
        scored_list.append(
            ScoredCandidate(
                candidate=cand,
                score=round(final_val, 4),
                score_breakdown=CandidateScoreBreakdown(
                    text_relevance=t_score,
                    technical_fit=tech_score,
                    style_fit=st_score,
                    source_prior=s_prior,
                    diversity_penalty=div_pen,
                    freshness_penalty=fresh_pen,
                    llm_rerank_bonus=0.0,
                    chosen_rendition_url=chosen_url,
                ),
                reasons=reasons,
                warnings=warns,
            )
        )

    scored_list.sort(key=lambda sc: -sc.score)

    # Step 4: Optional bounded LLM re-ranking on top 5 metadata (hook or low-confidence shots only)
    if (
        enable_rerank
        and baddy is not None
        and rerank_budget is not None
        and scored_list
        and should_trigger_rerank(shot_index, shot.confidence, scored_list[0].score, w.acceptance_threshold)
    ):
        bonuses = apply_llm_rerank(
            scored_list[:5],
            visual_intent=shot.visual_intent,
            narration_text=shot.narration_text,
            baddy=baddy,
            budget=rerank_budget,
        )
        if bonuses:
            for sc in scored_list[:5]:
                cid = f"{sc.candidate.source}:{sc.candidate.source_id}"
                if cid in bonuses and sc.score_breakdown.technical_fit > 0.0:
                    delta, note = bonuses[cid]
                    sc.score_breakdown.llm_rerank_bonus = delta
                    sc.score = round(max(0.0, min(1.0, sc.score + delta)), 4)
                    sc.reasons.append(note)
            scored_list.sort(key=lambda sc: (-sc.score, -sc.score_breakdown.llm_rerank_bonus))

    return scored_list
