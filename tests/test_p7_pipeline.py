"""P7 pipeline, jobs, degrade, estimate, outputs, batch."""

from __future__ import annotations

import json
import time
from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.pipeline.degrade import DEGRADATION_MATRIX, quality_budgets, record_degradation
from daddykaido.pipeline.estimate import estimate_job
from daddykaido.pipeline.jobs import JobManager
from daddykaido.pipeline.stages import StageDef, run_stages
from daddykaido.pipeline.outputs import output_pack_dir, write_metadata_json, ensure_output_layout, write_stage_result, finalize_pack
from daddykaido.pipeline.batch import collect_voice_files, run_batch
from daddykaido.pipeline.make import run_make, make_report_md
from daddykaido.project.models import Project, ProjectMeta, Track

def tmp_cfg(tmp_path: Path) -> AppConfig:
    cfg = AppConfig(workspace_dir=tmp_path / "ws", sqlite_path=tmp_path / "db.sqlite3")
    cfg.ensure_workspace()
    return cfg

def test_degradation_matrix_has_entries():
    assert len(DEGRADATION_MATRIX) >= 7
    for row in DEGRADATION_MATRIX:
        assert "stage" in row and "from" in row

def test_quality_budgets():
    assert quality_budgets("draft")["qa_iters"] == 1
    assert quality_budgets("balanced")["qa_iters"] == 2
    assert quality_budgets("best")["qa_iters"] == 3

def test_record_degradation():
    n = record_degradation("hear", "faster_whisper", "fake", "not installed")
    assert "faster_whisper" in n.headline()

def test_estimate_job(tmp_path):
    cfg = tmp_cfg(tmp_path)
    est = estimate_job(None, cfg, quality="balanced", variants=0)
    assert est.llm_calls > 0
    assert "Hardware" in est.to_text()

def test_estimate_privacy_warning(tmp_path):
    cfg = tmp_cfg(tmp_path)
    est = estimate_job(tmp_path, cfg, quality="balanced", privacy=True)
    # no crash even without file
    assert est is not None

def test_job_manager_crud(tmp_path):
    cfg = tmp_cfg(tmp_path)
    jm = JobManager(config=cfg)
    j = jm.create("make", {"voice": "v.mp3"})
    assert j["status"] == "queued"
    jm.update(j["id"], status="running", stage="hear", progress=0.2)
    assert jm.get(j["id"])["status"] == "running"
    jm.pause(j["id"])
    assert jm.get(j["id"])["status"] == "paused"
    jm.cancel(j["id"])
    # cancel only if running/paused, but paused -> cancelled
    assert jm.get(j["id"])["status"] == "cancelled"
    assert jm.resume_params(j["id"])["voice"] == "v.mp3"
    assert len(jm.list()) >= 1

def test_run_stages_success():
    ctx = {}
    s1 = StageDef("s1", "S1", lambda c: {"status":"ok"}, required=True)
    s2 = StageDef("s2", "S2", lambda c: {"status":"ok"})
    results, degs, fatal = run_stages([s1,s2], ctx)
    assert not fatal and results["s1"]["status"]=="ok"

def test_run_stages_fatal():
    def fail(c): raise RuntimeError("boom")
    ctx={}
    s = StageDef("crit", "Crit", fail, required=True, degraded_ok=False)
    results, degs, fatal = run_stages([s], ctx)
    assert fatal and results["crit"]["status"]=="failed"

def test_run_stages_degraded():
    def fail(c): raise RuntimeError("boom")
    ctx={}
    s = StageDef("hear", "Hear", fail, required=False, degraded_ok=True)
    results, degs, fatal = run_stages([s], ctx)
    assert not fatal and results["hear"]["status"]=="degraded" and len(degs)==1

def test_run_stages_pause_cancel():
    ctx={"_pause_requested": True}
    s = StageDef("a","A", lambda c: {"status":"ok"})
    results,_,_ = run_stages([s], ctx)
    assert results["a"]["status"]=="skipped"
    ctx2={"_cancel_requested": True}
    results2,_,_ = run_stages([s], ctx2)
    assert results2["a"]["status"]=="skipped"

def test_outputs_layout(tmp_path):
    cfg = tmp_cfg(tmp_path)
    proj = Project(name="TestProj", meta=ProjectMeta(width=1080,height=1920))
    proj.tracks=[Track(id="v1",name="V",kind="video")]
    out = output_pack_dir(cfg, proj)
    assert out.is_dir()
    ensure_output_layout(out)
    assert (out/"variants").is_dir()
    p = write_metadata_json(out, proj, extra={"x":1})
    assert p.is_file()
    pr = write_stage_result(out, "hear", {"status":"ok"})
    assert pr.is_file()
    finalize_pack(out, proj)
    assert (out/"project.json").is_file()

def test_collect_voice_files(tmp_path):
    d = tmp_path / "voices"
    d.mkdir()
    (d/"a.mp3").write_text("x")
    (d/"b.txt").write_text("x")
    files = collect_voice_files(d)
    assert len(files)==1 and files[0].name=="a.mp3"
    assert collect_voice_files(tmp_path/"nope")==[]

def test_run_batch_isolated(tmp_path):
    d = tmp_path / "batch"
    d.mkdir()
    # create fake audio files
    (d/"v1.mp3").write_bytes(b"\x00"*100)
    (d/"v2.wav").write_bytes(b"\x00"*100)
    cfg = tmp_cfg(tmp_path)
    # run_batch will try run_make which will degrade gracefully; ensure 2 results
    results = run_batch(d, config=cfg, quality="draft")
    assert len(results)==2

def test_run_make_dry_run(tmp_path):
    cfg = tmp_cfg(tmp_path)
    fake_voice = tmp_path / "voice.mp3"
    fake_voice.write_bytes(b"\x00"*1000)
    res = run_make(fake_voice, config=cfg, dry_run=True, quality="draft")
    assert res["dry_run"] is True and "estimate" in res

def test_make_report_md(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    p = make_report_md(out, {"hear":{"status":"ok","duration_s":1.2}}, [], 1.2, "job_abc")
    assert p.is_file()
    txt=p.read_text()
    assert "Make Report" in txt
    n=record_degradation("hear","a","b","c")
    p2=make_report_md(out, {"hear":{"status":"degraded","error":"x","duration_s":0.5}}, [n], 0.5, "")
    assert "Degradations" in p2.read_text()

def test_run_make_full_draft(tmp_path):
    cfg = tmp_cfg(tmp_path)
    voice = tmp_path / "voice2.mp3"
    voice.write_bytes(b"\x00"*2000)
    # full run with draft quality (should not fail even without real models)
    res = run_make(voice, config=cfg, quality="draft")
    assert res["ok"] is True
    assert Path(res["out_dir"]).is_dir()
    assert (Path(res["out_dir"])/"make_report.md").is_file()

def test_run_make_missing_voice(tmp_path):
    cfg = tmp_cfg(tmp_path)
    try:
        run_make(tmp_path/"missing.mp3", config=cfg, quality="draft")
        assert False
    except Exception as e:
        assert "not found" in str(e).lower() or "stopped" in str(e).lower()
