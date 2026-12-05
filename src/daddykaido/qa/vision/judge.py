"""Batched multimodal vision shot judge (`temperature=0`, jsonfix + 2x repair loop, verdict caching, contradiction cross-check)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from daddykaido.brain.jsonfix import extract_json_payload
from daddykaido.brain.llm_call import AskEngineProtocol, _run_coro_sync
from daddykaido.brain.prompts import PromptTemplate, discover_prompts, render_prompt
from daddykaido.config import AppConfig, load_config
from daddykaido.errors import NoVisionProviderError
from daddykaido.llm.adapters import LLMImage, LLMRequest
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.inspect.frames import ExtractedShotFrames
from daddykaido.qa.models import ShotVerdict, sanitize_untrusted_text
from daddykaido.qa.vision.prep import (
    PreparedTileBatch,
    build_shot_grid_batches,
    emit_cloud_vision_privacy_notice,
)
from daddykaido.render.plan import RenderPlan, SegmentSpec
from daddykaido.storage.cache import ContentCache


class ShotVerdictBatchOutput(BaseModel):
    """Strict Pydantic schema for `qa_judge_shots` JSON output."""

    verdicts: list[ShotVerdict] = Field(default_factory=list)


def cross_check_verdict_contradiction(verdict: ShotVerdict) -> ShotVerdict:
    """Lower confidence when `visible_description` contradicts assigned scores or issue flags."""
    desc = verdict.visible_description.lower()
    issue_types = {iss.type for iss in verdict.issues}
    notes: list[str] = []

    negative_visual_words = ("black screen", "pure black", "completely blurry", "out of focus", "watermark", "wrong", "unrelated")
    if any(w in desc for w in negative_visual_words) and verdict.relevance >= 4.2 and verdict.quality >= 4.2 and not issue_types:
        notes.append("Description mentions severe visual defect while scores are high (>=4.2) with 0 issues.")

    if "watermark_or_logo" in issue_types and not any(
        tok in desc for tok in ("watermark", "logo", "text", "stamp", "badge", "corner", "brand")
    ):
        notes.append("Flagged watermark_or_logo without mentioning any watermark/logo/text in visible_description.")

    if "black_or_freeze" in issue_types and any(tok in desc for tok in ("bright", "colorful", "clear", "walking", "running")):
        notes.append("Flagged black_or_freeze while describing bright/active scene.")

    if notes:
        verdict.contradiction_note = " ".join(notes)
        verdict.confidence = round(max(0.20, verdict.confidence - 0.35), 2)
    return verdict


def _verdict_cache_key(frame_hash: str, prompt_version: str, intent_hash: str) -> str:
    raw = f"qa_verdict_v1:{frame_hash}:{prompt_version}:{intent_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def invoke_vision_json_with_repair(
    baddy: AskEngineProtocol,
    *,
    system_msg: str,
    user_msg: str,
    images: list[LLMImage],
    output_model: type[BaseModel],
    budget: QABudgetTracker | None = None,
    only_local: bool = False,
    exclude_providers: list[str] | None = None,
    max_repairs: int = 2,
    max_tokens: int = 2200,
) -> tuple[Any, str, str, float]:
    """Call `baddy.ask(...)` at `temperature=0.0` with `jsonfix` + up to `max_repairs` schema-repair retries."""
    if budget is not None and not budget.can_call(calls=1, images=len(images)):
        raise NoVisionProviderError("QA call/image budget reached before vision call.")

    req = LLMRequest(
        messages=[{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}],
        images=images,
        task="qa_vision",
        require=["vision", "json"] if images else ["json"],
        only_local=only_local,
        exclude_providers=list(exclude_providers or []),
        temperature=0.0,
        max_tokens=max_tokens,
    )
    resp = _run_coro_sync(baddy.ask(req))
    if budget is not None:
        budget.record_call(calls=1, images=len(images))

    last_raw = resp.text
    for attempt in range(max_repairs + 1):
        try:
            parsed = extract_json_payload(last_raw)
            validated = output_model.model_validate(parsed)
            return validated, resp.provider, resp.model, resp.latency_ms
        except (ValueError, PydanticValidationError) as exc:
            if attempt >= max_repairs or (budget is not None and not budget.can_call(calls=1, images=0)):
                raise ValueError(f"Vision JSON validation failed after {attempt + 1} attempt(s): {exc}") from exc
            repair_req = LLMRequest(
                messages=[
                    {"role": "system", "content": "Repair the malformed JSON to match the exact schema. Output JSON ONLY."},
                    {
                        "role": "user",
                        "content": f"Validation error:\n{str(exc)[:600]}\n\nRaw output to fix:\n{last_raw[:3500]}",
                    },
                ],
                task="qa_repair",
                require=["json"],
                only_local=only_local,
                temperature=0.0,
                max_tokens=max_tokens,
            )
            rep_resp = _run_coro_sync(baddy.ask(repair_req))
            if budget is not None:
                budget.record_call(calls=1, images=0)
            last_raw = rep_resp.text
    raise ValueError("Unreachable repair exit")


def judge_single_batch(
    batch: PreparedTileBatch,
    seg_by_shot: dict[str, SegmentSpec],
    baddy: AskEngineProtocol,
    template: PromptTemplate,
    *,
    story_context: str,
    cache: ContentCache | None = None,
    budget: QABudgetTracker | None = None,
    only_local: bool = False,
    exclude_providers: list[str] | None = None,
) -> list[ShotVerdict]:
    """Judge one `PreparedTileBatch` (6-9 shot tiles) with caching keyed by `(frame_hash, prompt_version, intent_hash)`."""
    tiles_meta: list[dict[str, Any]] = []
    for tile_num, sid in sorted(batch.tile_map.items()):
        seg = seg_by_shot.get(sid)
        tiles_meta.append(
            {
                "tile": tile_num,
                "shot_id": sid,
                "narration": sanitize_untrusted_text(seg.narration_text if seg else "", max_chars=180),
                "visual_intent": sanitize_untrusted_text(
                    (seg.on_screen_text or seg.narration_text or seg.shot_type) if seg else sid, max_chars=180
                ),
                "shot_type": seg.shot_type if seg else "stock_video",
            }
        )
    tiles_json = json.dumps(tiles_meta, ensure_ascii=False)
    intent_hash = hashlib.sha256(f"{story_context}|{tiles_json}".encode("utf-8")).hexdigest()[:20]
    cache_key = _verdict_cache_key(batch.frame_hash, template.version, intent_hash)

    if cache is not None and not exclude_providers:
        cached = cache.get_json(cache_key)
        if isinstance(cached, dict) and "verdicts" in cached:
            return [ShotVerdict.model_validate(v) for v in cached["verdicts"]]

    sys_msg, usr_msg = render_prompt(
        template,
        {
            "story_context": sanitize_untrusted_text(story_context, max_chars=280) or "General documentary/editorial video",
            "tiles_json": tiles_json,
        },
    )
    parsed_out, prov_id, model_id, _lat = invoke_vision_json_with_repair(
        baddy,
        system_msg=sys_msg,
        user_msg=usr_msg,
        images=[batch.image],
        output_model=ShotVerdictBatchOutput,
        budget=budget,
        only_local=only_local,
        exclude_providers=exclude_providers,
    )
    out_verdicts: list[ShotVerdict] = []
    for v in parsed_out.verdicts:
        v.judge_provider = prov_id
        v.judge_model = model_id
        for iss in v.issues:
            iss.source = "vision"
            if not iss.shot_id:
                iss.shot_id = v.shot_id
        out_verdicts.append(cross_check_verdict_contradiction(v))

    if cache is not None and not exclude_providers and out_verdicts:
        cache.put_json(cache_key, {"verdicts": [v.model_dump(mode="json") for v in out_verdicts]}, namespace="qa_verdicts")
    return out_verdicts


def judge_shots_with_vision(
    shot_frames: list[ExtractedShotFrames],
    plan: RenderPlan,
    baddy: AskEngineProtocol | None,
    *,
    story_context: str = "",
    config: AppConfig | None = None,
    cache: ContentCache | None = None,
    budget: QABudgetTracker | None = None,
    work_dir: Path | None = None,
    vision_mode: str | None = None,
    notice_cb: Callable[[str], None] | None = None,
) -> tuple[dict[str, ShotVerdict], list[str]]:
    """Run batched vision shot judging, degrading gracefully with a clear warning if no vision model is available."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    mode = (vision_mode or cfg.qa.vision_mode or "auto").lower()
    warnings: list[str] = []

    if mode == "off" or baddy is None or not shot_frames:
        warnings.append("Vision judge skipped (vision_mode='off' or no LLM engine configured); running deterministic QA.")
        return {}, warnings

    only_local = (mode == "local") or bool(cfg.baddy.privacy_mode)
    w_dir = work_dir or (ws.cache / "qa_vision_grids")
    batches = build_shot_grid_batches(
        shot_frames,
        w_dir,
        tiles_per_grid=cfg.qa.vision_grid_tiles,
        max_px=cfg.qa.vision_max_px,
        jpeg_quality=cfg.qa.vision_jpeg_quality,
    )
    if not only_local:
        emit_cloud_vision_privacy_notice(is_cloud=True, image_count=len(batches), notice_cb=notice_cb)

    prompts = discover_prompts(user_dir=cfg.user_prompts_dir)
    tmpl = prompts["qa_judge_shots"]
    seg_by_shot = {s.shot_id: s for s in plan.segments}
    verdicts_by_shot: dict[str, ShotVerdict] = {}

    for batch in batches:
        try:
            b_verdicts = judge_single_batch(
                batch,
                seg_by_shot,
                baddy,
                tmpl,
                story_context=story_context,
                cache=cache,
                budget=budget,
                only_local=only_local,
            )
            for v in b_verdicts:
                verdicts_by_shot[v.shot_id] = v
        except NoVisionProviderError as exc:
            msg = f"Vision judge unavailable ({exc.message}); degraded cleanly to deterministic inspection."
            warnings.append(msg)
            if notice_cb is not None:
                notice_cb(msg)
            break
        except Exception as exc:
            warnings.append(f"Vision judge batch {batch.batch_index} failed ({exc}); continuing with remaining checks.")

    return verdicts_by_shot, warnings
