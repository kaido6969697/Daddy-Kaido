"""Batch processing: make-batch FOLDER processes many voiceovers sequentially."""

from __future__ import annotations

import time
from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.pipeline.jobs import JobManager

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma"}


def collect_voice_files(folder: Path) -> list[Path]:
    """List audio files in folder (non-recursive, sorted)."""
    if not folder.is_dir():
        return []
    return sorted([p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS])


def run_batch(
    folder: Path,
    config: AppConfig | None = None,
    quality: str = "balanced",
    brief: str = "",
    niche: str = "",
    fmt: str = "short",
) -> list[dict[str, object]]:
    """Process all voice files in folder via make pipeline sequentially with isolation."""
    cfg = config or load_config()
    jm = JobManager(config=cfg)
    voices = collect_voice_files(folder)
    results: list[dict[str, object]] = []
    for voice in voices:
        try:
            from daddykaido.pipeline.make import run_make

            params = {"voice": str(voice), "brief": brief, "niche": niche, "format": fmt, "quality": quality}
            job = jm.create("make", params)
            # run synchronously; isolate failures
            info = run_make(voice_path=voice, config=cfg, brief=brief, niche=niche, fmt=fmt, quality=quality, job_id=job["id"])
            results.append({"voice": str(voice), "ok": True, "job_id": job["id"], "info": info})
        except Exception as exc:
            results.append({"voice": str(voice), "ok": False, "error": str(exc)})
    return results
