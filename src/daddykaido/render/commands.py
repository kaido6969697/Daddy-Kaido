"""Phase 5 timeline & orchestration commands (`set_export` and `render_project`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.config import load_config
from daddykaido.errors import CommandError
from daddykaido.render.engine import render_project_to_mp4
from daddykaido.render.presets import BUILTIN_EXPORT_PRESETS


class SetExportParams(BaseModel):
    """Parameters for `set_export` — stores default export preset, caption style, fit mode & overlays on `project.export`."""

    preset: str = Field(default="shorts_1080p", description="Export preset ID (shorts_1080p, youtube_1080p, youtube_4k, draft_540).")
    caption_style: str | None = Field(default=None, description="Optional caption style override (bold_pop, minimal_lower, highlight_box, karaoke_sweep).")
    fit_mode: Literal["fill", "blur_bg"] | None = Field(default=None, description="Aspect-ratio fit mode override.")
    progress_bar: bool | None = Field(default=None, description="Enable/disable animated progress bar overlay.")
    watermark_text: str | None = Field(default=None, description="Optional watermark text.")


class SetExportCommand(BaseCommand):
    """Persist export & finishing configuration onto `project.export`."""

    command_name = "set_export"
    description = "Configure project export preset, caption style, fit mode, progress bar, and watermark."
    args_model = SetExportParams

    def _apply(self) -> dict[str, Any]:
        p: SetExportParams = self.params  # type: ignore[assignment]
        if p.preset not in BUILTIN_EXPORT_PRESETS:
            raise CommandError(
                f"Unknown export preset '{p.preset}'.",
                fix_hint=f"Valid presets: {', '.join(sorted(BUILTIN_EXPORT_PRESETS))}",
            )
        exp = dict(self.project.export or {})
        exp["preset"] = p.preset
        if p.caption_style is not None:
            exp["caption_style"] = p.caption_style
            self.project.style.caption_style = p.caption_style
        if p.fit_mode is not None:
            exp["fit_mode"] = p.fit_mode
        if p.progress_bar is not None:
            exp["progress_bar"] = p.progress_bar
        if p.watermark_text is not None:
            exp["watermark_text"] = p.watermark_text
        self.project.export = exp
        return make_result(True, f"Updated project export preset to '{p.preset}'.", data={"export": exp})


class RenderProjectParams(BaseModel):
    """Parameters for `render_project` — renders the `Project` into a finished MP4 + `render_report.json`."""

    output_path: str = Field(..., description="Destination path for the rendered MP4.")
    preset: str | None = Field(default=None, description="Optional export preset override.")
    draft: bool = Field(default=False, description="Fast 540p iteration render.")
    no_cache: bool = Field(default=False, description="Bypass segment SHA-256 cache.")
    allow_placeholders: bool = Field(default=False, description="Render 'MISSING ASSET' slates for unresolved shots.")
    jobs: int = Field(default=0, ge=0, le=64, description="Parallel segment workers (0 = auto).")
    enforce_qc: bool = Field(default=True, description="Fail command if any Phase 5 QC gate fails.")


class RenderProjectCommand(BaseCommand):
    """Render the current `Project` into a mastered MP4 and attach output diagnostics."""

    command_name = "render_project"
    description = "Render project timeline into a mastered platform MP4 with captions, audio ducking, and QC gates."
    args_model = RenderProjectParams

    def _apply(self) -> dict[str, Any]:
        p: RenderProjectParams = self.params  # type: ignore[assignment]
        cfg = load_config()
        out = render_project_to_mp4(
            self.project,
            cfg,
            output_mp4=Path(p.output_path),
            preset_id=p.preset,
            draft=p.draft,
            no_cache=p.no_cache,
            allow_placeholders=p.allow_placeholders,
            jobs=p.jobs,
            enforce_qc=p.enforce_qc,
        )
        exp = dict(self.project.export or {})
        exp["last_rendered_mp4"] = str(out.final_mp4)
        exp["last_report_json"] = str(out.report_json)
        self.project.export = exp
        return make_result(
            True,
            f"Rendered '{out.final_mp4.name}' ({out.report.duration_s:.2f}s, {out.report.integrated_lufs:.1f} LUFS).",
            data={
                "final_mp4": str(out.final_mp4),
                "report_json": str(out.report_json),
                "passed_qc": out.report.passed,
                "duration_s": out.report.duration_s,
                "lufs": out.report.integrated_lufs,
            },
        )
