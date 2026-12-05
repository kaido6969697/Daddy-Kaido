"""End-to-end offline tests for Phase 4 HuntOrchestrator, 20-shot plan resolution, crash resume, library reuse, apply/undo, validation, and CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from typer.testing import CliRunner

from daddykaido.brain.apply import ApplyShotPlanCommand
from daddykaido.brain.models import FallbackStep, Shot, ShotPlan, ShotQueries
from daddykaido.brain.plan_io import load_shot_plan
from daddykaido.cli import app
from daddykaido.config import AppConfig
from daddykaido.hunt.apply import ResolveAssetCommand, SwapAssetCommand, pick_best_video_segment
from daddykaido.hunt.hunter import run_hunt_pipeline
from daddykaido.hunt.state import HuntStateStore
from daddykaido.llm.vault import KeyVault
from daddykaido.media.smoke_render import render_smoke
from daddykaido.plugins.events import EventBus
from daddykaido.project.io import save_project
from daddykaido.project.models import Project, ProjectMeta, Track
from daddykaido.project.validate import validate_project
from daddykaido.storage.db import StorageDB

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _make_test_config(tmp_path: Path) -> AppConfig:
    ws = tmp_path / "ws"
    cfg = AppConfig(
        workspace_dir=ws,
        secrets_file=tmp_path / "secrets.yaml",
        contact="qa@daddykaido.local",
    )
    cfg.ensure_workspace()
    return cfg


def test_20_shot_plan_resolves_offline_via_fake_source_and_reuses_library_on_second_run(tmp_path: Path) -> None:
    cfg = _make_test_config(tmp_path)
    db = StorageDB(cfg.resolved_sqlite_path())
    vault = KeyVault(secrets_path=cfg.secrets_file)
    plan_path = FIXTURES / "shot_plan_20.json"
    plan = load_shot_plan(plan_path)
    proj = Project(
        name="Fixture 20 Short",
        meta=ProjectMeta(width=1080, height=1920, fps=30.0, aspect="9:16"),
        tracks=[Track(id="v1", name="Main Video", kind="video")],
    )
    ApplyShotPlanCommand(proj, shot_plan_path=str(plan_path)).execute()

    bus = EventBus()
    events: list[str] = []
    bus.on("hunt.progress", lambda _ev, p: events.append(f"prog:{p['shot_id']}"))
    bus.on("hunt.resolved", lambda _ev, p: events.append(f"res:{p['shot_id']}"))

    report1 = asyncio.run(
        run_hunt_pipeline(
            plan=plan, project=proj, config=cfg, vault=vault, db=db,
            explicit_sources=["fake"], plan_path=plan_path, out_dir=tmp_path / "out1", event_bus=bus,
        )
    )
    # 18 asset_hunter shots resolved + 2 render_engine shots skipped cleanly (0 unresolved!)
    assert report1.resolved_count + report1.substituted_count == 18
    assert report1.skipped_render_engine_count == 2
    assert report1.unresolved_count == 0
    assert len([e for e in events if e.startswith("prog:")]) == 20
    assert len([e for e in events if e.startswith("res:")]) == 18
    assert Path(report1.credits_files["credits_txt"]).is_file()

    # Pre-render project validation passes with 0 errors (2 render_engine placeholders remain status='pending' for Phase 5)
    issues_pre = validate_project(proj, check_files_exist=True, for_render=False)
    assert [i for i in issues_pre if i.severity == "error"] == []

    # Final render validation (`for_render=True`) flags the 2 un-rendered Phase-5 `pending` placeholders as errors
    issues_render = validate_project(proj, check_files_exist=True, for_render=True)
    assert any(i.code == "PENDING_ASSET_AT_RENDER" for i in issues_render)

    # Second project with same queries hits local SQLite AssetLibrary first!
    proj2 = Project(name="Second Project Reusing Library", meta=ProjectMeta(width=1080, height=1920, fps=30.0, aspect="9:16"))
    small_plan = plan.model_copy(update={"shots": plan.shots[:4]})
    report2 = asyncio.run(
        run_hunt_pipeline(
            plan=small_plan, project=proj2, config=cfg, vault=vault, db=db,
            explicit_sources=[],  # ZERO external/fake sources enabled -> must resolve 100% from local library!
            library_first=True, out_dir=tmp_path / "out2",
        )
    )
    assert report2.resolved_count == 3  # shots 1, 2, 4 (shot 3 is render_engine)
    assert report2.skipped_render_engine_count == 1
    assert report2.downloads_completed == 0


def test_crash_resume_skips_already_resolved_shots_and_rebinds_project(tmp_path: Path) -> None:
    cfg = _make_test_config(tmp_path)
    db = StorageDB(cfg.resolved_sqlite_path())
    vault = KeyVault(secrets_path=cfg.secrets_file)
    plan_path = FIXTURES / "shot_plan_20.json"
    full_plan = load_shot_plan(plan_path)
    sub_plan = full_plan.model_copy(update={"shots": full_plan.shots[:4]})

    proj_a = Project(name="Crash Sim", meta=ProjectMeta(width=1080, height=1920, fps=30.0, aspect="9:16"))
    rep_a = asyncio.run(
        run_hunt_pipeline(
            plan=sub_plan, project=proj_a, config=cfg, vault=vault, db=db,
            explicit_sources=["fake"], max_downloads=2, out_dir=tmp_path / "crash_a",
        )
    )
    # With max_downloads=2 (1 primary + 1 backup on shot_001), shot_001 resolved, shot_002 unresolved/exhausted
    saved_state = HuntStateStore(db, project_id=proj_a.id, plan_hash=rep_a.plan_hash).load_all_results()
    assert saved_state["shot_001"].status == "resolved"

    # Simulate fresh unsaved project with same ID resuming after interruption without download cap
    proj_resumed = Project(id=proj_a.id, name="Crash Sim", meta=ProjectMeta(width=1080, height=1920, fps=30.0, aspect="9:16"))
    ApplyShotPlanCommand(proj_resumed, shot_plan_path=str(plan_path)).execute()
    rep_b = asyncio.run(
        run_hunt_pipeline(
            plan=sub_plan, project=proj_resumed, config=cfg, vault=vault, db=db,
            explicit_sources=["fake"], out_dir=tmp_path / "crash_b",
        )
    )
    assert rep_b.resolved_count == 3
    assert rep_b.unresolved_count == 0
    assert saved_state["shot_001"].chosen_asset_id in proj_resumed.assets


def test_query_ladder_substitutes_to_render_engine_or_marks_loud_unresolved(tmp_path: Path) -> None:
    cfg = _make_test_config(tmp_path)
    db = StorageDB(cfg.resolved_sqlite_path())
    vault = KeyVault(secrets_path=cfg.secrets_file)

    s_fb = Shot(
        id="shot_fb", start=0.0, end=2.0, duration=2.0, shot_type="stock_video",
        queries=ShotQueries(primary="zzz_nonexistent_alien_artifact_xyz"),
        fallback_chain=[FallbackStep(shot_type="text_card", query="FALLBACK TEXT")],
    )
    s_unres = Shot(
        id="shot_unres", start=2.0, end=4.0, duration=2.0, shot_type="stock_video",
        queries=ShotQueries(primary="qqq_impossible_unmatched_term_999"),
        fallback_chain=[],
    )
    plan = ShotPlan(shots=[s_fb, s_unres])
    proj = Project(name="Fallback Test", tracks=[Track(id="v1", name="Video", kind="video")])
    tmp_plan = tmp_path / "fb_plan.json"
    tmp_plan.write_text(json.dumps(plan.model_dump(mode="json")), encoding="utf-8")

    rep = asyncio.run(
        run_hunt_pipeline(
            plan=plan, project=proj, config=cfg, vault=vault, db=db,
            explicit_sources=[], plan_path=tmp_plan, out_dir=tmp_path / "fb_out",
        )
    )
    assert rep.substituted_count == 1
    assert rep.unresolved_count == 1
    assert rep.warnings  # loud warning emitted for unresolved shot!
    issues = validate_project(proj, for_render=False)
    assert any(i.code == "UNRESOLVED_SHOT_ASSET" and i.severity == "warning" for i in issues)


def test_middle_trim_segment_and_undoable_resolve_and_swap_commands(tmp_path: Path) -> None:
    # 10s source clip for 3s shot -> avoids first/last 0.5s and picks middle [3.5, 6.5]
    in_pt, out_pt, spd = pick_best_video_segment(source_duration=10.0, shot_duration=3.0, fps=30.0)
    assert in_pt >= 0.5 and out_pt <= 9.5
    assert round(out_pt - in_pt, 2) == 3.0
    assert spd == 1.0

    # Slightly short 2.4s clip for 3.0s shot -> gentle 0.8x slowdown
    in_s, out_s, spd_s = pick_best_video_segment(source_duration=2.4, shot_duration=3.0, fps=30.0)
    assert in_s == 0.0 and out_s == 2.4
    assert 0.75 <= spd_s < 1.0

    # Undo/redo verification on ResolveAssetCommand and SwapAssetCommand
    plan_path = FIXTURES / "shot_plan_20.json"
    proj = Project(name="Undo Test")
    ApplyShotPlanCommand(proj, shot_plan_path=str(plan_path)).execute()
    orig_clip_aid = proj.tracks[0].clips[0].asset_id

    f_a = tmp_path / "a.mp4"
    f_b = tmp_path / "b.png"
    f_a.write_bytes(b"fake_mp4")
    f_b.write_bytes(b"fake_png")

    cmd_res = ResolveAssetCommand(
        proj, shot_id="shot_001", asset_id="lib_fake_001", file_path=str(f_a),
        asset_type="video", duration=8.0, width=1080, height=1920, fps=30.0,
        license_id="cc0", author="Studio Kaido", source_name="fake",
    )
    cmd_res.execute()
    assert proj.tracks[0].clips[0].asset_id == "lib_fake_001"
    cmd_res.undo()
    assert proj.tracks[0].clips[0].asset_id == orig_clip_aid
    cmd_res.redo()
    assert proj.tracks[0].clips[0].asset_id == "lib_fake_001"

    # Register second asset & test SwapAssetCommand undo/redo
    ResolveAssetCommand(
        proj, shot_id="shot_002", asset_id="lib_fake_002", file_path=str(f_b),
        asset_type="image", width=1600, height=2400, license_id="cc0", source_name="fake",
    ).execute()
    swap_cmd = SwapAssetCommand(proj, shot_id="shot_001", new_asset_id="lib_fake_002")
    swap_cmd.execute()
    assert proj.tracks[0].clips[0].asset_id == "lib_fake_002"
    assert len(proj.tracks[0].clips[0].keyframes) >= 2  # Ken Burns keyframes attached for image!
    swap_cmd.undo()
    assert proj.tracks[0].clips[0].asset_id == "lib_fake_001"


def test_cli_hunt_sources_library_credits_and_smoke_render_end_to_end(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "cli_ws"
    secrets = tmp_path / "secrets.yaml"
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(ws))
    monkeypatch.setenv("DK_SECRETS_FILE", str(secrets))

    runner = CliRunner()

    # 1. `sources keys add` + `sources list --json` (secret never leaked!)
    r_key = runner.invoke(app, ["sources", "keys", "add", "pexels", "--key", "SUPER_SECRET_PEXELS_KEY_9999", "--json"])
    assert r_key.exit_code == 0
    assert "SUPER_SECRET_PEXELS_KEY_9999" not in r_key.stdout

    r_slist = runner.invoke(app, ["sources", "list", "--json"])
    assert r_slist.exit_code == 0
    assert "SUPER_SECRET_PEXELS_KEY_9999" not in r_slist.stdout
    slist_data = json.loads(r_slist.stdout)
    assert any(s["id"] == "pexels" and len(s["keys_masked"]) == 1 for s in slist_data["sources"])

    # 2. `sources test fake --json`
    r_stest = runner.invoke(app, ["sources", "test", "fake", "--query", "gold bullion", "--json"])
    assert r_stest.exit_code == 0
    assert json.loads(r_stest.stdout)["candidates_returned"] >= 1

    # 3. Build a 2-shot pure `asset_hunter` plan, run `daddykaido hunt`, then `render-smoke`!
    plan_2 = ShotPlan(
        shots=[
            Shot(id="shot_001", start=0.0, end=1.5, duration=1.5, shot_type="stock_video", queries=ShotQueries(primary="gold bullion vault", orientation="portrait")),
            Shot(id="shot_002", start=1.5, end=3.0, duration=1.5, shot_type="stock_video", queries=ShotQueries(primary="ocean waves cliffs", orientation="portrait")),
        ]
    )
    plan_file = tmp_path / "mini_plan.json"
    proj_file = tmp_path / "mini_proj.json"
    plan_file.write_text(json.dumps(plan_2.model_dump(mode="json")), encoding="utf-8")
    save_project(Project(name="CLI Mini", meta=ProjectMeta(width=540, height=960, fps=30.0, aspect="9:16")), proj_file)

    r_hunt = runner.invoke(app, ["hunt", str(plan_file), "--project", str(proj_file), "--sources", "fake", "--json"])
    assert r_hunt.exit_code == 0, r_hunt.stdout
    hunt_payload = json.loads(r_hunt.stdout)
    assert hunt_payload["report"]["resolved_count"] == 2

    # 4. `hunt report`, `hunt preview`, `hunt swap --next`, `library stats`, `credits build`
    assert runner.invoke(app, ["hunt", "report", "--project", str(proj_file), "--json"]).exit_code == 0
    assert runner.invoke(app, ["hunt", "preview", "shot_001", "--project", str(proj_file), "--json"]).exit_code == 0
    r_swap = runner.invoke(app, ["hunt", "swap", "shot_001", "--project", str(proj_file), "--next", "--json"])
    assert r_swap.exit_code == 0

    r_lib = runner.invoke(app, ["library", "stats", "--json"])
    assert r_lib.exit_code == 0
    assert json.loads(r_lib.stdout)["total_assets"] >= 2

    r_cred = runner.invoke(app, ["credits", "build", str(proj_file), "--json"])
    assert r_cred.exit_code == 0

    # 5. Smoke render the resolved Phase 4 project to real MP4!
    mp4_out = tmp_path / "rendered_phase4.mp4"
    r_render = runner.invoke(app, ["render-smoke", str(proj_file), str(mp4_out), "--json"])
    assert r_render.exit_code == 0, r_render.stdout
    assert mp4_out.is_file() and mp4_out.stat().st_size > 1000
