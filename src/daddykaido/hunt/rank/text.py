"""BM25-style lexical relevance scorer with stemming-lite, built-in visual synonyms, negative-keyword penalties & source priors."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

from daddykaido.hunt.models import Candidate, RankingWeights

_WORD_RE = re.compile(r"[a-zA-Z0-9]{2,}")
_SYNONYMS_PATH = Path(__file__).resolve().parent / "visual_synonyms.txt"
_STOP_WORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "from", "into", "over", "under", "matching", "spoken", "beat",
        "show", "showing", "shot", "video", "clip", "footage", "image", "photo", "that", "this", "are",
    }
)


def stem_lite(token: str) -> str:
    """Lightweight deterministic English stemmer for plural/participle normalization."""
    w = token.lower().strip()
    if len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ing") and len(w) > 5:
        return w[:-3]
    if w.endswith("ed") and len(w) > 4:
        return w[:-2]
    if w.endswith("es") and len(w) > 4 and not w.endswith(("ses", "xes", "zes")):
        return w[:-1]
    if w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokenize_stems(text: str) -> list[str]:
    """Tokenize English text into stemmed content words."""
    out: list[str] = []
    for tok in _WORD_RE.findall(text.lower()):
        if tok in _STOP_WORDS:
            continue
        out.append(stem_lite(tok))
    return out


def load_synonym_map(path: Path | None = None) -> dict[str, set[str]]:
    """Load bidirectional stemmed visual synonym groups from `visual_synonyms.txt`."""
    target = path or _SYNONYMS_PATH
    mapping: dict[str, set[str]] = {}
    if not target.is_file():
        return mapping
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        head, rhs = line.split("=", 1)
        group = {stem_lite(head)} | {stem_lite(p) for p in rhs.split(",") if p.strip()}
        group.discard("")
        for member in group:
            mapping.setdefault(member, set()).update(group - {member})
    return mapping


def score_text_relevance(
    candidates: list[Candidate],
    query: str,
    visual_intent: str = "",
    negative_keywords: list[str] | None = None,
    weights: RankingWeights | None = None,
    synonym_map: dict[str, set[str]] | None = None,
) -> list[tuple[float, float, str]]:
    """Return `[(text_score_0_to_1, source_prior_0_to_1, reason_str), ...]` across a candidate batch using BM25 + synonyms."""
    if not candidates:
        return []
    w_cfg = weights or RankingWeights()
    syns = synonym_map if synonym_map is not None else load_synonym_map()

    q_stems = tokenize_stems(query)
    intent_stems = [s for s in tokenize_stems(visual_intent) if s not in q_stems]
    primary_terms = q_stems or intent_stems
    expanded_syns: set[str] = set()
    for s in primary_terms:
        expanded_syns.update(syns.get(s, set()))
    expanded_syns -= set(primary_terms)

    neg_phrases = [n.strip().lower() for n in (negative_keywords or []) if n.strip()]
    neg_stems = {stem_lite(n) for n in neg_phrases if " " not in n}

    # Build per-document term frequencies (title & tags weighted 2x over description)
    docs_tf: list[Counter[str]] = []
    docs_raw_lower: list[str] = []
    doc_lens: list[int] = []
    df: Counter[str] = Counter()

    for c in candidates:
        title_tags = f"{c.title} {' '.join(c.tags)}"
        stems = tokenize_stems(title_tags) * 2 + tokenize_stems(c.description)
        tf = Counter(stems)
        docs_tf.append(tf)
        docs_raw_lower.append(f"{c.title} {' '.join(c.tags)} {c.description}".lower())
        doc_lens.append(max(1, len(stems)))
        for uniq in tf.keys():
            df[uniq] += 1

    n_docs = len(candidates)
    avgdl = sum(doc_lens) / max(1, n_docs)
    k1, b = 1.5, 0.75

    def _idf(term: str) -> float:
        freq = df.get(term, 0)
        return math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5)) + 0.5

    raw_bm25: list[float] = []
    matched_counts: list[int] = []
    neg_hits_list: list[list[str]] = []

    for idx in range(n_docs):
        tf = docs_tf[idx]
        dl = doc_lens[idx]
        score = 0.0
        direct_hits = 0
        for term in primary_terms:
            f = tf.get(term, 0)
            if f > 0:
                direct_hits += 1
                score += _idf(term) * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl)))
        for term in intent_stems:
            f = tf.get(term, 0)
            if f > 0:
                score += 0.45 * _idf(term) * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl)))
        for syn in expanded_syns:
            f = tf.get(syn, 0)
            if f > 0:
                score += 0.35 * _idf(syn) * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl)))

        neg_matched: list[str] = []
        raw_blob = docs_raw_lower[idx]
        for np_str in neg_phrases:
            if " " in np_str and np_str in raw_blob:
                neg_matched.append(np_str)
        for ns in neg_stems:
            if tf.get(ns, 0) > 0 and ns not in neg_matched:
                neg_matched.append(ns)

        raw_bm25.append(score)
        matched_counts.append(direct_hits)
        neg_hits_list.append(neg_matched)

    max_bm25 = max(raw_bm25) if raw_bm25 else 0.0
    results: list[tuple[float, float, str]] = []
    total_q = max(1, len(primary_terms))

    for idx, cand in enumerate(candidates):
        coverage = matched_counts[idx] / total_q
        norm_bm25 = (raw_bm25[idx] / max_bm25) if max_bm25 > 1e-6 else 0.0
        # Blend absolute term-coverage (so single-candidate or uniform sets stay monotonic!) with relative BM25
        base = 0.55 * min(1.0, coverage) + 0.45 * norm_bm25
        if raw_bm25[idx] > 0 and matched_counts[idx] == 0:
            # Matched via synonym or visual_intent
            base = max(base, 0.38 * norm_bm25)

        neg_hits = neg_hits_list[idx]
        if neg_hits:
            base = max(0.0, base - 0.35 * len(neg_hits))

        prior = float(w_cfg.source_priors.get(cand.source.lower(), 0.70))
        note = f"text={base:.2f} ({matched_counts[idx]}/{total_q} query terms"
        if neg_hits:
            note += f", neg penalty: {','.join(neg_hits[:2])}"
        note += ")"
        results.append((round(min(1.0, max(0.0, base)), 4), round(prior, 4), note))

    return results
