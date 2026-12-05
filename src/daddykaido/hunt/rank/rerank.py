"""Optional LLM metadata re-ranker via Baddy (`require=["json"]`) for hook & low-confidence shots."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.brain.jsonfix import extract_json_payload
from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.hunt.models import ScoredCandidate
from daddykaido.llm.adapters import LLMRequest


class RerankEntry(BaseModel):
    """Single ranked candidate entry returned by the LLM re-ranker."""

    candidate_id: str = Field(..., description="Format '<source>:<source_id>'.")
    reason: str = Field(default="", description="Short 1-line visual relevance explanation.")


class RerankOutput(BaseModel):
    """Validated JSON response schema for optional LLM candidate re-ranking."""

    ranked: list[RerankEntry] = Field(default_factory=list)


RERANK_SYSTEM_PROMPT = (
    "You are a senior documentary & short-form video editor. "
    "Rank up to 5 stock footage candidates by how concretely and visually they match the shot's visual_intent and narration. "
    'Return ONLY valid JSON matching: {"ranked": [{"candidate_id": "<source>:<source_id>", "reason": "<one-line reason>"}]} '
    "ordered from best (index 0) to worst."
)


class RerankBudget:
    """Call counter enforcing `max_rerank_calls` across an entire hunt run."""

    def __init__(self, max_calls: int = 6) -> None:
        self.max_calls = max(0, max_calls)
        self.calls_used = 0

    def can_spend(self) -> bool:
        return self.calls_used < self.max_calls

    def spend(self) -> None:
        self.calls_used += 1


def should_trigger_rerank(
    shot_index: int,
    shot_confidence: float,
    best_deterministic_score: float,
    acceptance_threshold: float,
) -> bool:
    """Only invoke LLM re-rank on hook shots (index 0) or low-confidence / borderline shots."""
    if shot_index == 0:
        return True
    if shot_confidence < 0.72:
        return True
    return best_deterministic_score < (acceptance_threshold + 0.14)


def apply_llm_rerank(
    top_scored: list[ScoredCandidate],
    visual_intent: str,
    narration_text: str,
    baddy: AskEngineProtocol | None,
    budget: RerankBudget,
) -> dict[str, tuple[float, str]]:
    """Ask Baddy to re-order top 5 candidates (metadata only) with 1 repair loop; never raises on LLM failure."""
    if baddy is None or not budget.can_spend() or len(top_scored) < 2:
        return {}

    subset = top_scored[:5]
    compact_rows: list[dict[str, Any]] = []
    valid_ids: set[str] = set()
    for sc in subset:
        cid = f"{sc.candidate.source}:{sc.candidate.source_id}"
        valid_ids.add(cid)
        compact_rows.append(
            {
                "candidate_id": cid,
                "kind": sc.candidate.kind,
                "title": sc.candidate.title[:90],
                "tags": sc.candidate.tags[:10],
                "description": sc.candidate.description[:120],
                "duration": sc.candidate.duration,
                "orientation": sc.candidate.orientation,
            }
        )

    user_prompt = json.dumps(
        {
            "visual_intent": visual_intent[:200],
            "narration_text": narration_text[:200],
            "candidates": compact_rows,
        },
        ensure_ascii=False,
    )

    last_error = ""
    for attempt in range(2):
        if not budget.can_spend():
            break
        prompt_text = user_prompt if attempt == 0 else f"{user_prompt}\nPREVIOUS JSON ERROR: {last_error}. Output strict JSON."
        req = LLMRequest(
            messages=[
                {"role": "system", "content": RERANK_SYSTEM_PROMPT},
                {"role": "user", "content": prompt_text},
            ],
            temperature=0.2,
            max_tokens=500,
            require=["json"],
        )
        budget.spend()
        try:
            resp = baddy.ask(req)
            parsed_dict = extract_json_payload(resp.text)
            validated = RerankOutput.model_validate(parsed_dict)
            bonuses: dict[str, tuple[float, str]] = {}
            seen: set[str] = set()
            rank_deltas = (0.08, 0.04, 0.01, -0.02, -0.04)
            pos = 0
            for entry in validated.ranked:
                cid = entry.candidate_id.strip()
                if cid in valid_ids and cid not in seen:
                    seen.add(cid)
                    bonus = rank_deltas[min(pos, len(rank_deltas) - 1)]
                    bonuses[cid] = (bonus, f"llm_rerank=#{pos + 1} ({bonus:+.2f}): {entry.reason[:80]}")
                    pos += 1
            return bonuses
        except Exception as exc:
            last_error = str(exc)[:180]
            continue

    return {}
