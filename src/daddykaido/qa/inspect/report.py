"""Deterministic inspection orchestrator & `inspection.json` / `inspection.md` report writer."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.config import AppConfig, load_config
from daddykaido.project.models import Project
from daddykaido.qa.inspect.audio_check import inspect_audio_and_qc
from daddykaido.qa.inspect.captions_check import inspect_captions_and_legibility
from daddykaido.qa.inspect.color import inspect_color_and_duplicates
from daddykaido.qa.inspect.frames import ExtractedShotFrames, extract_rendered_shot_and_hook_frames
from daddykaido.qa.inspect.pacing import inspect_pacing_and_variety
from daddykaido.qa.inspect.technical import inspect_shot_technical
from daddykaido.qa.inspect.watermark import inspect_source_watermarks
from daddykaido.qa.models import QA_SCHEMA_VERSION, Issue
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.plan import RenderPlan, build_render_plan
from daddykaido.render.qc import RenderReport

_SEVERITY_RANK = {"blocker": 0, "major": 1, "minor": 2}


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


class InspectionReport(BaseModel):
    """Complete deterministic inspection payload written to `inspection.json` and `inspection.md`."""

    schema_version: str = QA_SCHEMA_VERSION
    project_id: str
    created_at: str = Field(default_factory=_utc_now)
    video_path: str = ""
    shot_count: int = 0
    issues: list[Issue] = Field(default_factory=list)
    technical_by_shot: dict[str, dict[str, Any]] = Field(default_factory=dict)
    watermark_by_shot: dict[str, dict[str, Any]] = Field(default_factory=dict)
    color_by_shot: dict[str, dict[str, Any]] = Field(default_factory=dict)
    captions_stats: dict[str, Any] = Field(default_factory=dict)
    pacing_stats: dict[str, Any] = Field(default_factory=dict)
    audio_stats: dict[str, Any] = Field(default_factory=dict)


def sort_issues(issues: list[Issue]) -> list[Issue]:
    """Sort issues deterministically by severity (`blocker` -> `major` -> `minor`), scope, shot_id, and type."""
    return sorted(
        issues,
        key=lambda x: (_SEVERITY_RANK.get(x.severity, 9), x.scope, x.shot_id or "", x.type),
    )


def format_inspection_markdown(report: InspectionReport) -> str:
    """Format a human-readable Markdown report referencing shot thumbnails and measured values."""
    lines = [
        f"# QA Deterministic Inspection — `{report.project_id}`",
        "",
        f"- **Created:** `{report.created_at}`",
        f"- **Rendered Video:** `{report.video_path or '(not rendered yet)'}`",
        f"- **Shots Inspected:** `{report.shot_count}`",
        f"- **Total Issues:** `{len(report.issues)}` ("
        f"`{sum(1 for i in report.issues if i.severity == 'blocker')}` blocker, "
        f"`{sum(1 for i in report.issues if i.severity == 'major')}` major, "
        f"`{sum(1 for i in report.issues if i.severity == 'minor')}` minor)",
        "",
        "## Summary Telemetry",
        f"- **Pacing:** `{json.dumps(report.pacing_stats)}`",
        f"- **Audio:** `{json.dumps(report.audio_stats)}`",
        f"- **Captions:** `{json.dumps(report.captions_stats)}`",
        "",
        "## Detected Issues (Sorted by Severity)",
    ]
    if not report.issues:
        lines.append("\n_No deterministic issues found._")
    else:
        for idx, iss in enumerate(report.issues, start=1):
            loc = f"shot `{iss.shot_id}`" if iss.shot_id else f"scope `{iss.scope}`"
            thumb_note = f" | thumb: `{iss.thumbnail_path}`" if iss.thumbnail_path else ""
            fixes_note = f" | suggested: `{', '.join(iss.suggested_fixes)}`" if iss.suggested_fixes else ""
            lines.append(
                f"{idx}. **[{iss.severity.upper()}] `{iss.type}`** ({loc}, conf={iss.confidence:.2f}){thumb_note}\n"
                f"   - {iss.evidence}{fixes_note}"
            )
    return "\n".join(lines) + "\n"


def write_inspection_files(report: InspectionReport, out_dir: Path) -> tuple[Path, Path]:
    """Write `inspection.json` and `inspection.md` into `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_p = out_dir / "inspection.json"
    md_p = out_dir / "inspection.md"
    json_p.write_text(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    md_p.write_text(format_inspection_markdown(report), encoding="utf-8")
    return json_p, md_p


def run_deterministic_inspection(
    project: Project,
    video_path: Path | None = None,
    plan: RenderPlan | None = None,
    qc_report: RenderReport | None = None,
    config: AppConfig | None = None,
    thumbs_dir: Path | None = None,
    out_dir: Path | None = None,
    only_shots: set[str] | None = None,
) -> tuple[InspectionReport, list[ExtractedShotFrames], list[tuple[float, Any]]]:
    """Run all 7 deterministic inspectors (always on, fast, zero API cost) and optionally save `inspection.{json,md}`."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    caps = detect_render_capabilities()
    active_plan = plan or build_render_plan(project, cfg, caps, draft=True)
    thresholds = cfg.qa.thresholds
    frame_cache = ws.cache / "qa_frames"

    shot_frames: list[ExtractedShotFrames] = []
    hook_frames: list[tuple[float, Any]] = []
    if video_path is not None and Path(video_path).is_file():
        shot_frames, hook_frames = extract_rendered_shot_and_hook_frames(
            Path(video_path),
            active_plan,
            target_width=thresholds.frame_sample_width,
            hook_window_s=thresholds.hook_window_s,
            cache_dir=frame_cache,
            thumbs_dir=thumbs_dir,
            only_shots=only_shots,
        )

    thumbs_by_shot = {sf.shot_id: sf.mid_jpg_path for sf in shot_frames if sf.mid_jpg_path}
    all_issues: list[Issue] = []

    tech_issues, tech_stats = inspect_shot_technical(shot_frames, active_plan, project, thresholds)
    all_issues.extend(tech_issues)

    wm_issues, wm_stats = inspect_source_watermarks(
        active_plan, thresholds, cache_dir=frame_cache, thumbs_by_shot=thumbs_by_shot, only_shots=only_shots
    )
    all_issues.extend(wm_issues)

    col_issues, col_stats = inspect_color_and_duplicates(shot_frames, project.style, thresholds)
    all_issues.extend(col_issues)

    cap_issues, cap_stats = inspect_captions_and_legibility(
        project, active_plan, video_path, cfg.render.safe_zones, thresholds, cache_dir=frame_cache
    )
    all_issues.extend(cap_issues)

    pace_issues, pace_stats = inspect_pacing_and_variety(active_plan, thresholds)
    all_issues.extend(pace_issues)

    aud_issues, aud_stats = inspect_audio_and_qc(
        project, active_plan, cfg, video_path, qc_report, thresholds, caps=caps
    )
    all_issues.extend(aud_issues)

    sorted_iss = sort_issues(all_issues)
    report = InspectionReport(
        project_id=project.id,
        video_path=str(video_path) if video_path else "",
        shot_count=len(active_plan.segments),
        issues=sorted_iss,
        technical_by_shot=tech_stats,
        watermark_by_shot=wm_stats,
        color_by_shot=col_stats,
        captions_stats=cap_stats,
        pacing_stats=pace_stats,
        audio_stats=aud_stats,
    )
    if out_dir is not None:
        write_inspection_files(report, out_dir)
    return report, shot_frames, hook_frames
