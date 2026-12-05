"""Phase 4 candidate ranking submodules (text BM25, technical fit, stylefit, dHash, diversity, LLM rerank, combiner)."""

from daddykaido.hunt.rank.diversity import DiversityState, compute_diversity_and_freshness_penalties
from daddykaido.hunt.rank.phash import compute_dhash_file, compute_dhash_from_gray, hamming_distance_hex, is_near_duplicate
from daddykaido.hunt.rank.rerank import RerankBudget, apply_llm_rerank, should_trigger_rerank
from daddykaido.hunt.rank.score import rank_candidates_for_shot
from daddykaido.hunt.rank.stylefit import decode_rgb_preview_32, enrich_top_k_style_and_phash, score_rgb_against_style
from daddykaido.hunt.rank.technical import pick_best_rendition, score_technical_fit
from daddykaido.hunt.rank.text import load_synonym_map, score_text_relevance, stem_lite, tokenize_stems

__all__ = [
    "DiversityState",
    "RerankBudget",
    "apply_llm_rerank",
    "compute_dhash_file",
    "compute_dhash_from_gray",
    "compute_diversity_and_freshness_penalties",
    "decode_rgb_preview_32",
    "enrich_top_k_style_and_phash",
    "hamming_distance_hex",
    "is_near_duplicate",
    "load_synonym_map",
    "pick_best_rendition",
    "rank_candidates_for_shot",
    "score_rgb_against_style",
    "score_technical_fit",
    "score_text_relevance",
    "should_trigger_rerank",
    "stem_lite",
    "tokenize_stems",
]
