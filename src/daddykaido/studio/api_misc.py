"""Misc endpoints: doctor, config, sources, channels, taste, models, files, publish, qa, variants, release."""

from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, FileResponse

from daddykaido.config import load_config

router = APIRouter(prefix="/api", tags=["misc"])


@router.get("/doctor")
def api_doctor() -> dict:
    from daddykaido.doctor import collect_doctor
    return {"ok": True, "doctor": collect_doctor()}


@router.get("/config")
def get_config() -> dict:
    cfg = load_config()
    data = cfg.model_dump(mode="json")
    # mask secrets
    data["contact"] = cfg.contact
    return {"ok": True, "config": data}


@router.get("/sources")
def list_sources() -> dict:
    cfg = load_config()
    srcs = getattr(cfg.hunt, "sources", {})
    out = []
    for k, v in srcs.items():
        out.append({"id": k, "enabled": getattr(v, "enabled", False)})
    return {"ok": True, "sources": out, "policy": getattr(cfg.hunt, "policy_preset", "strict"), "monetized": cfg.monetized, "contact": cfg.contact}


@router.get("/channels")
def list_channels_api() -> dict:
    from daddykaido.taste.channel import list_channels
    kits = list_channels()
    return {"ok": True, "channels": [k.model_dump() for k in kits]}


@router.get("/taste")
def taste_api() -> dict:
    from daddykaido.taste.profile import compute_taste_profile, is_frozen
    cfg = load_config()
    items = compute_taste_profile(config=cfg)
    return {"ok": True, "frozen": is_frozen(config=cfg), "items": [{"key": it.key, "value": it.value, "evidence_count": it.evidence_count, "confidence": it.confidence, "explanation": it.explanation} for it in items]}


@router.get("/files/{opaque_id}")
def serve_file(opaque_id: str) -> Response:
    from daddykaido.studio.files import resolve_opaque_id
    p = resolve_opaque_id(opaque_id)
    if not p or not p.is_file():
        return JSONResponse({"ok": False, "error": {"error_code": "NOT_FOUND"}}, status_code=404)  # type: ignore
    return FileResponse(str(p))


@router.get("/qa/journal/{project_id}")
def qa_journal(project_id: str) -> dict:
    cfg = load_config()
    ws = cfg.ensure_workspace()
    # try outputs pack location
    for base in [ws.output / project_id / "make_report.md", ws.root / "qa" / project_id / "qa_journal.md"]:
        if base.is_file():
            return {"ok": True, "content": base.read_text(encoding="utf-8", errors="ignore")}
    return {"ok": True, "content": ""}


@router.post("/publish/pack")
def publish_pack_api(body: dict) -> dict:
    cfg = load_config()
    project_id = str(body.get("project_id") or body.get("project") or "")
    ws = cfg.ensure_workspace()
    # find project
    from daddykaido.project.io import load_project
    for pf in ws.projects.glob("*.json"):
        try:
            proj = load_project(pf)
            if proj.id == project_id or str(pf) == project_id:
                from daddykaido.publish.pack import assemble_publish_pack
                from daddykaido.pipeline.outputs import output_pack_dir
                out_dir = output_pack_dir(cfg, proj)
                assemble_publish_pack(proj, config=cfg, out_dir=out_dir)
                return {"ok": True, "out_dir": str(out_dir)}
        except Exception as exc:
            return {"ok": False, "error": {"message": str(exc)}}
    return {"ok": False, "error": {"message": "project not found"}}
