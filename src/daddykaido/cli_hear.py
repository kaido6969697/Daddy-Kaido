"""Typer CLI subcommands for Phase 2 'Kaan' (hear, hear show/fix/doctor, and models list/download/delete)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal, Optional

import typer
from typer.core import TyperGroup

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.commands import CommandRegistry
from daddykaido.errors import ValidationError
from daddykaido.hear.hardware import detect_hardware
from daddykaido.hear.model_manager import ModelManager
from daddykaido.hear.pipeline import rebuild_analysis_with_corrections, run_hear_pipeline
from daddykaido.hear.report import format_analysis_markdown, load_voice_analysis
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Project


class _HearDefaultGroup(TyperGroup):
    """Route 'daddykaido hear <AUDIO_FILE>' directly to 'run' while keeping 'show', 'fix', and 'doctor'."""

    def resolve_command(self, ctx: Any, args: list[str]) -> tuple[str | None, Any, list[str]]:
        if args and not args[0].startswith("-") and args[0] not in self.commands:
            return super().resolve_command(ctx, ["run", *args])
        return super().resolve_command(ctx, args)


hear_app = typer.Typer(
    cls=_HearDefaultGroup,
    help="Phase 2 'Kaan' (Hear): transcribe, align, analyze prosody, and rank voiceover cut points.",
    no_args_is_help=True,
)
models_app = typer.Typer(help="Manage local offline Whisper models (tiny, base, small, medium, large-v3).")


def execute_hear_run(
    audio: Path,
    script: Optional[Path] = None,
    language: str = "auto",
    output_script: Literal["as_asr", "roman", "devanagari"] = "as_asr",
    engine: Optional[str] = None,
    model: Optional[str] = None,
    clean_silence: bool = False,
    project_file: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    as_json: bool = False,
) -> None:
    """Shared implementation for 'daddykaido hear <AUDIO>' and 'daddykaido hear run <AUDIO>'."""
    try:
        rt = RuntimeBundle()
        script_txt = Path(script).expanduser().read_text(encoding="utf-8") if script else None
        dest_dir = Path(out_dir).expanduser().resolve() if out_dir else Path(audio).expanduser().resolve().parent

        analysis = run_hear_pipeline(
            audio_path=audio,
            script_text=script_txt,
            language=language,
            output_script=output_script,
            engine_name=engine,
            model_name=model,
            clean_silence=clean_silence,
            out_dir=dest_dir,
            config=rt.config,
        )
        json_file = dest_dir / "voice_analysis.json"
        md_file = dest_dir / "analysis.md"

        imported_info: dict[str, object] | None = None
        if project_file is not None:
            p_target = Path(project_file).expanduser().resolve()
            proj = load_project(p_target) if p_target.is_file() else Project(name=audio.stem)
            cmd = CommandRegistry().create(
                "import_voiceover",
                proj,
                audio_path=str(Path(audio).expanduser().resolve()),
                analysis_path=str(json_file),
            )
            imp_res = cmd.execute()
            save_project(proj, p_target)
            imported_info = {"project_path": str(p_target), **imp_res["data"]}

        payload: dict[str, object] = {
            "ok": True,
            "engine": analysis.engine_used,
            "model": analysis.model_used,
            "duration": analysis.audio.duration,
            "language": analysis.language.detected_language,
            "words": len(analysis.words),
            "sentences": len(analysis.sentences),
            "beats": len(analysis.beats),
            "sections": len(analysis.sections),
            "cut_candidates": len(analysis.cut_candidates),
            "voice_analysis_path": str(json_file),
            "analysis_md_path": str(md_file),
            "project_import": imported_info,
            "warnings": analysis.warnings,
        }
        human = (
            f"[green]Heard '{audio.name}'[/green] ({analysis.audio.duration:.2f}s, {len(analysis.words)} words, "
            f"{len(analysis.cut_candidates)} cut candidates)\n"
            f"  JSON: {json_file}\n  Report: {md_file}"
            + (f"\n  Project updated: {imported_info['project_path']}" if imported_info else "")
        )
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@hear_app.command("run")
def hear_run_cmd(
    audio: Path = typer.Argument(..., help="Voiceover audio or video file path."),
    script: Optional[Path] = typer.Option(None, "--script", help="Optional plain-text script for DP alignment."),
    language: str = typer.Option("auto", "--language", help="Language code: auto, en, hi, ur."),
    output_script: str = typer.Option("as_asr", "--output-script", help="Script rendering: as_asr, roman, devanagari."),
    engine: Optional[str] = typer.Option(None, "--engine", help="STT engine: faster_whisper, whisper_cpp, groq, fake."),
    model: Optional[str] = typer.Option(None, "--model", help="Whisper model size (e.g. tiny, base, small, medium, large-v3)."),
    clean_silence: bool = typer.Option(False, "--clean-silence", help="Export pause-shortened WAV with TimeMap."),
    project: Optional[Path] = typer.Option(None, "--project", help="Create or update a Daddy Kaido JSON project."),
    out: Optional[Path] = typer.Option(None, "--out", help="Output folder for voice_analysis.json and analysis.md."),
    as_json: bool = JsonOpt,
) -> None:
    """Analyze a voiceover file into voice_analysis.json, analysis.md, and optional Project timeline."""
    scr_mode: Literal["as_asr", "roman", "devanagari"] = (
        output_script if output_script in ("as_asr", "roman", "devanagari") else "as_asr"  # type: ignore[assignment]
    )
    execute_hear_run(audio, script, language, scr_mode, engine, model, clean_silence, project, out, as_json)


@hear_app.command("show")
def hear_show_cmd(
    analysis_path: Path = typer.Argument(..., help="Path to voice_analysis.json."),
    as_json: bool = JsonOpt,
) -> None:
    """Display the compact LLM-ready summary of an existing voice_analysis.json."""
    try:
        RuntimeBundle()
        analysis = load_voice_analysis(analysis_path)
        md = format_analysis_markdown(analysis)
        emit_output(
            {"ok": True, "analysis": analysis.model_dump(mode="json"), "markdown": md},
            as_json,
            md,
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@hear_app.command("fix")
def hear_fix_cmd(
    analysis_path: Path = typer.Argument(..., help="Path to voice_analysis.json."),
    corrections_path: Path = typer.Argument(..., help="JSON file mapping word_id -> corrected text."),
    as_json: bool = JsonOpt,
) -> None:
    """Apply manual word_id corrections and rebuild prosody/segments/cuts/reports without re-running ASR."""
    try:
        RuntimeBundle()
        analysis = load_voice_analysis(analysis_path)
        raw_corr = json.loads(Path(corrections_path).expanduser().read_text(encoding="utf-8"))
        if not isinstance(raw_corr, dict):
            raise ValidationError(
                "Corrections JSON must be an object mapping word_id -> new text.",
                fix_hint='Format corrections.json as {"w_1234abcd": "corrected word"}.',
            )
        corr_map = {str(k): str(v) for k, v in raw_corr.items()}
        rebuilt = rebuild_analysis_with_corrections(analysis, corr_map, out_analysis_path=analysis_path)
        emit_output(
            {"ok": True, "updated_words": len(rebuilt.words), "path": str(Path(analysis_path).resolve())},
            as_json,
            f"[green]Updated '{analysis_path}' with {len(corr_map)} correction(s) without re-running ASR.[/green]",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@hear_app.command("doctor")
def hear_doctor_cmd(as_json: bool = JsonOpt) -> None:
    """Inspect CPU, RAM, CUDA, Termux, and installed engines to recommend the best Whisper model."""
    try:
        rt = RuntimeBundle()
        hw = detect_hardware(whisper_cpp_bin=rt.config.hear.whisper_cpp_bin)
        mgr = ModelManager(rt.config.hear.models_dir)
        installed_models = [m.name for m in mgr.list_models() if m.installed]
        payload = {"ok": True, "hardware": hw.model_dump(), "installed_models": installed_models}
        human = (
            f"[bold]Hear ('Kaan') Doctor[/bold]\n"
            f"  OS/Arch: {hw.os_name} ({hw.machine}) | Termux={hw.is_termux}\n"
            f"  CPU/RAM: {hw.cpu_cores} core(s), {hw.ram_gb} GB RAM | CUDA={hw.cuda_available}\n"
            f"  Backends: faster-whisper={hw.faster_whisper_installed} | whisper.cpp={hw.whisper_cpp_found}\n"
            f"  Recommended: engine='{hw.recommended_engine}', model='{hw.recommended_model}', compute='{hw.recommended_compute_type}' (~{hw.estimated_realtime_factor}x realtime)\n"
            f"  Downloaded Models: {', '.join(installed_models) or '(none — run daddykaido models download ' + hw.recommended_model + ')'}"
        )
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@models_app.command("list")
def models_list_cmd(as_json: bool = JsonOpt) -> None:
    """List supported Whisper models and local installation status."""
    try:
        rt = RuntimeBundle()
        mgr = ModelManager(rt.config.hear.models_dir)
        models = [m.model_dump() for m in mgr.list_models()]
        lines = [
            f"- {m['name']:8s} (~{m['approx_mb']:4d} MB) [{'INSTALLED' if m['installed'] else 'not downloaded'}] -> {m['local_dir']}"
            for m in models
        ]
        emit_output({"ok": True, "models": models}, as_json, "Whisper Models:\n" + "\n".join(lines))
    except Exception as exc:
        handle_cli_error(exc, as_json)


@models_app.command("download")
def models_download_cmd(
    model_name: str = typer.Argument(..., help="Model size: tiny, base, small, medium, large-v3."),
    as_json: bool = JsonOpt,
) -> None:
    """Download a Whisper model into ~/.daddykaido/models with disk check and resume support."""
    try:
        rt = RuntimeBundle()
        mgr = ModelManager(rt.config.hear.models_dir)
        dest = mgr.download(model_name, notice_cb=(None if as_json else rt.console.print))
        emit_output(
            {"ok": True, "model": model_name, "path": str(dest)},
            as_json,
            f"[green]Model '{model_name}' ready at {dest}[/green]",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@models_app.command("delete")
def models_delete_cmd(
    model_name: str = typer.Argument(..., help="Model size to delete."),
    as_json: bool = JsonOpt,
) -> None:
    """Delete a locally downloaded Whisper model."""
    try:
        rt = RuntimeBundle()
        mgr = ModelManager(rt.config.hear.models_dir)
        removed = mgr.delete(model_name)
        emit_output(
            {"ok": True, "model": model_name, "deleted": removed},
            as_json,
            f"Deleted model '{model_name}'." if removed else f"Model '{model_name}' was not installed.",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)
