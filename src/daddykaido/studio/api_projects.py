"""Projects endpoints: list, get, shot thumbnails, edit, lock, style, apply commands, file ops."""

from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from daddykaido.config import load_config
from daddykaido.project.io import load_project

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("")
def list_projects() -> dict:
    cfg = load_config()
    ws = cfg.ensure_workspace()
    proj_files = sorted(ws.projects.glob("*.json"))
    out = []
    for p in proj_files:
        try:
            proj = load_project(p)
            out.append({"id": proj.id, "name": proj.name, "duration": proj.meta.duration, "file": str(p)})
        except Exception:
            continue
    return {"ok": True, "projects": out}


@router.get("/{project_id}")
def get_project(project_id: str) -> dict:
    cfg = load_config()
    ws = cfg.ensure_workspace()
    # find file containing project id
    for p in ws.projects.glob("*.json"):
        try:
            proj = load_project(p)
            if proj.id == project_id:
                # build shot list
                shots = []
                for trk in proj.tracks:
                    if trk.kind == "video":
                        for cl in trk.clips:
                            shots.append({"clip_id": cl.id, "asset_id": cl.asset_id, "start": cl.start, "duration": cl.duration})
                return {"ok": True, "project": proj.model_dump(mode="json"), "shots": shots}
        except Exception:
            continue
    raise HTTPException(status_code=404, detail="Project not found")


@router.post("/{project_id}/apply")
def apply_commands(project_id: str, body: dict) -> dict:
    cfg = load_config()
    ws = cfg.ensure_workspace()
    for p in ws.projects.glob("*.json"):
        try:
            proj = load_project(p)
            if proj.id == project_id:
                from daddykaido.commands.batch import execute_batch
                ops = body.get("commands") or body.get("ops") or []
                res = execute_batch(proj, ops, dry_run=bool(body.get("dry_run")))
                if not body.get("dry_run"):
                    from daddykaido.project.io import save_project
                    save_project(proj, p)
                return {"ok": True, "result": res}
        except Exception as exc:
            return {"ok": False, "error": {"message": str(exc)}}
    raise HTTPException(status_code=404, detail="Project not found")
