"""Typer CLI commands for Phase 5 'Haath' Render Engine: `render` (run, plan, qc, doctor) & `export presets`."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import typer
from typer.core import TyperGroup

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.errors import QCError, RenderError
from daddykaido.project.io import load_project, save_project
from daddykaido.render.assemble.overlays import plan_overlays
from daddykaido.render.assemble.polish import apply_polish_pass
from daddykaido.render.assemble.transitions import plan_transitions
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.encoders import select_video_encoder
from daddykaido.render.engine import render_project_to_mp4
from daddykaido.render.plan import build_render_plan
from daddykaido.render.presets import list_export_presets
from daddykaido.render.qc import run_qc_gates


class DefaultRenderGroup(TyperGroup):
    """Route `daddykaido render <project.json> ...` to `run` while preserving `plan|qc|doctor`."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and args[0] not in ("-h", "--help"):
            args = ["run", *args]
        return super().parse_args(ctx, args)


render_app = typer.Typer(
    cls=DefaultRenderGroup,
    help="Phase 5 'Haath' (Render Engine): segment render, transitions, captions, audio mastering, and QC.",
)
export_app = typer.Typer(help="Inspect platform export presets.")


def _parse_range_opt(raw: str | None) -> tuple[float, float] | None:
    if not raw:
        return None
    if ":" not in raw:
        raise RenderError("Invalid --range format (expected 'START:END', e.g. '10:25').")
    s_str, e_str = raw.split(":", 1)
    try:
        t0, t1 = float(s_str), float(e_str)
    except ValueError as exc:
        raise RenderError(f"Non-numeric --range '{raw}'.") from exc
    if t1 <= t0 or t0 < 0:
        raise RenderError(f"--range END must be > START >= 0 (got '{raw}').")
    return (t0, t1)


@render_app.command("run")
def render_run(
    project_path: Path = typer.Argument(..., help="Path to project JSON file."),
    out: Optional[Path] = typer.Option(None, "--out", "-o", help="Output .mp4 path (defaults to workspace output/<project>.mp4)."),
    preset: Optional[str] = typer.Option(None, "--preset", help="Export preset ID (shorts_1080p, youtube_1080p, youtube_4k, draft_540)."),
    draft: bool = typer.Option(False, "--draft", help="Fast 540p iteration render (5-10x faster)."),
    range_opt: Optional[str] = typer.Option(None, "--range", help="Render only time window 'START:END' in seconds (e.g. '10:25')."),
    shots: Optional[str] = typer.Option(None, "--shots", help="Comma-separated shot IDs to render (e.g. 's01,s02,s03')."),
    no_cache: bool = typer.Option(False, "--no-cache", help="Bypass content-addressed segment cache."),
    allow_placeholders: bool = typer.Option(False, "--allow-placeholders", help="Render 'MISSING ASSET' slates for unresolved shots."),
    jobs: int = typer.Option(0, "--jobs", "-j", help="Parallel segment workers (0 = auto)."),
    skip_qc: bool = typer.Option(False, "--skip-qc", help="Record QC report without raising non-zero exit on gate failure."),
    as_json: bool = JsonOpt,
) -> None:
    """Render a project into a finished, loudness-mastered MP4 with automatic QC gates."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        ws = rt.config.ensure_workspace()
        out_mp4 = out.expanduser() if out else (ws.output / proj.id / f"{proj.id}.mp4")
        t_range = _parse_range_opt(range_opt)
        shot_list = [s.strip() for s in shots.split(",") if s.strip()] if shots else None

        res = render_project_to_mp4(
            proj,
            rt.config,
            output_mp4=out_mp4,
            project_dir=project_path.expanduser().resolve().parent,
            preset_id=preset,
            draft=draft,
            no_cache=no_cache,
            allow_placeholders=allow_placeholders,
            jobs=jobs,
            time_range=t_range,
            only_shots=shot_list,
            enforce_qc=(not skip_qc),
        )
        save_project(proj, project_path)
        payload = {
            "ok": True,
            "final_mp4": str(res.final_mp4),
            "report_json": str(res.report_json),
            "plan_json": str(res.plan_json),
            "contact_sheet_jpg": str(res.contact_sheet_jpg) if res.contact_sheet_jpg else "",
            "proxy_540p_mp4": str(res.proxy_540p_mp4) if res.proxy_540p_mp4 else "",
            "duration_s": res.report.duration_s,
            "integrated_lufs": res.report.integrated_lufs,
            "true_peak_dbtp": res.report.true_peak_dbtp,
            "cache_hits": sum(1 for r in res.segment_results if r.cache_hit),
            "segment_count": len(res.segment_results),
            "passed_qc": res.report.passed,
            "elapsed_s": res.elapsed_s,
        }
        human = (
            f"[green]Rendered {res.final_mp4}[/green] ({res.report.duration_s:.2f}s, "
            f"{res.report.integrated_lufs:.1f} LUFS, {res.report.true_peak_dbtp:.1f} dBTP, QC={'PASS' if res.report.passed else 'FAIL'})"
        )
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@render_app.command("plan")
def render_plan_cmd(
    project_path: Path = typer.Argument(..., help="Path to project JSON file."),
    preset: Optional[str] = typer.Option(None, "--preset", help="Optional export preset ID."),
    draft: bool = typer.Option(False, "--draft", help="Plan with draft_540 preset."),
    as_json: bool = JsonOpt,
) -> None:
    """Build and inspect the complete `RenderPlan` IR without running FFmpeg."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        caps = detect_render_capabilities()
        plan = build_render_plan(
            proj,
            rt.config,
            caps,
            preset_id=preset,
            draft=draft,
            project_dir=project_path.expanduser().resolve().parent,
        )
        enc = select_video_encoder(caps, plan.preset, prefer_hw=rt.config.render.prefer_hw_encoder)
        plan.encoder_name = enc.name
        apply_polish_pass(plan, proj, rt.config, caps)
        plan_transitions(plan, proj, caps)
        plan_overlays(plan, proj)
        data = {"ok": True, "plan": plan.model_dump(mode="json")}
        human = (
            f"RenderPlan '{plan.project_name}': {len(plan.segments)} segments, "
            f"preset={plan.preset.id} ({plan.preset.width}x{plan.preset.height}@{plan.preset.fps}fps), "
            f"encoder={plan.encoder_name}, expected_duration={plan.expected_final_duration:.2f}s"
        )
        emit_output(data, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@render_app.command("qc")
def render_qc_cmd(
    video_path: Path = typer.Argument(..., help="Rendered .mp4 file to verify."),
    report_out: Optional[Path] = typer.Option(None, "--report", help="Optional path to write render_report.json."),
    strict: bool = typer.Option(False, "--strict", help="Exit non-zero if any QC gate fails."),
    as_json: bool = JsonOpt,
) -> None:
    """Run all Phase 5 automatic QC gates against an existing rendered MP4."""
    try:
        RuntimeBundle()
        rep = run_qc_gates(video_path.expanduser().resolve(), report_path=report_out)
        if strict and not rep.passed:
            failed = [g.id for g in rep.gates if not g.passed]
            raise QCError(f"QC failed gates: {', '.join(failed)}", details=rep.model_dump(mode="json"))
        lines = [f"QC {'PASS' if rep.passed else 'FAIL'} — {rep.video_path} ({rep.duration_s:.2f}s, {rep.integrated_lufs:.1f} LUFS)"]
        for g in rep.gates:
            lines.append(f"  [{'PASS' if g.passed else 'FAIL'}] {g.id}: measured={g.measured} (threshold {g.threshold})")
        emit_output({"ok": rep.passed, "report": rep.model_dump(mode="json")}, as_json, "\n".join(lines))
    except Exception as exc:
        handle_cli_error(exc, as_json)


@render_app.command("doctor")
def render_doctor_cmd(as_json: bool = JsonOpt) -> None:
    """Inspect FFmpeg version, compiled filters, hardware encoders, xfade transitions, and fix_hints."""
    try:
        RuntimeBundle()
        caps = detect_render_capabilities()
        payload = {"ok": caps.available, "capabilities": caps.model_dump(mode="json")}
        enabled_f = sum(1 for v in caps.filters.values() if v)
        human = (
            f"FFmpeg: {caps.version_banner or 'MISSING'}\n"
            f"Filters available: {enabled_f}/{len(caps.filters)} | xfade transitions: {len(caps.xfade_transitions)}\n"
            + ("\n".join(f"Warning: {w}" for w in caps.warnings) if caps.warnings else "All core Phase 5 filters ready.")
        )
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@export_app.command("presets")
def export_presets_cmd(as_json: bool = JsonOpt) -> None:
    """List all built-in platform export presets."""
    try:
        presets = [p.model_dump(mode="json") for p in list_export_presets()]
        human = "\n".join(
            f"- {p['id']}: {p['width']}x{p['height']}@{p['fps']}fps ({p['video_codec']} CRF {p['crf']}, {p['target_lufs']} LUFS) — {p['description']}"
            for p in presets
        )
        emit_output({"ok": True, "presets": presets}, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)
