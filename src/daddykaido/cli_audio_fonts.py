"""Typer CLI commands for Phase 5 Audio (`audio hunt`) and OFL Typography (`fonts list|install`)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Asset
from daddykaido.render.audio.music import select_music_asset
from daddykaido.render.audio.sfx import plan_sfx_events
from daddykaido.render.audio.sources import guard_freesound_usage, search_openverse_audio
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.captions.fonts import install_ofl_font, list_fonts_status
from daddykaido.render.plan import build_render_plan

audio_app = typer.Typer(help="Phase 5 Audio Engine: hunt/synthesize music beds and SFX with license verification.")
fonts_app = typer.Typer(help="Inspect and install curated SIL Open Font License (OFL) fonts (incl. Devanagari).")


@audio_app.command("hunt")
def audio_hunt_cmd(
    project_path: Path = typer.Argument(..., help="Path to project JSON file."),
    source: str = typer.Option("auto", "--source", help="Audio source: auto, procedural, local_pack, openverse_audio, freesound."),
    mood: Optional[str] = typer.Option(None, "--mood", help="Override music mood (e.g. documentary, uplifting, tense)."),
    as_json: bool = JsonOpt,
) -> None:
    """Resolve and license-verify music bed & SFX cues for a project, recording attribution on `project.assets`."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        ws = rt.config.ensure_workspace()
        src_clean = source.strip().lower()

        if src_clean == "freesound":
            key = rt.vault.get_key("freesound")
            guard_freesound_usage(rt.config, api_key=key)

        target_mood = mood or proj.style.music_mood or "documentary"
        aud_dir = ws.assets / "audio" / proj.id
        aud_dir.mkdir(parents=True, exist_ok=True)

        openverse_hits: list[dict[str, object]] = []
        if src_clean == "openverse_audio":
            openverse_hits = search_openverse_audio(target_mood, policy_preset=rt.config.hunt.policy_preset)

        music_asset = select_music_asset(target_mood, rt.config, aud_dir)
        caps = detect_render_capabilities()
        plan = build_render_plan(proj, rt.config, caps, project_dir=project_path.expanduser().resolve().parent)
        sfx_events = plan_sfx_events(plan, rt.config, aud_dir)

        exp_ids = list((proj.export or {}).get("audio_asset_ids") or [])
        for resolved in [music_asset, *(ev.asset for ev in sfx_events)]:
            proj.assets[resolved.id] = Asset(
                id=resolved.id,
                path=str(resolved.path.resolve()),
                type="audio",
                license=resolved.license.id,
                license_url=resolved.license.url,
                author=resolved.author,
                source_name=resolved.source_name,
                source_url=resolved.source_url,
                attribution=f"{resolved.author} ({resolved.source_name})",
                attribution_required=resolved.license.attribution_required,
                requires_credit_text=resolved.license.requires_credit_text,
                status="ready",
            )
            if resolved.id not in exp_ids:
                exp_ids.append(resolved.id)
        if proj.export is None:
            proj.export = {}
        proj.export["audio_asset_ids"] = exp_ids
        save_project(proj, project_path)

        payload = {
            "ok": True,
            "music": {
                "id": music_asset.id,
                "path": str(music_asset.path),
                "source": music_asset.source_name,
                "license": music_asset.license.id,
            },
            "sfx_count": len(sfx_events),
            "openverse_candidates": len(openverse_hits),
        }
        emit_output(
            payload,
            as_json,
            f"[green]Audio ready:[/green] music={music_asset.id} ({music_asset.source_name}, {music_asset.license.id}), sfx_cues={len(sfx_events)}",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@fonts_app.command("list")
def fonts_list_cmd(as_json: bool = JsonOpt) -> None:
    """List curated OFL-1.1 fonts (Latin & Devanagari) and their local installation status."""
    try:
        rt = RuntimeBundle()
        items = list_fonts_status(rt.config.render.fonts_dir)
        human = "\n".join(
            f"- {it['id']} ({it['family']}, script={it['script']}, {it['license']}): "
            f"{'INSTALLED -> ' + str(it['path']) if it['installed'] else 'not installed'}"
            for it in items
        )
        emit_output({"ok": True, "fonts_dir": str(rt.config.render.fonts_dir), "fonts": items}, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@fonts_app.command("install")
def fonts_install_cmd(
    font_id: str = typer.Argument(..., help="Font ID from 'fonts list' (e.g. montserrat_bold, noto_sans_devanagari)."),
    as_json: bool = JsonOpt,
) -> None:
    """Download an OFL-1.1 font from Google Fonts GitHub into ~/.daddykaido/fonts."""
    try:
        rt = RuntimeBundle()
        dest = install_ofl_font(font_id, rt.config.render.fonts_dir)
        emit_output(
            {"ok": True, "font_id": font_id, "path": str(dest)},
            as_json,
            f"[green]Installed OFL font '{font_id}' -> {dest}[/green]",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)
