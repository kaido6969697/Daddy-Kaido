"""Stage definitions and idempotent runner for the make pipeline."""

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from daddykaido.pipeline.degrade import DegradationNote, record_degradation

StageFunc = Callable[[dict[str, Any],], dict[str, Any]]


@dataclass
class StageDef:
    name: str
    label: str
    func: StageFunc
    required: bool = True
    degraded_ok: bool = True


STAGES_ORDER = ["setup", "hear", "brain", "hunt", "audio_hunt", "render_draft", "qa_loop", "variants", "render_final", "release_gate", "publish_pack"]


def run_stages(
    stages: list[StageDef],
    ctx: dict[str, Any],
    on_progress: Callable[[str, float, str], None] | None = None,
    degradations: list[DegradationNote] | None = None,
) -> tuple[dict[str, Any], list[DegradationNote], bool]:
    """Run stages in order, recording degradations. Returns (stage_results, degradations, had_fatal)."""
    degs = degradations if degradations is not None else []
    results: dict[str, Any] = {}
    had_fatal = False
    total = len(stages)
    for idx, st in enumerate(stages):
        if ctx.get("_cancel_requested"):
            results[st.name] = {"status": "skipped", "reason": "cancelled", "duration_s": 0}
            continue
        if ctx.get("_pause_requested"):
            results[st.name] = {"status": "skipped", "reason": "paused", "duration_s": 0}
            break
        t0 = time.time()
        try:
            if on_progress:
                on_progress(st.name, idx / max(1, total), st.label)
            out = st.func(ctx)
            dur = round(time.time() - t0, 2)
            # normalize
            if not isinstance(out, dict):
                out = {"status": "ok", "data": out}
            out.setdefault("status", "ok")
            out["duration_s"] = dur
            results[st.name] = out
            # allow stage to set degradations onto ctx
            if "degradation" in out and isinstance(out["degradation"], DegradationNote):
                degs.append(out["degradation"])
            if on_progress:
                on_progress(st.name, (idx + 1) / max(1, total), st.label + " done")
        except Exception as exc:
            dur = round(time.time() - t0, 2)
            tb = traceback.format_exc()
            if st.required and not st.degraded_ok:
                results[st.name] = {"status": "failed", "error": str(exc), "traceback": tb, "duration_s": dur, "fix_hint": getattr(exc, "fix_hint", "Check logs and retry.")}
                had_fatal = True
                break
            else:
                # degraded case: record and continue
                note = record_degradation(st.name, st.label, "skipped", str(exc))
                degs.append(note)
                results[st.name] = {"status": "degraded", "error": str(exc), "traceback": tb, "duration_s": dur}
    return results, degs, had_fatal
