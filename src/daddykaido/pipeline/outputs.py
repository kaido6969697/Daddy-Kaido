"""Output pack layout for pipeline outputs/<project>/."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.project.models import Project


def output_pack_dir(config: AppConfig, project: Project) -> Path:
    """Return outputs/<project.id>/ ensuring it exists."""
    ws = config.ensure_workspace()
    out = ws.output / project.id if hasattr(ws, "output") else ws.root / "outputs" / project.id
    # workspace may use "output" attr; fallback to outputs
    if not out.exists():
        # probe: WorkspacePaths has .output?
        try:
            alt = Path(str(ws.root)) / "outputs" / project.id
            if str(out) != str(alt) and not ws.output:
                out = alt
        except Exception:
            pass
    out.mkdir(parents=True, exist_ok=True)
    return out


def write_metadata_json(out_dir: Path, project: Project, extra: dict[str, object] | None = None) -> Path:
    """Write metadata.json with project snapshot and extras."""
    payload: dict[str, object] = {"project_id": project.id, "name": project.name, "meta": project.meta.model_dump(mode="json")}
    if extra:
        payload.update(extra)
    p = out_dir / "metadata.json"
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def ensure_output_layout(out_dir: Path) -> None:
    """Ensure variants/ and thumbnails/ subfolders exist."""
    (out_dir / "variants").mkdir(parents=True, exist_ok=True)
    (out_dir / "thumbnails").mkdir(parents=True, exist_ok=True)


def write_stage_result(out_dir: Path, stage: str, result: dict[str, object]) -> Path:
    """Write stage_result.json for one stage under .pipeline/."""
    d = out_dir / ".pipeline"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stage}_result.json"
    p.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def finalize_pack(out_dir: Path, project: Project) -> None:
    """Copy project.json into the pack if not present."""
    pj = out_dir / "project.json"
    if not pj.is_file():
        pj.write_text(project.model_dump_json(indent=2), encoding="utf-8")
