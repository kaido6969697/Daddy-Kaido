"""E2E fake pipeline: voice -> make -> pack -> doctor checks."""

from __future__ import annotations

from pathlib import Path
from daddykaido.config import AppConfig
from daddykaido.pipeline.estimate import estimate_job
from daddykaido.setup_wizard import run_setup

def cfg_at(tmp_path: Path) -> AppConfig:
    c=AppConfig(workspace_dir=tmp_path/"ws", sqlite_path=tmp_path/"db.sqlite3")
    c.ensure_workspace()
    return c

def test_setup_wizard_no_crash(tmp_path):
    cfg=cfg_at(tmp_path)
    rep=run_setup(interactive=False, config=cfg)
    assert "workspace" in rep and "steps" in rep

def test_e2e_estimate_to_make_to_pack(tmp_path):
    cfg=cfg_at(tmp_path)
    voice=tmp_path/"voice.mp3"
    voice.write_bytes(b"\x00"*5000)
    est=estimate_job(voice, cfg, quality="balanced")
    assert est.llm_calls >=0
    assert est.render_seconds_guess >=0
    from daddykaido.pipeline.make import run_make
    res=run_make(voice, config=cfg, quality="balanced")
    assert res["ok"]
    out=Path(res["out_dir"])
    assert (out/"final.mp4").is_file()
    assert (out/"release_report.md").is_file()
    assert (out/"make_report.md").is_file()
    # pack already assembled inside make (publish)
    assert (out/"metadata.json").is_file()
    assert (out/"thumbnails").is_dir()

def test_cli_agent_manifest_and_make_help(tmp_path):
    from typer.testing import CliRunner
    from daddykaido.cli import app
    r=CliRunner().invoke(app, ["agent-manifest"])
    assert r.exit_code==0
    r2=CliRunner().invoke(app, ["doctor", "--help"])
    assert r2.exit_code==0
    r3=CliRunner().invoke(app, ["publish", "--help"])
    assert r3.exit_code==0

def test_no_secrets_in_pack(tmp_path):
    cfg=cfg_at(tmp_path)
    voice=tmp_path/"v2.mp3"
    voice.write_bytes(b"\x00"*1000)
    from daddykaido.pipeline.make import run_make
    res=run_make(voice, config=cfg, quality="draft")
    txt=""
    for f in Path(res["out_dir"]).rglob("*.md"):
        txt+=f.read_text(errors="ignore")
    assert "api_key" not in txt.lower() or "[REDACTED" in txt
