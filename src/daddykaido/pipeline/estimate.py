"""Pre-run estimates: LLM calls, vision, API quotas, disk, render time."""

from __future__ import annotations

import shutil
from pathlib import Path

from pydantic import BaseModel, Field

from daddykaido.config import AppConfig
from daddykaido.hear.hardware import detect_hardware
from daddykaido.pipeline.degrade import quality_budgets


class Estimate(BaseModel):
    """Pre-flight estimate payload."""

    quality: str = "balanced"
    hear_model: str = "small"
    llm_calls: int = 6
    vision_calls: int = 0
    hunter_sources: list[str] = Field(default_factory=list)
    hunter_api_calls: int = 0
    rate_limit_warnings: list[str] = Field(default_factory=list)
    disk_free_gb: float = 0.0
    disk_needed_gb: float = 0.5
    render_seconds_guess: int = 60
    warnings: list[str] = Field(default_factory=list)
    summary_lines: list[str] = Field(default_factory=list)

    def to_text(self) -> str:
        return "\n".join(self.summary_lines)


def estimate_job(
    voice_path: Path | None,
    config: AppConfig,
    quality: str = "balanced",
    variants: int = 0,
    privacy: bool = False,
) -> Estimate:
    """Compute Estimate without side effects."""
    budgets = quality_budgets(quality)
    hw = detect_hardware()
    disk_free = 0.0
    try:
        ws = config.ensure_workspace()
        du = shutil.disk_usage(str(ws.root))
        disk_free = round(du.free / (1024**3), 2)
    except Exception:
        pass
    sources = [k for k, v in config.hunt.sources.items() if getattr(v, "enabled", False)] if hasattr(config.hunt, "sources") else []
    # crude: assume 4-8 API calls per shot, 12 shots
    api_calls = len(sources) * 12
    warnings: list[str] = []
    if privacy and any(s in sources for s in ("pexels", "pixabay")):
        warnings.append("privacy mode: cloud STT disabled, hunter still uses public sources (consider --sources fake for fully offline).")
    if disk_free and disk_free < 2.0:
        warnings.append(f"Low disk: {disk_free} GB free, need ~1-2 GB for render cache.")
    llm_calls = 5 + (2 if quality == "best" else 0) + (1 if variants else 0)
    vision_calls = 0 if privacy else (3 if quality != "draft" else 1)
    est_secs = int(30 + hw.cpu_cores * 2)  # toy heuristic
    if voice_path and voice_path.is_file():
        try:
            dur_guess = max(15.0, voice_path.stat().st_size / 16000)  # rough seconds at 16k mono
            est_secs = int(dur_guess * 2.5)
        except Exception:
            pass
    lines = [
        f"Quality: {quality} (hear_model={budgets['hear_model']}, qa_iters={budgets['qa_iters']}, variants={budgets['variants']})",
        f"Hardware: {hw.summary_note}",
        f"LLM calls est: ~{llm_calls}, vision calls est: ~{vision_calls}",
        f"Hunter sources: {', '.join(sources) or 'none'} -> ~{api_calls} HTTP requests",
        f"Disk free: {disk_free} GB (need ~{0.5 + variants*0.2:.1f} GB)",
        f"Render time guess: ~{est_secs}s",
    ]
    if warnings:
        lines.append("Warnings: " + " | ".join(warnings))
    return Estimate(
        quality=quality,
        hear_model=str(budgets["hear_model"]),
        llm_calls=llm_calls,
        vision_calls=vision_calls,
        hunter_sources=sources,
        hunter_api_calls=api_calls,
        disk_free_gb=disk_free,
        disk_needed_gb=round(0.5 + variants * 0.2, 2),
        render_seconds_guess=est_secs,
        warnings=warnings,
        summary_lines=lines,
    )
