"""End-to-end Phase 5 'Haath' Render Engine orchestrator (`render/engine.py`) with `--range`, `--shots`, `--draft`, and QC."""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.errors import QCError, RenderError
from daddykaido.plugins.events import EventBus
from daddykaido.hunt.credits import build_credits_files
from daddykaido.project.models import Project, snap_to_frame
from daddykaido.render.assemble.concat import concat_video_segments
from daddykaido.render.assemble.overlays import plan_overlays
from daddykaido.render.assemble.polish import apply_polish_pass
from daddykaido.render.assemble.transitions import expand_segments_with_transitions, plan_transitions
from daddykaido.render.cache import SegmentCache
from daddykaido.render.caps import FFmpegCapabilities, detect_render_capabilities
from daddykaido.render.captions.ass import write_ass_file
from daddykaido.render.captions.fonts import contains_devanagari, resolve_best_font
from daddykaido.render.captions.layout import layout_project_captions
from daddykaido.render.captions.styles import resolve_caption_style
from daddykaido.render.contact_sheet import (
    generate_540p_review_proxy,
    generate_contact_sheet,
    generate_shot_thumbnails,
)
from daddykaido.render.encoders import select_video_encoder
from daddykaido.render.final_mux import (
    build_mastered_audio_for_plan,
    filter_captions_to_window,
    mux_final_mp4,
)
from daddykaido.render.plan import RenderPlan, build_render_plan
from daddykaido.render.presets import ExportPreset
from daddykaido.render.qc import RenderReport, run_qc_gates
from daddykaido.render.segment.shot import SegmentRenderResult, render_all_segments


@dataclass
class RenderEngineOutput:
    """Complete bundle of Phase 5 output deliverables and QC diagnostics."""

    final_mp4: Path
    report_json: Path
    plan_json: Path
    contact_sheet_jpg: Path | None
    proxy_540p_mp4: Path | None
    thumbs_dir: Path
    credits_dir: Path
    report: RenderReport
    plan: RenderPlan
    segment_results: list[SegmentRenderResult]
    elapsed_s: float


def render_project_to_mp4(
    project: Project,
    config: AppConfig,
    *,
    output_mp4: Path,
    project_dir: Path | None = None,
    preset_id: str | None = None,
    preset_override: ExportPreset | None = None,
    draft: bool = False,
    no_cache: bool = False,
    allow_placeholders: bool = False,
    jobs: int = 0,
    time_range: tuple[float, float] | None = None,
    only_shots: list[str] | None = None,
    enforce_qc: bool = True,
    generate_artifacts: bool = True,
    caps: FFmpegCapabilities | None = None,
    event_bus: EventBus | None = None,
) -> RenderEngineOutput:
    """Execute the full Phase 5 segment-based render pipeline, two-pass audio master, final mux, and QC gates."""
    t_start = time.perf_counter()
    active_caps = caps or detect_render_capabilities()
    if not active_caps.available:
        raise RenderError(
            "FFmpeg is not installed or not found on PATH.",
            fix_hint=active_caps.fix_hints.get("ffmpeg", "Install FFmpeg >= 5.1."),
        )

    ws = config.ensure_workspace()
    plan = build_render_plan(
        project,
        config,
        active_caps,
        preset_id=preset_id,
        draft=draft,
        allow_placeholders=allow_placeholders,
        time_range=time_range,
        only_shots=only_shots,
        project_dir=project_dir,
    )
    if preset_override is not None:
        plan.preset = preset_override
        if plan.segments:
            tl = snap_to_frame(sum(s.timeline_duration for s in plan.segments), plan.preset.fps)
            plan.total_timeline_duration = tl
            plan.expected_final_duration = snap_to_frame(tl + plan.end_hold_seconds, plan.preset.fps)

    if not plan.segments:
        raise RenderError(
            "RenderPlan contains zero segments to render.",
            fix_hint="Verify project has a non-empty video track and check any --range / --shots filters.",
        )

    encoder = select_video_encoder(active_caps, plan.preset, prefer_hw=config.render.prefer_hw_encoder)
    plan.encoder_name = encoder.name

    apply_polish_pass(plan, project, config, active_caps)
    plan_transitions(plan, project, active_caps)
    plan_overlays(plan, project)

    seg_sum = snap_to_frame(sum(s.render_duration for s in plan.segments), plan.preset.fps)
    if plan.expected_final_duration > seg_sum + (0.5 / plan.preset.fps):
        extra_tail = snap_to_frame(plan.expected_final_duration - seg_sum, plan.preset.fps)
        plan.segments[-1].render_duration = snap_to_frame(plan.segments[-1].render_duration + extra_tail, plan.preset.fps)
    else:
        plan.expected_final_duration = seg_sum

    all_cap_text = " ".join(
        b.text for t in project.tracks if t.kind == "caption" for b in t.captions
    ) + " " + " ".join((s.on_screen_text or "") for s in plan.segments)
    font_family, font_file, libass_fonts_dir = resolve_best_font(
        plan.captions.font_family,
        config.render.fonts_dir,
        needs_devanagari=contains_devanagari(all_cap_text),
    )
    plan.captions.font_family = font_family

    out_mp4 = output_mp4.expanduser().resolve()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    build_dir = out_mp4.parent / f".render_work_{project.id}"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
    build_dir.mkdir(parents=True, exist_ok=True)

    cache = SegmentCache(
        ws.cache / "render_segments",
        max_mb=config.render.cache_max_mb,
        enabled=(not no_cache),
    )

    seg_results = render_all_segments(
        plan,
        style=project.style,
        config=config,
        caps=active_caps,
        encoder=encoder,
        cache=cache,
        work_dir=build_dir / "segments",
        logs_dir=ws.logs / "render" / project.id,
        jobs=jobs or config.render.jobs,
        font_file=font_file,
        event_bus=event_bus,
    )

    assembled_pieces = expand_segments_with_transitions(
        [r.output_path for r in seg_results],
        [s.render_duration for s in plan.segments],
        plan.transitions,
        preset=plan.preset,
        encoder=encoder,
        work_dir=build_dir / "transitions",
    )
    concat_mp4, actual_video_dur = concat_video_segments(
        assembled_pieces,
        build_dir / "assembled_visual.mp4",
        expected_duration=plan.expected_final_duration,
        fps=plan.preset.fps,
        work_dir=build_dir,
    )
    target_dur = snap_to_frame(actual_video_dur, plan.preset.fps)
    plan.expected_final_duration = target_dur

    cards = layout_project_captions(
        project,
        width=plan.preset.width,
        height=plan.preset.height,
        total_duration=target_dur,
    )
    is_partial = bool(time_range or only_shots)
    if is_partial and plan.segments:
        w0 = plan.segments[0].timeline_start
        w1 = plan.segments[-1].timeline_start + plan.segments[-1].timeline_duration
        cards = filter_captions_to_window(cards, w0, w1)

    expected_words = [w for c in cards for w in c.all_source_words()]
    plan.captions.card_count = len(cards)
    plan.captions.word_count = len(expected_words)

    cap_style = resolve_caption_style(plan.captions.style_id)
    ass_path = write_ass_file(
        cards,
        build_dir / "captions.ass",
        width=plan.preset.width,
        height=plan.preset.height,
        style=cap_style,
        font_family=font_family,
        safe_zones=config.render.safe_zones,
        margin_v_override=project.export.get("caption_margin_v") if project.export else None,
    )

    master_wav = build_mastered_audio_for_plan(
        plan,
        project,
        config,
        target_dur=target_dur,
        cards=cards,
        is_partial=is_partial,
        audio_dir=build_dir / "audio",
        caps=active_caps,
    )

    mux_final_mp4(
        plan,
        project,
        config,
        concat_mp4=concat_mp4,
        master_wav=master_wav,
        out_mp4=out_mp4,
        target_dur=target_dur,
        cards=cards,
        ass_path=ass_path,
        cap_style=cap_style,
        font_file=font_file,
        libass_fonts_dir=libass_fonts_dir,
        encoder=encoder,
        caps=active_caps,
    )

    artifacts_dir = out_mp4.parent
    plan_json = artifacts_dir / "render_plan.json"
    plan_json.write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    contact_jpg: Path | None = None
    proxy_540: Path | None = None
    thumbs_dir = artifacts_dir / "shot_thumbs"
    credits_dir = artifacts_dir / "credits"

    if generate_artifacts:
        contact_jpg = generate_contact_sheet(
            out_mp4, artifacts_dir / "contact_sheet.jpg", font_file=font_file, caps=active_caps
        )
        generate_shot_thumbnails(out_mp4, plan, thumbs_dir)
        proxy_540 = (
            generate_540p_review_proxy(out_mp4, artifacts_dir / f"{out_mp4.stem}_proxy_540p.mp4")
            if (not plan.preset.is_draft and max(plan.preset.width, plan.preset.height) > 960)
            else out_mp4
        )
        build_credits_files(
            project,
            credits_dir,
            credit_pexels=config.hunt.credit_pexels_by_default,
            credit_pixabay=config.hunt.credit_pixabay_by_default,
        )

    report_json = artifacts_dir / "render_report.json"
    report = run_qc_gates(
        out_mp4,
        plan=plan,
        cards=cards,
        expected_words=expected_words,
        rendered_segment_count=len(seg_results),
        caps=active_caps,
        report_path=report_json,
        contact_sheet_path=str(contact_jpg) if contact_jpg else "",
        proxy_540p_path=str(proxy_540) if proxy_540 else "",
    )
    shutil.rmtree(build_dir, ignore_errors=True)

    if enforce_qc and not report.passed:
        failed = [f"{g.id} (measured={g.measured}, threshold={g.threshold})" for g in report.gates if not g.passed]
        raise QCError(
            f"Rendered video failed {len(failed)} QC gate(s): {', '.join(failed)}",
            fix_hint=f"Inspect '{report_json}' or run 'daddykaido render qc {out_mp4}'.",
            details={"failed_gates": failed, "report_path": str(report_json)},
        )

    return RenderEngineOutput(
        final_mp4=out_mp4,
        report_json=report_json,
        plan_json=plan_json,
        contact_sheet_jpg=contact_jpg,
        proxy_540p_mp4=proxy_540,
        thumbs_dir=thumbs_dir,
        credits_dir=credits_dir,
        report=report,
        plan=plan,
        segment_results=seg_results,
        elapsed_s=round(time.perf_counter() - t_start, 3),
    )
