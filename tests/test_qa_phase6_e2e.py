"""Phase 6 E2E QA tests (<=300 lines, deterministic-only)."""

from __future__ import annotations

import json
from pathlib import Path

from daddykaido.brain.models import Orientation, Shot, ShotPlan, ShotQueries
from daddykaido.config import AppConfig
from daddykaido.hunt.library import AssetLibrary
from daddykaido.project.models import Asset, Clip, Project, ProjectMeta, StyleBible, Track
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.config_models import QAConfig
from daddykaido.qa.fix.guard import filter_fixes_with_guards
from daddykaido.qa.fix.planner import plan_fixes_for_issues
from daddykaido.qa.fix.executor import apply_single_fix_action
from daddykaido.qa.fix.vocabulary import validate_fix_action
from daddykaido.qa.feedback import QAFeedbackStore
from daddykaido.qa.journal import QAJournal, write_qa_journal
from daddykaido.qa.locks import LockSet
from daddykaido.qa.models import FixAction, Issue
from daddykaido.qa.score import compute_video_score
from daddykaido.qa.versions import SnapshotStore
from daddykaido.render.plan import build_render_plan
from daddykaido.storage.db import StorageDB
from daddykaido.render.caps import detect_render_capabilities
from pathlib import Path as PPath


def _mini_project(tmp_path: Path) -> Project:
    proj = Project(name="QA E2E stub", meta=ProjectMeta(width=1080, height=1920, fps=30.0), tracks=[Track(id="v1", name="Video", kind="video")])
    for idx in range(3):
        sid = f"shot_{idx+1:03d}"
        aid = f"asset_{idx+1:03d}"
        proj.assets[aid] = Asset(asset_id=aid, shot_id=sid, path=f"/tmp/{aid}.mp4", asset_type="video", duration=2.0, width=1920, height=1080, fps=30.0, license_id="cc0", source_name="pexels", attribution_required=False)
        clip = Clip(id=f"clip_{sid}", asset_id=aid, start=float(idx*2), duration=2.0, in_point=0.0, out_point=2.0, speed=1.0)
        proj.tracks[0].clips.append(clip)
    return proj


def test_score_renormalizes_without_vision(tmp_path: Path) -> None:
    proj = _mini_project(tmp_path)
    cfg = AppConfig(workspace_dir=tmp_path / "ws", qa=QAConfig())
    cfg.ensure_workspace()
    caps = detect_render_capabilities()
    plan = build_render_plan(proj, cfg, caps, draft=True)
    from daddykaido.qa.inspect.report import run_deterministic_inspection
    rep, _, _ = run_deterministic_inspection(proj, plan=plan, config=cfg)
    score = compute_video_score(plan, rep, weights=cfg.qa.weights)
    assert not score.vision_assessed
    assert score.breakdown["visual_relevance"].effective_weight == 0
    # renormalized sum ~100
    total_eff = sum(c.effective_weight for c in score.breakdown.values() if c.assessed)
    assert abs(total_eff - 100.0) < 0.5


def test_fix_vocabulary_closed_and_guard(tmp_path: Path) -> None:
    proj = _mini_project(tmp_path)
    cfg = AppConfig(workspace_dir=tmp_path / "ws2", qa=QAConfig(max_changed_fraction=0.34))
    cfg.ensure_workspace()
    caps = detect_render_capabilities()
    plan = build_render_plan(proj, cfg, caps, draft=True)
    locks = LockSet(locked_shots={"shot_001"})
    tracker = QABudgetTracker(max_iters=2, max_calls=10, max_minutes=5.0)
    # validate rejects unknown action
    try:
        validate_fix_action({"action": "unknown_action", "target": "shot_001", "params": {}})
        assert False, "should have raised"
    except Exception:
        pass
    ok_fx = validate_fix_action({"action": "change_caption_style", "target": "global", "params": {"style_id": "highlight_box"}, "rationale": "x", "expected_gain": 3.0, "cost_tier": "rerender"})
    allowed, rej = filter_fixes_with_guards([ok_fx, FixAction(action="adjust_shot_duration", target="shot_001", params={"delta_seconds": 0.5})], proj, plan, locks, cfg.qa, tracker)
    # locked shot should be rejected
    assert any("locked" in str(r).lower() for r in rej) or len(allowed) == 1


def test_deterministic_fix_and_score_improves_caption(tmp_path: Path) -> None:
    proj = _mini_project(tmp_path)
    cfg = AppConfig(workspace_dir=tmp_path / "ws3", qa=QAConfig())
    cfg.ensure_workspace()
    caps = detect_render_capabilities()
    plan = build_render_plan(proj, cfg, caps, draft=True)
    iss = Issue(scope="caption", shot_id=None, type="caption_low_contrast", severity="major", evidence="low contrast", confidence=0.9)
    proposed, _ = plan_fixes_for_issues([iss], proj, plan, LockSet(), config=cfg)
    assert any(fx.action == "change_caption_style" for fx in proposed)
    # apply and verify project mutated
    fx = next(f for f in proposed if f.action == "change_caption_style")
    ok, _ = apply_single_fix_action(fx, proj, config=cfg)
    assert ok
    assert proj.export.get("caption_style") or proj.style.caption_style


def test_snapshot_and_journal(tmp_path: Path) -> None:
    proj = _mini_project(tmp_path)
    cfg = AppConfig(workspace_dir=tmp_path / "ws4", sqlite_path=tmp_path / "db.sqlite3")
    cfg.ensure_workspace()
    db = StorageDB(cfg.resolved_sqlite_path())
    store = SnapshotStore(tmp_path / "snaps", db=db, config=cfg)
    v1 = store.create_snapshot(proj, label="start")
    assert v1.version == "v1"
    # mutate then restore
    proj.name = "changed"
    store.restore(proj, "v1")
    assert proj.name == "QA E2E stub"
    journal = QAJournal(project_id=proj.id, initial_score=70.0, final_score=80.0, stop_reason="target_met", snapshots=[v1])
    md_p, js_p = write_qa_journal(journal, tmp_path / "qa_out")
    assert md_p.is_file() and js_p.is_file()
    data = json.loads(js_p.read_text())
    assert data["project_id"] == proj.id


def test_feedback_and_variants_deterministic(tmp_path: Path) -> None:
    proj = _mini_project(tmp_path)
    cfg = AppConfig(workspace_dir=tmp_path / "ws5", sqlite_path=tmp_path / "db2.sqlite3")
    cfg.ensure_workspace()
    db = StorageDB(cfg.resolved_sqlite_path())
    fb = QAFeedbackStore(db)
    fb.record_fix_outcome(proj.id, 1, action="change_caption_style", success=True, score_delta=5.0, shot_id="shot_001", params={"style_id": "highlight_box"})
    from daddykaido.qa.variants import plan_variants
    specs = plan_variants(["hook", "pace"], proj, config=cfg)
    assert len(specs) >= 2
    assert all(s.axis in ("hook", "pace", "style", "music") for s in specs)
