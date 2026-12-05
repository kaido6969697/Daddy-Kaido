"""Typer CLI entry point for Daddy Kaido (every command supports --json)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from daddykaido import __version__, ensure_utf8_console
from daddykaido.cli_audio_fonts import audio_app, fonts_app
from daddykaido.cli_brain import brain_app, prompts_app, style_app
from daddykaido.cli_hear import hear_app, models_app
from daddykaido.cli_hunt import hunt_app
from daddykaido.cli_library import credits_app, library_app, sources_app
from daddykaido.cli_llm import baddy_app, llm_app, providers_app
from daddykaido.cli_publish import publish_cli
from daddykaido.cli_qa import qa_app
from daddykaido.cli_qa_variants import feedback_app, release_app, variants_app
from daddykaido.cli_render import export_app, render_app
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.commands.batch import describe_commands, execute_batch
from daddykaido.config import save_config
from daddykaido.llm.hub import build_hub_snapshot, count_configured_providers, render_hub, run_hub_interactive
from daddykaido.media.smoke_render import render_smoke
from daddykaido.plugins.loader import discover_plugins
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Project, ProjectMeta, Track
from daddykaido.project.summary import summarize_project
from daddykaido.project.validate import validate_project
from daddykaido.skills.loader import discover_skills

app = typer.Typer(
    help="Daddy Kaido — Autonomous AI-operated open-source video editing engine (zero telemetry).",
    no_args_is_help=False,
)
plugins_app = typer.Typer(help="Inspect discovered plugins.")
skills_app = typer.Typer(help="Inspect editorial skill modules.")
studio_app = typer.Typer(help="Local Studio (mobile-friendly, offline-capable).")
taste_cli_app = typer.Typer(help="Taste learning memory.")
channel_cli_app = typer.Typer(help="Channel kits.")
agent_cli_app = typer.Typer(help="Agent interfaces (manifest, MCP).")
plugin_cli_app = typer.Typer(help="Plugin kit (package, install, scaffold).")

app.add_typer(providers_app, name="providers")
app.add_typer(baddy_app, name="baddy")
app.add_typer(llm_app, name="llm")
app.add_typer(hear_app, name="hear")
app.add_typer(models_app, name="models")
app.add_typer(brain_app, name="brain")
app.add_typer(style_app, name="style")
app.add_typer(prompts_app, name="prompts")
app.add_typer(hunt_app, name="hunt")
app.add_typer(sources_app, name="sources")
app.add_typer(library_app, name="library")
app.add_typer(credits_app, name="credits")
app.add_typer(render_app, name="render")
app.add_typer(export_app, name="export")
app.add_typer(audio_app, name="audio")
app.add_typer(fonts_app, name="fonts")
app.add_typer(qa_app, name="qa")
app.add_typer(variants_app, name="variants")
app.add_typer(release_app, name="release")
app.add_typer(feedback_app, name="feedback")
app.add_typer(publish_cli, name="publish")
app.add_typer(plugins_app, name="plugins")
app.add_typer(skills_app, name="skills")

# Lazy imports for pipeline/taste/studio to keep core without extras
try:
    from daddykaido.cli_pipeline import make_app
    app.add_typer(make_app)
except Exception:
    pass
try:
    from daddykaido.cli_taste import taste_app as _t_app, channel_app as _c_app
    app.add_typer(_t_app, name="taste")
    app.add_typer(_c_app, name="channel")
except Exception:
    pass

# Studio CLI is added via cli_studio if available
try:
    from daddykaido.cli_studio import studio_app as _s_app
    app.add_typer(_s_app, name="studio")
except Exception:
    pass
try:
    from daddykaido.cli_agent import agent_app as _a_app
    app.add_typer(_a_app, name="agent")
    app.add_typer(_a_app, name="mcp")
except Exception:
    pass
try:
    from daddykaido.cli_pluginkit import plugin_app as _p_app
    app.add_typer(_p_app, name="plugin")
except Exception:
    pass


@app.callback(invoke_without_command=True)
def root_callback(ctx: typer.Context, as_json: bool = JsonOpt) -> None:
    """When invoked with no subcommand, auto-open Providers Hub if no API keys are configured."""
    if ctx.invoked_subcommand is not None:
        return
    try:
        rt = RuntimeBundle()
        if as_json:
            emit_output(build_hub_snapshot(rt.config, rt.registry, rt.vault), as_json=True)
            return
        if count_configured_providers(rt.registry, rt.vault, rt.config) == 0:
            run_hub_interactive(rt.config, rt.registry, rt.vault, config_path=rt.config_path, console=rt.console)
        else:
            render_hub(rt.config, rt.registry, rt.vault, console=rt.console)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("version")
def cmd_version(as_json: bool = JsonOpt) -> None:
    """Print Daddy Kaido version."""
    emit_output({"name": "daddykaido", "version": __version__}, as_json, f"daddykaido {__version__}")


@app.command("init")
def cmd_init(
    workspace_dir: Optional[Path] = typer.Option(None, "--workspace", help="Custom workspace directory."),
    as_json: bool = JsonOpt,
) -> None:
    """Initialize config.yaml and workspace folders."""
    try:
        rt = RuntimeBundle()
        if workspace_dir is not None:
            rt.config.workspace_dir = workspace_dir.expanduser()
        ws = rt.config.ensure_workspace()
        saved = save_config(rt.config, rt.config_path)
        emit_output(
            {"ok": True, "config_path": str(saved), "workspace_dir": str(ws.root)},
            as_json,
            f"[green]Initialized Daddy Kaido[/green]\nConfig: {saved}\nWorkspace: {ws.root}",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("doctor")
def cmd_doctor(as_json: bool = JsonOpt) -> None:
    """Consolidated health check: Python, FFmpeg, disk, models, providers, sources, vision, studio extras."""
    try:
        from daddykaido.doctor import collect_doctor
        rt = RuntimeBundle()
        rep = collect_doctor(rt.config)
        human = f"[bold]Daddy Kaido Doctor[/bold] Readiness {rep['readiness_score']}/100\n" + "\n".join(f"  {c['check']}: {'✅' if c['ok'] else '❌'} {c['details']} (hint: {c['fix_hint']})" for c in rep["checks"])
        emit_output(rep, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("setup")
def cmd_setup(as_json: bool = JsonOpt) -> None:
    """Run setup wizard: workspace, FFmpeg, models, fonts, Providers Hub, self-test."""
    try:
        from daddykaido.setup_wizard import run_setup
        rt = RuntimeBundle()
        rep = run_setup(interactive=not as_json, config=rt.config)
        emit_output(rep, as_json, f"Setup done: workspace {rep['workspace']}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("debug-bundle")
def cmd_debug_bundle(output: Path = typer.Option(Path("debug_bundle.txt"), "--out", help="Output text file"), as_json: bool = JsonOpt) -> None:
    """Write one redacted text file for pasting into an AI chat."""
    try:
        rt = RuntimeBundle()
        from daddykaido.debug_bundle import write_debug_bundle
        p = write_debug_bundle(output, config=rt.config, last_error="", log_lines=[])
        emit_output({"ok": True, "path": str(p)}, as_json, f"Debug bundle at {p} (secrets redacted)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("clean")
def cmd_clean(dry_run: bool = typer.Option(True, "--dry-run/--yes", help="Preview (dry-run) or actually delete"), as_json: bool = JsonOpt) -> None:
    """Prune caches, segment cache, library, old snapshots with sizes shown."""
    try:
        rt = RuntimeBundle()
        from daddykaido.clean import scan_clean_targets, clean_targets
        if dry_run:
            scanned = scan_clean_targets(rt.config)
            human = "\n".join(f"  {t['name']}: {t['size_mb']} MB at {t['path']}" for t in scanned)
            emit_output({"ok": True, "dry_run": True, "targets": scanned}, as_json, f"Dry-run (no deletion):\n{human}")
        else:
            res = clean_targets(rt.config, dry_run=False)
            emit_output({"ok": True, "cleaned": res}, as_json, "Cleaned selected targets.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("agent-manifest")
def cmd_agent_manifest(as_json: bool = JsonOpt) -> None:
    """Print versioned machine-readable manifest for any AI agent."""
    try:
        from daddykaido.agent.manifest import build_agent_manifest
        m = build_agent_manifest()
        emit_output(m, True, json.dumps(m, indent=2))
    except Exception as exc:
        handle_cli_error(exc, True)


@app.command("hub")
def cmd_hub(
    non_interactive: bool = typer.Option(False, "--no-input", help="Render Hub table without interactive prompt."),
    as_json: bool = JsonOpt,
) -> None:
    """Open the Providers Hub screen."""
    try:
        rt = RuntimeBundle()
        if as_json:
            emit_output(build_hub_snapshot(rt.config, rt.registry, rt.vault), as_json=True)
            return
        run_hub_interactive(rt.config, rt.registry, rt.vault, config_path=rt.config_path, console=rt.console, interactive=(False if non_interactive else None))
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("new-project")
def cmd_new_project(
    path: Path = typer.Argument(..., help="Destination .json project path."),
    name: str = typer.Option("Untitled Project", "--name"),
    width: int = typer.Option(1080, "--width"),
    height: int = typer.Option(1920, "--height"),
    fps: float = typer.Option(30.0, "--fps"),
    as_json: bool = JsonOpt,
) -> None:
    """Create a new Daddy Kaido JSON project file with starter video, audio, and caption tracks."""
    try:
        RuntimeBundle()
        aspect = "9:16" if width < height else ("16:9" if width > height else "1:1")
        tracks = [Track(id="v1", name="Main Video", kind="video"), Track(id="a1", name="Voiceover & Audio", kind="audio"), Track(id="c1", name="Captions", kind="caption")]
        proj = Project(name=name, meta=ProjectMeta(width=width, height=height, fps=fps, aspect=aspect), tracks=tracks)
        saved = save_project(proj, path)
        emit_output({"ok": True, "project_id": proj.id, "path": str(saved)}, as_json, f"[green]Created project '{proj.name}' at {saved}[/green]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("validate")
def cmd_validate(
    project_path: Path = typer.Argument(..., help="Path to project JSON."),
    check_files: bool = typer.Option(False, "--check-files", help="Warn if asset files are missing on disk."),
    as_json: bool = JsonOpt,
) -> None:
    """Validate project schema and timeline rules."""
    try:
        rt = RuntimeBundle()
        plugins = discover_plugins(user_plugins_dir=rt.config.user_plugins_dir, logger=rt.logger)
        proj = load_project(project_path)
        issues = validate_project(proj, known_plugins=plugins.enabled_names(), check_files_exist=check_files)
        errors = [i for i in issues if i.severity == "error"]
        payload = {"ok": len(errors) == 0, "issue_count": len(issues), "issues": [i.model_dump() for i in issues]}
        human = (
            "[green]Project is valid (0 errors).[/green]"
            if not errors
            else "\n".join(f"[{i.severity}] {i.code}: {i.message} ({i.fix_hint})" for i in issues)
        )
        emit_output(payload, as_json, human)
        if errors:
            raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("summary")
def cmd_summary(project_path: Path = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Print an AI-readable plain-text timeline summary."""
    try:
        rt = RuntimeBundle()
        plugins = discover_plugins(user_plugins_dir=rt.config.user_plugins_dir, logger=rt.logger)
        proj = load_project(project_path)
        text = summarize_project(proj, known_plugins=plugins.enabled_names())
        emit_output({"ok": True, "project_id": proj.id, "duration": proj.meta.duration, "summary": text}, as_json, text)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("apply")
def cmd_apply(
    project_path: Path = typer.Argument(..., help="Path to project JSON."),
    commands_file: Path = typer.Argument(..., help="Path to JSON file containing a list of commands."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate and simulate without saving."),
    as_json: bool = JsonOpt,
) -> None:
    """Apply a transactional JSON batch of editing commands to a project."""
    try:
        RuntimeBundle()
        proj = load_project(project_path)
        raw_ops = json.loads(Path(commands_file).expanduser().read_text(encoding="utf-8"))
        ops = raw_ops.get("commands") if isinstance(raw_ops, dict) and "commands" in raw_ops else raw_ops
        res = execute_batch(proj, ops, dry_run=dry_run)
        if not dry_run:
            save_project(proj, project_path)
        emit_output(res, as_json, res["message"])
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("commands")
def cmd_commands(
    describe: Optional[str] = typer.Option(None, "--describe", help="Describe a single command name, or 'all'."),
    as_json: bool = JsonOpt,
) -> None:
    """List or describe machine-readable schemas for all timeline commands."""
    try:
        target = None if describe in (None, "all") else describe
        schema = describe_commands(command_name=target)
        if as_json or describe is not None:
            emit_output(schema, as_json=True if as_json else False)
        else:
            lines = [f"- {name}: {info['description']}" for name, info in schema["commands"].items()]
            emit_output(schema, False, "Available commands:\n" + "\n".join(lines))
    except Exception as exc:
        handle_cli_error(exc, as_json)


@plugins_app.command("list")
def plugins_list(as_json: bool = JsonOpt) -> None:
    """List discovered built-in and user plugins with status."""
    try:
        rt = RuntimeBundle()
        reg = discover_plugins(user_plugins_dir=rt.config.user_plugins_dir, logger=rt.logger)
        items = [{"name": p.name, "type": p.plugin_type, "enabled": p.enabled, "version": p.manifest.version if p.manifest else None, "error": p.error} for p in reg.list_all()]
        human = "\n".join(f"- {i['name']} ({i['type']}) [{'ENABLED' if i['enabled'] else 'DISABLED: ' + str(i['error'])}]" for i in items)
        emit_output({"ok": True, "plugins": items}, as_json, human or "(no plugins)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@skills_app.command("list")
def skills_list(as_json: bool = JsonOpt) -> None:
    """List discovered editorial Markdown skills."""
    try:
        rt = RuntimeBundle()
        docs = discover_skills(user_skills_dir=rt.config.user_skills_dir, logger=rt.logger)
        items = [{"name": d.name, "priority": d.priority, "tags": d.tags, "applies_to": d.applies_to, "description": d.description} for d in docs]
        human = "\n".join(f"- {i['name']} (priority={i['priority']}, tags={','.join(i['tags'])}): {i['description']}" for i in items)
        emit_output({"ok": True, "skills": items}, as_json, human or "(no skills)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@app.command("render-smoke")
def cmd_render_smoke(
    project_path: Path = typer.Argument(..., help="Path to project JSON."),
    output_path: Path = typer.Argument(..., help="Output .mp4 file path."),
    as_json: bool = JsonOpt,
) -> None:
    """Render a simple Phase-1 project (1 video track + 1 audio track) to MP4."""
    try:
        RuntimeBundle()
        proj = load_project(project_path)
        rendered = render_smoke(proj, output_path)
        emit_output({"ok": True, "output_path": str(rendered), "duration": proj.meta.duration}, as_json, f"[green]Rendered MP4 to {rendered}[/green]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


def main() -> None:
    """CLI script entrypoint."""
    ensure_utf8_console()
    app()


if __name__ == "__main__":
    main()
