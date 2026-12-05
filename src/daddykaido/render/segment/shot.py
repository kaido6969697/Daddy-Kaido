"""Single-shot isolated segment renderer + `ThreadPoolExecutor` parallel orchestrator with cache & structured events."""

from __future__ import annotations

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.errors import MediaError, RenderError
from daddykaido.plugins.events import EventBus
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import StyleBible
from daddykaido.render.cache import SegmentCache
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.encoders import SelectedEncoder
from daddykaido.render.plan import RenderPlan, SegmentSpec
from daddykaido.render.presets import ExportPreset
from daddykaido.render.segment.fit import choose_fit_mode
from daddykaido.render.segment.media_graph import build_segment_graph_and_inputs


@dataclass
class SegmentRenderResult:
    """Output artifact and diagnostics for one rendered segment."""

    index: int
    shot_id: str
    output_path: Path
    cache_hit: bool
    cache_key: str
    speed_strategy: str
    fit_mode: str
    elapsed_ms: float
    log_path: Path | None = None


def _hash_asset_fast(path_str: str, precomputed_sha: str = "") -> str:
    if precomputed_sha:
        return precomputed_sha
    p = Path(path_str)
    if not p.is_file():
        return hashlib.sha256(path_str.encode("utf-8")).hexdigest()
    st = p.stat()
    h = hashlib.sha256()
    h.update(f"{p.name}:{st.st_size}:{int(st.st_mtime_ns)}:".encode("utf-8"))
    with p.open("rb") as fh:
        h.update(fh.read(65536))
    return h.hexdigest()


def render_single_segment(
    spec: SegmentSpec,
    *,
    preset: ExportPreset,
    style: StyleBible,
    config: AppConfig,
    caps: FFmpegCapabilities,
    encoder: SelectedEncoder,
    cache: SegmentCache,
    work_dir: Path,
    logs_dir: Path,
    allow_placeholders: bool = False,
    font_file: Path | None = None,
) -> SegmentRenderResult:
    """Render one `SegmentSpec` into an isolated CFR, SAR=1, yuv420p video-only MP4 segment."""
    t0 = time.perf_counter()
    if spec.source_kind == "missing_placeholder" and not allow_placeholders:
        raise RenderError(
            f"Shot '{spec.shot_id}' (asset '{spec.asset_id}') is unresolved on disk: '{spec.asset_path}'.",
            fix_hint="Run 'daddykaido hunt <project>' first, or pass '--allow-placeholders' for a draft render.",
        )

    eff_fit = choose_fit_mode(
        spec.fit_mode,
        spec.source_width,
        spec.source_height,
        preset.width,
        preset.height,
        max_upscale_factor=config.render.max_upscale_factor,
    )
    spec.fit_mode = eff_fit
    asset_sha = _hash_asset_fast(spec.asset_path, spec.asset_sha256)

    key = SegmentCache.compute_key(
        asset_sha256=asset_sha,
        shot_spec={
            "source_kind": spec.source_kind,
            "shot_type": spec.shot_type,
            "render_duration": round(spec.render_duration, 4),
            "in_point": round(spec.in_point, 4),
            "fit_mode": eff_fit,
            "motion": spec.motion,
            "motion_intensity": round(spec.motion_intensity, 3),
            "punch_in_scale": round(spec.punch_in_scale, 3),
            "flash_start_frames": spec.flash_start_frames,
            "on_screen_text": spec.on_screen_text or "",
            "narration_text": spec.narration_text if spec.source_kind == "generated" else "",
            "min_slowdown": config.render.min_slowdown_factor,
            "max_freeze": config.render.max_freeze_hold_s,
            "normalize_exposure": config.render.normalize_exposure,
        },
        style_spec=style.model_dump(mode="json"),
        preset_spec={
            "w": preset.width,
            "h": preset.height,
            "fps": preset.fps,
            "pix_fmt": preset.pix_fmt,
            "draft": preset.is_draft,
            "vignette": config.render.polish.subtle_vignette and config.render.polish.enabled,
        },
    )
    spec.cache_key = key

    work_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = work_dir / f"seg_{spec.index:04d}_{spec.shot_id}.mp4"
    hit_path = cache.lookup(key, dest_path=out_mp4)
    if hit_path is not None and hit_path.is_file():
        meta = cache.load_metadata(key)
        strat = str(meta.get("speed_strategy", spec.speed_strategy))
        spec.speed_strategy = strat  # type: ignore[assignment]
        return SegmentRenderResult(
            index=spec.index,
            shot_id=spec.shot_id,
            output_path=out_mp4,
            cache_hit=True,
            cache_key=key,
            speed_strategy=strat,
            fit_mode=eff_fit,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    graph, in_args, speed_strategy = build_segment_graph_and_inputs(
        spec,
        eff_fit=eff_fit,
        preset=preset,
        style=style,
        config=config,
        caps=caps,
        font_file=font_file,
    )
    spec.speed_strategy = speed_strategy  # type: ignore[assignment]
    fc_str = graph.compile()
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / f"seg_{spec.index:04d}_{spec.shot_id}.log"

    tmp_out = out_mp4.with_suffix(".tmp.mp4")
    cmd_args = [
        "-y",
        *in_args,
        "-filter_complex",
        fc_str,
        *graph.map_args(),
        "-an",
        "-r",
        str(round(preset.fps, 4)),
        *encoder.video_args(preset, intermediate=True),
        "-t",
        f"{spec.render_duration:.4f}",
        str(tmp_out),
    ]
    try:
        proc = run_ffmpeg(cmd_args, timeout_seconds=240.0)
        log_file.write_text(
            f"CMD: ffmpeg {' '.join(cmd_args)}\n\nSTDERR:\n{proc.stderr or ''}\n", encoding="utf-8"
        )
    except MediaError as exc:
        log_file.write_text(f"FAILED CMD: ffmpeg {' '.join(cmd_args)}\n\nERROR:\n{exc}\n", encoding="utf-8")
        raise RenderError(
            f"Failed rendering segment #{spec.index} ('{spec.shot_id}'): {exc}",
            fix_hint=f"Inspect segment log at '{log_file}'.",
            details={"shot_id": spec.shot_id, "log_path": str(log_file)},
        ) from exc

    tmp_out.replace(out_mp4)
    cache.store(key, out_mp4, metadata={"speed_strategy": speed_strategy, "fit_mode": eff_fit})
    return SegmentRenderResult(
        index=spec.index,
        shot_id=spec.shot_id,
        output_path=out_mp4,
        cache_hit=False,
        cache_key=key,
        speed_strategy=speed_strategy,
        fit_mode=eff_fit,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        log_path=log_file,
    )


def render_all_segments(
    plan: RenderPlan,
    *,
    style: StyleBible,
    config: AppConfig,
    caps: FFmpegCapabilities,
    encoder: SelectedEncoder,
    cache: SegmentCache,
    work_dir: Path,
    logs_dir: Path,
    jobs: int = 0,
    font_file: Path | None = None,
    event_bus: EventBus | None = None,
) -> list[SegmentRenderResult]:
    """Render all segments in parallel (`ThreadPoolExecutor`, default `max(1, cpu_count - 1)`) emitting `render.progress`."""
    work_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    total = len(plan.segments)
    if total == 0:
        return []

    cpu_n = os.cpu_count() or 2
    workers = max(1, int(jobs)) if jobs > 0 else (1 if caps.is_termux else max(1, min(4, cpu_n - 1)))
    results_by_idx: dict[int, SegmentRenderResult] = {}
    completed_count = 0

    def _run_one(seg: SegmentSpec) -> SegmentRenderResult:
        return render_single_segment(
            seg,
            preset=plan.preset,
            style=style,
            config=config,
            caps=caps,
            encoder=encoder,
            cache=cache,
            work_dir=work_dir,
            logs_dir=logs_dir,
            allow_placeholders=plan.allow_placeholders,
            font_file=font_file,
        )

    def _emit(res: SegmentRenderResult) -> None:
        nonlocal completed_count
        results_by_idx[res.index] = res
        completed_count += 1
        if event_bus is not None:
            event_bus.emit(
                "render.progress",
                {
                    "stage": "segments",
                    "completed": completed_count,
                    "total": total,
                    "shot_id": res.shot_id,
                    "cache_hit": res.cache_hit,
                },
            )

    if workers == 1 or total == 1:
        for seg in plan.segments:
            _emit(_run_one(seg))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            fut_map = {pool.submit(_run_one, seg): seg for seg in plan.segments}
            for fut in as_completed(fut_map):
                _emit(fut.result())

    return [results_by_idx[i] for i in range(total)]
