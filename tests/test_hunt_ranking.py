"""Tests for Phase 4 Ranking Engine: BM25/synonyms/negatives, technical/rendition picker, dHash, StyleBible fit, diversity/freshness, and LLM reranker."""

from __future__ import annotations

import asyncio
from pathlib import Path

from daddykaido.brain.models import Shot, ShotQueries
from daddykaido.brain.style import default_builtin_styles_dir, load_style_preset_file
from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, RankingWeights, Rendition
from daddykaido.hunt.rank import (
    DiversityState,
    RerankBudget,
    compute_dhash_file,
    compute_diversity_and_freshness_penalties,
    decode_rgb_preview_32,
    hamming_distance_hex,
    is_near_duplicate,
    pick_best_rendition,
    rank_candidates_for_shot,
    score_rgb_against_style,
    score_technical_fit,
    score_text_relevance,
)
from daddykaido.llm.adapters import LLMRequest, LLMResponse
from daddykaido.media.ffmpeg import run_ffmpeg


def _make_cand(
    cid: str,
    title: str,
    tags: list[str],
    width: int = 1080,
    height: int = 1920,
    duration: float = 8.0,
    fps: float = 30.0,
    author: str = "Studio A",
    renditions: list[Rendition] | None = None,
    phash: str = "",
) -> Candidate:
    orient = "portrait" if height > width else ("landscape" if width > height else "square")
    rends = renditions or [Rendition(url=f"https://example.org/{cid}.mp4", width=width, height=height, fps=fps, size=4_000_000, mime="video/mp4", quality="hd")]
    return Candidate(
        source="pexels",
        source_id=cid,
        kind="video",
        title=title,
        tags=tags,
        author=author,
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        orientation=orient,
        renditions=rends,
        license=normalize_license("Pexels License", source="pexels"),
        phash=phash,
    )


def test_bm25_synonyms_and_negative_keyword_penalty() -> None:
    c_exact = _make_cand("1", "Gold Bullion Vault Bars", ["gold", "vault", "bullion"])
    c_syn = _make_cand("2", "Precious Ingots Safe", ["currency", "treasure", "wealth"])
    c_neg = _make_cand("3", "Gold Bullion Cartoon Watermark", ["gold", "watermark", "cartoon"])
    c_irrel = _make_cand("4", "Cute Puppy Sleeping Grass", ["dog", "grass", "pet"])

    scores = score_text_relevance(
        [c_exact, c_syn, c_neg, c_irrel],
        query="gold money",
        visual_intent="treasure wealth bars",
        negative_keywords=["watermark", "cartoon"],
    )
    assert scores[0][0] > scores[1][0] > scores[3][0]
    # Negative keyword hit severely penalizes c_neg below c_exact
    assert scores[2][0] < scores[0][0] * 0.6


def test_technical_fit_rejects_short_clips_and_picks_smallest_qualifying_hd_over_4k() -> None:
    rends = [
        Rendition(url="https://ex.org/4k.mp4", width=2160, height=3840, fps=60.0, size=42_000_000, mime="video/mp4", quality="uhd"),
        Rendition(url="https://ex.org/hd.mp4", width=1080, height=1920, fps=30.0, size=5_000_000, mime="video/mp4", quality="hd"),
        Rendition(url="https://ex.org/tiny.mp4", width=360, height=640, fps=30.0, size=800_000, mime="video/mp4", quality="sd"),
    ]
    c_good = _make_cand("g1", "Portrait Clip", ["city"], duration=6.0, renditions=rends)
    chosen = pick_best_rendition(c_good, target_width=1080, target_height=1920)
    assert chosen is not None
    # Must choose 1080x1920 HD (5MB) instead of wasteful 4K (42MB) or blurry 360p!
    assert chosen.url == "https://ex.org/hd.mp4"

    s_good, r_url, _, _ = score_technical_fit(c_good, shot_duration=4.0, target_orientation="portrait")
    assert s_good > 0.85
    assert r_url == "https://ex.org/hd.mp4"

    # Clip shorter than 0.75 * shot_duration (e.g. 1.5s clip for 4.0s shot) -> rejected (score 0.0)
    c_short = _make_cand("s1", "Too Short", ["city"], duration=1.5)
    s_short, _, _, warns = score_technical_fit(c_short, shot_duration=4.0, target_orientation="portrait")
    assert s_short <= 0.05
    assert warns


def test_dhash_identical_vs_distinct_patterns(tmp_path: Path) -> None:
    img_a1 = tmp_path / "grad1.png"
    img_a2 = tmp_path / "grad2.png"
    img_b = tmp_path / "checker.png"

    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=64x64", "-vf", "geq=lum='255*X/W':cb=128:cr=128", "-frames:v", "1", str(img_a1)])
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=128x128", "-vf", "geq=lum='255*X/W':cb=128:cr=128", "-frames:v", "1", str(img_a2)])
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=64x64", "-vf", "geq=lum='255*(1-X/W)':cb=128:cr=128", "-frames:v", "1", str(img_b)])

    h_a1 = compute_dhash_file(img_a1)
    h_a2 = compute_dhash_file(img_a2)
    h_b = compute_dhash_file(img_b)
    assert len(h_a1) == 16
    assert hamming_distance_hex(h_a1, h_a2) <= 2
    assert is_near_duplicate(h_a1, h_a2, max_distance=8) is True
    assert hamming_distance_hex(h_a1, h_b) >= 48
    assert is_near_duplicate(h_a1, h_b, max_distance=8) is False


def test_stylefit_scores_dark_moody_higher_for_documentary_dark_bible(tmp_path: Path) -> None:
    dark_img = tmp_path / "dark.png"
    neon_img = tmp_path / "bright_white.png"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=#141824:s=64x64", "-frames:v", "1", str(dark_img)])
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=#FFFFFF:s=64x64", "-frames:v", "1", str(neon_img)])

    dark_bible = load_style_preset_file(default_builtin_styles_dir() / "documentary-dark.yaml")
    rgb_dark = decode_rgb_preview_32(dark_img)
    rgb_bright = decode_rgb_preview_32(neon_img)
    assert rgb_dark is not None and rgb_bright is not None
    assert score_rgb_against_style(rgb_dark, dark_bible) > score_rgb_against_style(rgb_bright, dark_bible)


def test_diversity_and_cross_project_freshness_penalties() -> None:
    state = DiversityState(recent_project_uses={"pexels:dup1": 3})
    c1 = _make_cand("dup1", "Gold Bars", ["gold"], author="SameAuthor", phash="ffff0000ffff0000")
    # Before choosing c1, it already has cross-project freshness penalty (used in 3 recent projects)
    div_pen_0, fresh_pen_0, _ = compute_diversity_and_freshness_penalties(c1, state, RankingWeights())
    assert div_pen_0 == 0.0
    assert fresh_pen_0 > 0.10

    # Record c1 twice to trigger exact-reuse + author-streak + near-dup phash penalties
    state.record_choice(c1)
    state.record_choice(_make_cand("other2", "Silver", ["silver"], author="SameAuthor", phash="0000ffff0000ffff"))

    c_near = _make_cand("near3", "Gold Vault", ["gold"], author="SameAuthor", phash="ffff0000ffff0001")
    div_pen, _, notes = compute_diversity_and_freshness_penalties(c_near, state, RankingWeights())
    assert div_pen >= 0.40
    assert any("near-duplicate" in n for n in notes)
    assert any("same-author streak" in n for n in notes)


def test_optional_llm_reranker_reorders_top_candidates_within_budget() -> None:
    class FakeBaddy:
        def __init__(self) -> None:
            self.calls = 0

        def ask(self, req: LLMRequest) -> LLMResponse:
            self.calls += 1
            return LLMResponse(
                provider="fake",
                model="fake-json",
                latency_ms=12.0,
                text='{"ranked": [{"candidate_id": "pexels:c1", "reason": "Spotlight matches metaphor"}, {"candidate_id": "pexels:c0", "reason": "Generic"}]}',
            )

    c0 = _make_cand("c0", "Melting Ice Generic", ["melting", "ice", "water"])
    c1 = _make_cand("c1", "Melting Ice Spotlight", ["melting", "ice", "water"], duration=7.8)
    shot = Shot(id="shot_001", start=0.0, end=2.5, duration=2.5, confidence=0.55, queries=ShotQueries(primary="melting ice water"))
    baddy = FakeBaddy()
    budget = RerankBudget(max_calls=1)

    ranked = asyncio.run(
        rank_candidates_for_shot(
            [c0, c1], shot=shot, active_query="melting ice water",
            enable_rerank=True, shot_index=0, baddy=baddy, rerank_budget=budget,
        )
    )
    assert baddy.calls == 1
    assert ranked[0].candidate.source_id == "c1"
    assert budget.can_spend() is False
