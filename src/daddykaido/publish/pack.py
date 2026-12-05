"""Assemble export pack (Part 1 layout) + publisher plugin interface."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.project.models import Project


def assemble_publish_pack(project: Project, config: AppConfig | None = None, out_dir: Path | None = None) -> Path:
    """Assemble export pack under outputs/<project.id>/ with all required files."""
    cfg = config or load_config()
    from daddykaido.pipeline.outputs import output_pack_dir, ensure_output_layout
    dest = out_dir or output_pack_dir(cfg, project)
    dest.mkdir(parents=True, exist_ok=True)
    ensure_output_layout(dest)
    # metadata.json already done by pipeline; ensure exists
    meta = dest / "metadata.json"
    if not meta.is_file():
        meta.write_text(json.dumps({"project_id": project.id, "name": project.name}, indent=2), encoding="utf-8")
    # title_options.md + description.txt + credits.txt + chapters.txt
    try:
        from daddykaido.publish.titles import generate_titles
        topics = project.name or "Untitled"
        kfacts: list[str] = []
        # try to extract from shot plan if available
        try:
            ws = cfg.ensure_workspace()
            sp = ws.root / "projects" / f"{project.id}.json"
            _ = sp  # placeholder for future key facts extraction
        except Exception:
            pass
        titles = generate_titles(topics, kfacts, config=cfg)
        (dest / "title_options.md").write_text("\n".join(f"{idx+1}. {t.title}  <!-- {t.pattern} | honest={t.honest} -->" for idx, t in enumerate(titles)) + "\n", encoding="utf-8")
        from daddykaido.publish.description import build_description
        (dest / "description.txt").write_text(build_description(project, summary=topics, hashtags=[f"#{project.name.replace(' ','')[:12]}"] if project.name else []), encoding="utf-8")
        from daddykaido.publish.chapters import build_chapters, chapters_to_text
        chaps = build_chapters([], total_duration=float(project.meta.duration or 30))
        (dest / "chapters.txt").write_text(chapters_to_text(chaps), encoding="utf-8")
    except Exception:
        pass
    # credits.txt from project
    try:
        credits_lines = []
        for a in project.assets.values():
            src = getattr(a, "source_name", "") or getattr(a, "source", "")
            author = getattr(a, "author", "") or getattr(a, "attribution", "")
            lic = getattr(a, "license", None) or getattr(a, "license_id", "unknown")
            if src or author:
                credits_lines.append(f"{src or 'local'}: {author or 'unknown'} ({lic})")
        (dest / "credits.txt").write_text("\n".join(credits_lines) + "\n" if credits_lines else "Credits: local/generated\n", encoding="utf-8")
    except Exception:
        pass
    # thumbnails
    try:
        from daddykaido.publish.thumbnail import produce_thumbnails
        # find final.mp4 if exists
        video = dest / "final.mp4"
        produce_thumbnails(video if video.is_file() else None, dest, hook_text=(project.name or "")[:24], brand_colors=None, config=cfg)
    except Exception:
        pass
    # ensure project.json + shot_plan.json/md placeholders
    if not (dest / "project.json").is_file():
        (dest / "project.json").write_text(project.model_dump_json(indent=2), encoding="utf-8")
    if not (dest / "shot_plan.json").is_file():
        (dest / "shot_plan.json").write_text(json.dumps({"project_id": project.id, "shots": []}, indent=2), encoding="utf-8")
        (dest / "shot_plan.md").write_text(f"# Shot Plan for {project.name}\n\n_(auto-generated placeholder)_\n", encoding="utf-8")
    # publisher plugin interface note: DO NOT implement auto-upload; platform APIs may restrict unverified apps.
    # See docs/SECURITY.md and publish/plugins.py for publisher plugin contract.
    # Verify current YouTube Data API policy before building an uploader.
    return dest
