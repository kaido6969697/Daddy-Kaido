"""CLI for publish pack, titles, thumbnails."""

from __future__ import annotations

from pathlib import Path

import typer

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error

publish_cli = typer.Typer(help="Publishing pack: titles, descriptions, chapters, thumbnails, export pack.")


@publish_cli.command("pack")
def publish_pack_cmd(project: Path = typer.Argument(..., help="Project JSON path"), out_dir: Path | None = typer.Option(None, "--out", help="Output pack dir"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.project.io import load_project
        proj = load_project(project)
        from daddykaido.publish.pack import assemble_publish_pack
        dest = assemble_publish_pack(proj, config=rt.config, out_dir=out_dir)
        emit_output({"ok": True, "out_dir": str(dest)}, as_json, f"Pack at {dest}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@publish_cli.command("titles")
def publish_titles_cmd(project: Path = typer.Argument(..., help="Project JSON path"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.project.io import load_project
        proj = load_project(project)
        from daddykaido.publish.titles import generate_titles
        cands = generate_titles(proj.name or "Untitled", key_facts=[], config=rt.config)
        payload = {"ok": True, "titles": [c.model_dump() for c in cands]}
        human = "\n".join(f"{i+1}. {c.title} [{'ok' if c.honest else 'dropped: '+c.reason}]" for i,c in enumerate(cands))
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@publish_cli.command("thumbnails")
def publish_thumbs_cmd(project: Path = typer.Argument(..., help="Project JSON path"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.project.io import load_project
        from daddykaido.publish.thumbnail import produce_thumbnails
        from daddykaido.pipeline.outputs import output_pack_dir
        proj = load_project(project)
        dest = output_pack_dir(rt.config, proj)
        # find video if exists
        video = dest / "final.mp4"
        res = produce_thumbnails(video if video.is_file() else None, dest, hook_text=proj.name[:24], config=rt.config)
        emit_output({"ok": True, "thumbnails": res}, as_json, f"Thumbnails: {len(res)} variants")
    except Exception as exc:
        handle_cli_error(exc, as_json)
