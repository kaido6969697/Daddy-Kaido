"""CLI for make, make-batch, estimate."""

from __future__ import annotations

from pathlib import Path
import typer
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error

make_app = typer.Typer(help="One-command pipeline: make video from voiceover.")

@make_app.command("make")
def cmd_make(
    voice: Path = typer.Argument(..., help="Voiceover audio file (mp3/wav/m4a)."),
    script: Path | None = typer.Option(None, "--script", help="Optional transcript/script file."),
    brief: str = typer.Option("", "--brief", help="Editorial brief (tone, keywords)."),
    niche: str = typer.Option("general", "--niche", help="Content niche."),
    fmt: str = typer.Option("short", "--format", help="short|long."),
    channel: str = typer.Option("", "--channel", help="Channel kit name."),
    style: str = typer.Option("", "--style", help="Style preset."),
    variants: int = typer.Option(0, "--variants", help="Number of A/B variants (0-4)."),
    quality: str = typer.Option("balanced", "--quality", help="draft|balanced|best."),
    privacy: bool = typer.Option(False, "--privacy", help="Privacy mode (disables cloud STT/vision)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print estimates only, do not run."),
    resume: str = typer.Option("", "--resume", help="Resume job ID."),
    as_json: bool = JsonOpt,
) -> None:
    """Run the full make pipeline: hear -> brain -> hunt -> render -> qa -> publish."""
    try:
        from daddykaido.pipeline.estimate import estimate_job
        from daddykaido.pipeline.make import run_make
        from daddykaido.pipeline.jobs import JobManager
        rt = RuntimeBundle()
        est = estimate_job(voice, rt.config, quality=quality, variants=variants, privacy=privacy)
        if not as_json:
            for line in est.summary_lines:
                rt.console.print(f"[dim]{line}[/dim]")
        if dry_run:
            emit_output({"ok": True, "dry_run": True, "estimate": est.model_dump()}, as_json, est.to_text())
            return
        jm = JobManager(config=rt.config)
        job = jm.create("make", {"voice": str(voice), "script": str(script) if script else "", "brief": brief, "niche": niche, "format": fmt, "quality": quality, "privacy": privacy})
        if resume:
            params = jm.resume_params(resume) or {}
            voice = Path(params.get("voice", str(voice)))
            job = jm.get(resume) or job  # type: ignore
        result = run_make(voice_path=voice, config=rt.config, script_path=script, brief=brief, niche=niche, fmt=fmt, channel=channel, style=style, variants=variants, quality=quality, privacy=privacy, job_id=job["id"], dry_run=False)
        emit_output(result, as_json, f"Make done: {result.get('out_dir')} ({result.get('elapsed_s')}s)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@make_app.command("make-batch")
def cmd_make_batch(
    folder: Path = typer.Argument(..., help="Folder containing voiceover files."),
    quality: str = typer.Option("balanced", "--quality"),
    niche: str = typer.Option("general", "--niche"),
    fmt: str = typer.Option("short", "--format"),
    brief: str = typer.Option("", "--brief"),
    as_json: bool = JsonOpt,
) -> None:
    """Batch process all voiceovers in FOLDER sequentially."""
    try:
        from daddykaido.pipeline.batch import run_batch
        rt = RuntimeBundle()
        results = run_batch(folder, config=rt.config, quality=quality, niche=niche, fmt=fmt, brief=brief)
        ok = sum(1 for r in results if r.get("ok"))
        emit_output({"ok": True, "total": len(results), "succeeded": ok, "results": results}, as_json, f"Batch: {ok}/{len(results)} succeeded")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@make_app.command("estimate")
def cmd_estimate(
    voice: Path = typer.Argument(..., help="Voiceover file to estimate."),
    quality: str = typer.Option("balanced", "--quality"),
    variants: int = typer.Option(0, "--variants"),
    privacy: bool = typer.Option(False, "--privacy"),
    as_json: bool = JsonOpt,
) -> None:
    """Pre-run estimate: quality budgets, disk, warnings."""
    try:
        from daddykaido.pipeline.estimate import estimate_job
        rt = RuntimeBundle()
        est = estimate_job(voice, rt.config, quality=quality, variants=variants, privacy=privacy)
        emit_output(est.model_dump(), as_json, est.to_text())
    except Exception as exc:
        handle_cli_error(exc, as_json)
