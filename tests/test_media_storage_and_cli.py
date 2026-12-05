"""Tests for SQLite StorageDB, ContentCache, FFmpeg helpers, Smoke Render, and full CLI workflow."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from daddykaido.cli import app
from daddykaido.media import detect_ffmpeg, ffmpeg_install_hint, parse_progress_seconds, probe_media, render_smoke, run_ffmpeg
from daddykaido.project.models import Asset, AudioClip, Clip, Project, ProjectMeta, Track
from daddykaido.storage import ContentCache, StorageDB, sha256_bytes

runner = CliRunner()


def test_storage_db_assets_runs_and_content_cache(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "dk.sqlite3")
    rec = db.upsert_asset(
        asset_id="ast_1",
        path="/tmp/video.mp4",
        asset_type="video",
        duration=12.5,
        license_name="Pexels Free License",
        source_url="https://pexels.com/video/1",
        attribution="Jane Doe",
        sha256="abc123",
    )
    assert rec["license"] == "Pexels Free License"
    assert len(db.list_assets()) == 1

    run_rec = db.record_run("run_1", "proj_1", "smoke_render", "running", {"fps": 30})
    assert run_rec["status"] == "running"
    done_rec = db.record_run("run_1", "proj_1", "smoke_render", "completed", {"output": "out.mp4"}, finished=True)
    assert done_rec["finished_at"] is not None

    cache = ContentCache(tmp_path / "cache", db=db)
    cache.put_json("probe_v1", {"duration": 5.2, "codec": "h264"})
    assert cache.get_json("probe_v1") == {"duration": 5.2, "codec": "h264"}
    assert cache.get_json("missing_key") is None
    assert len(sha256_bytes(b"daddykaido")) == 64


def test_ffmpeg_progress_parser_and_install_hint() -> None:
    sample = "frame=  120 fps=60 q=28.0 size=     256kB time=00:00:04.00 bitrate= 524.3kbits/s"
    assert parse_progress_seconds(sample) == 4.0
    assert parse_progress_seconds("out_time_us=2500000") == 2.5
    assert "ffmpeg" in ffmpeg_install_hint().lower()


def test_cli_no_args_shows_providers_hub_when_no_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setenv("DK_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("DK_SECRETS_FILE", str(tmp_path / "secrets.yaml"))
    for env_var in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "GITHUB_TOKEN", "HF_TOKEN"):
        monkeypatch.delenv(env_var, raising=False)

    res = runner.invoke(app, [])
    assert res.exit_code == 0
    assert "Providers Hub" in res.stdout
    assert "groq" in res.stdout


def test_cli_end_to_end_json_commands_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setenv("DK_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("DK_SECRETS_FILE", str(tmp_path / "secrets.yaml"))

    # 1. init & doctor
    r_init = runner.invoke(app, ["init", "--json"])
    assert r_init.exit_code == 0 and json.loads(r_init.stdout)["ok"] is True

    r_doc = runner.invoke(app, ["doctor", "--json"])
    assert r_doc.exit_code == 0
    doc_data = json.loads(r_doc.stdout)
    assert doc_data["python"]["ok"] is True

    # 2. providers add-key, baddy on/off/status
    r_key = runner.invoke(app, ["providers", "add-key", "groq", "gsk_CliAddedSecretKey12345", "--json"])
    assert r_key.exit_code == 0
    assert json.loads(r_key.stdout)["masked_key"] == "gsk_...45"

    r_on = runner.invoke(app, ["baddy", "on", "--json"])
    assert r_on.exit_code == 0 and json.loads(r_on.stdout)["enabled"] is True

    r_st = runner.invoke(app, ["baddy", "status", "--json"])
    assert r_st.exit_code == 0 and "Daddy" in json.loads(r_st.stdout)["label"]

    # 3. new-project -> apply commands JSON -> validate -> summary
    proj_path = tmp_path / "demo_project.json"
    r_new = runner.invoke(app, ["new-project", str(proj_path), "--name", "CLI Video", "--json"])
    assert r_new.exit_code == 0

    cmds_file = tmp_path / "edits.json"
    cmds_file.write_text(
        json.dumps(
            [
                {
                    "command": "add_clip",
                    "args": {
                        "track_id": "v1",
                        "asset_id": "a_vid",
                        "asset_path": "stock.mp4",
                        "asset_type": "video",
                        "asset_duration": 10.0,
                        "start": 0.0,
                        "duration": 3.0,
                        "clip_id": "clip_main",
                    },
                },
                {
                    "command": "apply_effect",
                    "args": {"clip_id": "clip_main", "plugin": "zoom_effect", "params": {"end_zoom": 1.1}},
                },
                {
                    "command": "add_caption_block",
                    "args": {"track_id": "c1", "start": 0.0, "duration": 2.0, "text": "Autonomous AI Edit"},
                },
            ]
        ),
        encoding="utf-8",
    )
    r_apply = runner.invoke(app, ["apply", str(proj_path), str(cmds_file), "--json"])
    assert r_apply.exit_code == 0 and json.loads(r_apply.stdout)["data"]["applied_count"] == 3

    r_val = runner.invoke(app, ["validate", str(proj_path), "--json"])
    assert r_val.exit_code == 0 and json.loads(r_val.stdout)["ok"] is True

    r_sum = runner.invoke(app, ["summary", str(proj_path), "--json"])
    assert r_sum.exit_code == 0
    assert "Autonomous AI Edit" in json.loads(r_sum.stdout)["summary"]

    # 4. commands, plugins list, skills list, version
    assert runner.invoke(app, ["commands", "--json"]).exit_code == 0
    assert runner.invoke(app, ["plugins", "list", "--json"]).exit_code == 0
    assert runner.invoke(app, ["skills", "list", "--json"]).exit_code == 0
    assert runner.invoke(app, ["version", "--json"]).exit_code == 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe not installed")
def test_smoke_render_end_to_end_with_lavfi_generated_media(tmp_path: Path) -> None:
    info = detect_ffmpeg()
    assert info.ffmpeg_path.exists()

    vid_path = tmp_path / "src_vid.mp4"
    aud_path = tmp_path / "src_aud.wav"
    out_path = tmp_path / "rendered.mp4"

    run_ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=30", "-pix_fmt", "yuv420p", str(vid_path)])
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(aud_path)])

    probed_v = probe_media(vid_path)
    assert probed_v.has_video is True and probed_v.width == 320 and probed_v.duration >= 2.8

    proj = Project(
        name="SmokeTest",
        meta=ProjectMeta(width=320, height=240, fps=30.0, aspect="4:3"),
        assets={
            "v1_a": Asset(id="v1_a", path=str(vid_path), type="video", duration=3.0),
            "a1_a": Asset(id="a1_a", path=str(aud_path), type="audio", duration=3.0),
        },
        tracks=[
            Track(id="v1", kind="video", clips=[Clip(id="c1", asset_id="v1_a", start=0.0, duration=1.5, in_point=0.5)]),
            Track(id="a1", kind="audio", audio_clips=[AudioClip(id="ac1", asset_id="a1_a", start=0.0, duration=1.5)]),
        ],
    )
    rendered = render_smoke(proj, out_path)
    assert rendered.is_file() and rendered.stat().st_size > 500
    out_probe = probe_media(rendered)
    assert out_probe.has_video is True and out_probe.has_audio is True
