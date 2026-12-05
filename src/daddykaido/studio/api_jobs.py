"""Jobs endpoints: create, list, pause, cancel, resume + SSE."""

from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from daddykaido.config import load_config
from daddykaido.pipeline.jobs import JobManager

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


class CreateJobBody(BaseModel):
    voice: str = ""
    script: str = ""
    brief: str = ""
    niche: str = "general"
    format: str = "short"
    quality: str = "balanced"
    privacy: bool = False
    variants: int = 0


@router.get("")
def list_jobs() -> dict:
    cfg = load_config()
    jm = JobManager(config=cfg)
    return {"ok": True, "jobs": jm.list()}


@router.post("")
def create_job(body: CreateJobBody) -> dict:
    cfg = load_config()
    jm = JobManager(config=cfg)
    job = jm.create("make", body.model_dump())
    # publish SSE
    try:
        from daddykaido.studio.sse import event_bus
        event_bus.publish("job_created", {"job_id": job["id"]})
    except Exception:
        pass
    return {"ok": True, "job": job}


@router.get("/{job_id}")
def get_job(job_id: str) -> dict:
    cfg = load_config()
    jm = JobManager(config=cfg)
    j = jm.get(job_id)
    if not j:
        return {"ok": False, "error": {"error_code": "NOT_FOUND"}}
    return {"ok": True, "job": j}


@router.post("/{job_id}/pause")
def pause_job(job_id: str) -> dict:
    cfg = load_config()
    jm = JobManager(config=cfg)
    jm.pause(job_id)
    return {"ok": True}


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    cfg = load_config()
    jm = JobManager(config=cfg)
    jm.cancel(job_id)
    return {"ok": True}


@router.post("/{job_id}/resume")
def resume_job(job_id: str) -> dict:
    cfg = load_config()
    jm = JobManager(config=cfg)
    params = jm.resume_params(job_id)
    if not params:
        return {"ok": False, "error": {"error_code": "NOT_FOUND"}}
    jm.update(job_id, status="queued")
    return {"ok": True, "params": params}
