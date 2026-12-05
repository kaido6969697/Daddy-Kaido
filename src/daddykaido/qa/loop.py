"""Budgeted non-regressing auto-re-edit QA loop (`qa_journal.md`, dirty-shot re-judging, rollback, Ctrl+C safe-state)."""
from __future__ import annotations
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from pydantic import BaseModel, Field
from daddykaido.config import AppConfig, load_config
from daddykaido.llm.vault import KeyVault
from daddykaido.project.models import Project
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.feedback import QAFeedbackStore
from daddykaido.qa.inspect.report import run_deterministic_inspection
from daddykaido.qa.journal import QAJournal, QAJournalEntry, write_qa_journal, write_qa_summary_json
from daddykaido.qa.locks import LockSet
from daddykaido.qa.models import Issue, QA_SCHEMA_VERSION, ShotVerdict, VideoScore
from daddykaido.qa.score import compute_video_score
from daddykaido.qa.versions import SnapshotStore
from daddykaido.qa.vision.consistency import resolve_borderline_verdicts
from daddykaido.qa.vision.editor_review import EditorReviewOutput, run_editor_review
from daddykaido.qa.vision.judge import judge_shots_with_vision
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.plan import build_render_plan
from daddykaido.render.qc import RenderReport
from daddykaido.storage.db import StorageDB
class QALoopResult(BaseModel):
    """Result payload returned by `run_qa_loop` and serialized for CLI --json."""
    schema_version: str = QA_SCHEMA_VERSION
    project_id: str
    initial_score: VideoScore
    final_score: VideoScore
    iterations: int = 0
    best_score: float = 0.0
    best_version: str = ""
    stop_reason: str = ""
    journal: QAJournal | None = None
    qc_report: RenderReport | None = None
    verdicts_by_shot: dict[str, ShotVerdict] = Field(default_factory=dict)
    editor_review: EditorReviewOutput | None = None
    warnings: list[str] = Field(default_factory=list)
def _shot_drops(old: VideoScore, new: VideoScore, max_drop: float) -> list[str]:
    return [sid for sid, ov in old.shot_scores.items() if (ov - new.shot_scores.get(sid, ov)) > max_drop]

def run_qa_loop(
    project: Project,
    *,
    config: AppConfig | None = None,
    db: StorageDB | None = None,
    vault: KeyVault | None = None,
    baddy: Any | None = None,
    explicit_sources: list[str] | None = None,
    locks: LockSet | None = None,
    budget: QABudgetTracker | None = None,
    work_dir: Path | None = None,
    vision_mode: str | None = None,
    force_reinspect_all: bool = False,
    render_draft: bool = True,
    notice_cb: Any | None = None,
) -> QALoopResult:
    """Run the budgeted QA inspection -> judge -> score -> fix -> rerender loop with rollback and journal output."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    caps = detect_render_capabilities()
    store_db = db or StorageDB(cfg.resolved_sqlite_path())
    kv = vault or KeyVault(secrets_path=cfg.secrets_file)
    active_locks = locks or LockSet()
    tracker = budget or QABudgetTracker.from_qa_config(cfg.qa)
    w_dir = work_dir or (ws.root / "qa" / project.id)
    w_dir.mkdir(parents=True, exist_ok=True)
    snaps_dir = w_dir / "snapshots"
    snaps_dir.mkdir(parents=True, exist_ok=True)
    snaps = SnapshotStore(snaps_dir, db=store_db, config=cfg)
    feedback = QAFeedbackStore(store_db)
    vm = (vision_mode or cfg.qa.vision_mode or "auto").lower()
    if baddy is None and vm != "off":
        try:
            from daddykaido.llm.baddy import BaddyEngine
            baddy = BaddyEngine(cfg, kv)  # type: ignore[arg-type]
        except Exception:
            baddy = None

    v1 = snaps.create_snapshot(project, label="qa_loop_start")
    journal = QAJournal(project_id=project.id, snapshots=[v1])
    plan = build_render_plan(project, cfg, caps, draft=True)
    video_path: Path | None = None
    qc_report: RenderReport | None = None
    if render_draft:
        try:
            video_path, qc_report = _render_and_qc(project, plan, cfg, w_dir)
        except Exception:
            pass

    inspection, shot_frames, hook_frames = run_deterministic_inspection(
        project, video_path=video_path, plan=plan, qc_report=qc_report, config=cfg, thumbs_dir=w_dir / "thumbs", out_dir=w_dir
    )
    verdicts: dict[str, ShotVerdict] = {}
    warns: list[str] = []
    if baddy is not None:
        try:
            verdicts, warns = judge_shots_with_vision(shot_frames, plan, baddy, story_context=project.name, config=cfg, budget=tracker, work_dir=w_dir / "vision_grids", vision_mode=vm, notice_cb=notice_cb)
            verdicts = resolve_borderline_verdicts(verdicts, baddy, plan, shot_frames, w_dir / "vision_grids", cfg, tracker, vm)
        except Exception as exc:
            warns.append(f"Vision judging failed: {exc}")
    editor: EditorReviewOutput | None = None
    try:
        editor, e_warn = run_editor_review(plan, inspection, verdicts, hook_frames, baddy, config=cfg, budget=tracker, work_dir=w_dir / "vision_grids", vision_mode=vm)
        warns.extend(e_warn)
    except Exception:
        pass

    score = compute_video_score(plan, inspection, qc_report=qc_report, verdicts_by_shot=verdicts, editor_review=editor, weights=cfg.qa.weights)
    journal.initial_score = score.total
    best_score, best_ver = score.total, v1.version
    journal.final_score = score.total
    stop_reason = ""
    iter_idx = 0

    if score.total < cfg.qa.target_score or score.blocker_count > 0:
        est = tracker.estimate_run(len(plan.segments), vision_enabled=len(verdicts) > 0)
        if notice_cb:
            try:
                notice_cb(est.summary)
            except Exception:
                pass
        try:
            while True:
                if not tracker.begin_iteration():
                    stop_reason = tracker.stop_reason() or "max_iters_or_time"
                    break
                if score.total >= cfg.qa.target_score and score.blocker_count == 0:
                    stop_reason = "target_met"
                    break
                iter_idx += 1
                t0 = time.monotonic()
                plan, inspection, verdicts, editor, shot_frames, video_path, qc_report, score, should_stop, reason = _run_iter(
                    iter_idx, project, plan, inspection, verdicts, editor, shot_frames, hook_frames,
                    video_path, qc_report, cfg, store_db, kv, baddy, caps, tracker, snaps, feedback, active_locks,
                    w_dir, vm, journal, score, best_score, best_ver, explicit_sources, force_reinspect_all, warns, notice_cb, render_draft, t0,
                )
                if reason == "no_fixes_proposed":
                    stop_reason = reason
                    break
                if should_stop:
                    stop_reason = "non_regression_rollback"
                    break
                if score.total > best_score:
                    best_score, best_ver = score.total, snaps.list_versions()[-1]
                if tracker.time_exhausted() or not tracker.can_call(calls=1):
                    stop_reason = tracker.stop_reason() or "budget_exhausted"
                    break
                if iter_idx >= 2 and len(journal.entries) >= 2 and all(e.delta < cfg.qa.plateau_min_gain for e in journal.entries[-2:]):
                    stop_reason = "plateau"
                    break
        except KeyboardInterrupt:
            stop_reason = "interrupted"
            try:
                snaps.restore(project, best_ver)
            except Exception:
                pass
    else:
        stop_reason = "target_met"

    journal.final_score = score.total
    journal.stop_reason = stop_reason or tracker.stop_reason() or "completed"
    journal.budget_calls_used = tracker.calls_used
    journal.budget_images_used = tracker.images_used
    journal.elapsed_minutes = round(tracker.elapsed_minutes(), 2)
    journal.finished_at = datetime.now(tz=timezone.utc).isoformat()
    try:
        write_qa_journal(journal, w_dir)
        remaining: list[Issue] = list(inspection.issues)
        for v in verdicts.values():
            remaining.extend(v.issues)
        if editor and editor.issues:
            remaining.extend(editor.issues)
        write_qa_summary_json(journal, score, remaining, w_dir)
    except Exception:
        pass
    return QALoopResult(
        project_id=project.id, initial_score=VideoScore(total=journal.initial_score) if not journal.entries else score,
        final_score=score, iterations=len(journal.entries), best_score=best_score, best_version=best_ver,
        stop_reason=journal.stop_reason, journal=journal, qc_report=qc_report,
        verdicts_by_shot=verdicts, editor_review=editor, warnings=warns,
    )

def _run_iter(
    idx: int, project: Project, plan: Any, inspection: Any, verdicts: dict[str, Any], editor: Any,
    shot_frames: Any, hook_frames: Any, video_path: Path | None, qc_report: Any, cfg: AppConfig,
    store_db: Any, kv: Any, baddy: Any, caps: Any, tracker: QABudgetTracker, snaps: SnapshotStore,
    feedback: QAFeedbackStore, locks: LockSet, w_dir: Path, vm: str, journal: QAJournal,
    score_ref: VideoScore, best_score: float, best_ver: str, explicit_sources: list[str] | None,
    force_all: bool, warns: list[str], notice_cb: Any, render_draft: bool, t0: float,
) -> tuple[Any, Any, dict[str, Any], Any, Any, Path | None, Any, VideoScore, bool, str]:
    """Run one iteration; returns `(plan, inspection, verdicts, editor, shot_frames, video_path, qc, new_score, should_stop, reason)`."""
    from daddykaido.qa.fix.guard import filter_fixes_with_guards
    from daddykaido.qa.fix.planner import plan_fixes_for_issues
    from daddykaido.qa.fix.executor import execute_fix_actions
    proposed, llm_rej = plan_fixes_for_issues(
        inspection.issues + [iss for v in verdicts.values() for iss in v.issues] + (editor.issues if editor else []),
        project, plan, locks, verdicts_by_shot=verdicts, baddy=baddy, db=store_db, config=cfg, budget=tracker, only_local=(vm == "local"),
    )
    allowed, guard_rej = filter_fixes_with_guards(proposed, project, plan, locks, cfg.qa, tracker)
    all_rej = llm_rej + guard_rej
    if not allowed:
        journal.entries.append(QAJournalEntry(
            index=idx, snapshot_version=snaps.list_versions()[-1] if snaps.list_versions() else "v1",
            score_before=score_ref.total, score_after=score_ref.total, best_score=best_score, delta=0.0,
            blockers=score_ref.blocker_count, majors=score_ref.major_count, fixes_rejected=all_rej, duration_s=round(time.monotonic() - t0, 2),
        ))
        return plan, inspection, verdicts, editor, shot_frames, video_path, qc_report, score_ref, False, "no_fixes_proposed"

    pre = snaps.create_snapshot(project, label=f"iter_{idx}_pre")
    if pre not in journal.snapshots:
        journal.snapshots.append(pre)
    applied, failed, dirty = execute_fix_actions(allowed, project, config=cfg, db=store_db, vault=kv, explicit_sources=explicit_sources)
    all_rej.extend(failed)
    for fx in applied:
        try:
            feedback.record_fix_outcome(project.id, idx, action=fx.action, success=True, score_delta=0.0, shot_id=fx.target, params=fx.params)
        except Exception:
            pass
    plan = build_render_plan(project, cfg, caps, draft=True)
    old_ref = score_ref
    if render_draft:
        try:
            video_path, qc_report = _render_and_qc(project, plan, cfg, w_dir)
        except Exception as exc:
            warns.append(f"Rerender {idx} failed: {exc}")
    only = None if force_all else (set(dirty) if dirty else None)
    new_ins, new_frames, new_hook = run_deterministic_inspection(project, video_path=video_path, plan=plan, qc_report=qc_report, config=cfg, thumbs_dir=w_dir / "thumbs", out_dir=w_dir, only_shots=only)
    if dirty and not force_all and verdicts:
        fresh = [sf for sf in new_frames if sf.shot_id in dirty]
        if fresh and baddy is not None:
            try:
                fv, _ = judge_shots_with_vision(fresh, plan, baddy, story_context=project.name, config=cfg, budget=tracker, work_dir=w_dir / "vision_grids", vision_mode=vm, notice_cb=notice_cb)
                for sid, v in fv.items():
                    verdicts[sid] = v
            except Exception:
                pass
        inspection = new_ins
    else:
        inspection, shot_frames, hook_frames = new_ins, new_frames, new_hook
        if baddy is not None and new_frames:
            try:
                verdicts, _ = judge_shots_with_vision(new_frames, plan, baddy, story_context=project.name, config=cfg, budget=tracker, work_dir=w_dir / "vision_grids", vision_mode=vm, notice_cb=notice_cb)
                verdicts = resolve_borderline_verdicts(verdicts, baddy, plan, new_frames, w_dir / "vision_grids", cfg, tracker, vm)
            except Exception:
                pass
    if idx == cfg.qa.max_iters or not tracker.can_call(calls=1):
        try:
            editor, _ = run_editor_review(plan, inspection, verdicts, new_hook if 'new_hook' in locals() else hook_frames, baddy, config=cfg, budget=tracker, work_dir=w_dir / "vision_grids", vision_mode=vm)  # type: ignore[possibly-undefined]
        except Exception:
            pass
    new_score = compute_video_score(plan, inspection, qc_report=qc_report, verdicts_by_shot=verdicts, editor_review=editor, weights=cfg.qa.weights)
    if new_score.blocker_count > old_ref.blocker_count or _shot_drops(old_ref, new_score, cfg.qa.non_regression_shot_drop_max):
        deg = snaps.create_snapshot(project, label=f"iter_{idx}_degraded")
        journal.snapshots.append(deg)
        plan = _rb(project, snaps, best_ver, cfg, caps)
        journal.entries.append(QAJournalEntry(
            index=idx, snapshot_version=deg.version, score_before=old_ref.total, score_after=new_score.total, best_score=best_score,
            delta=round(new_score.total - old_ref.total, 2), blockers=new_score.blocker_count, majors=new_score.major_count,
            dirty_shots=sorted(dirty), fixes_applied=applied, fixes_rejected=all_rej, rolled_back=True,
            rollback_reason=f"blockers {old_ref.blocker_count}->{new_score.blocker_count} or shot drops", calls_used=tracker.current_iter_calls, duration_s=round(time.monotonic() - t0, 2),
        ))
        return plan, inspection, verdicts, editor, shot_frames, video_path, qc_report, score_ref, True, ""
    if new_score.total < best_score - cfg.qa.plateau_min_gain:
        deg = snaps.create_snapshot(project, label=f"iter_{idx}_degraded")
        journal.snapshots.append(deg)
        plan = _rb(project, snaps, best_ver, cfg, caps)
        journal.entries.append(QAJournalEntry(
            index=idx, snapshot_version=deg.version, score_before=old_ref.total, score_after=new_score.total, best_score=best_score,
            delta=round(new_score.total - old_ref.total, 2), blockers=new_score.blocker_count, majors=new_score.major_count,
            dirty_shots=sorted(dirty), fixes_applied=applied, fixes_rejected=all_rej, rolled_back=True,
            rollback_reason=f"new {new_score.total:.1f} < best {best_score:.1f} - {cfg.qa.plateau_min_gain}", calls_used=tracker.current_iter_calls, duration_s=round(time.monotonic() - t0, 2),
        ))
        return plan, inspection, verdicts, editor, shot_frames, video_path, qc_report, score_ref, True, ""
    post = snaps.create_snapshot(project, label=f"iter_{idx}_post")
    journal.snapshots.append(post)
    journal.entries.append(QAJournalEntry(
        index=idx, snapshot_version=post.version, score_before=old_ref.total, score_after=new_score.total, best_score=max(best_score, new_score.total),
        delta=round(new_score.total - old_ref.total, 2), blockers=new_score.blocker_count, majors=new_score.major_count,
        dirty_shots=sorted(dirty), fixes_applied=applied, fixes_rejected=all_rej, calls_used=tracker.current_iter_calls, duration_s=round(time.monotonic() - t0, 2),
    ))
    return plan, inspection, verdicts, editor, shot_frames, video_path, qc_report, new_score, False, ""

def _render_and_qc(project: Project, plan: Any, cfg: AppConfig, work_dir: Path) -> tuple[Path | None, Any]:
    """Render draft MP4 and return QC report."""
    try:
        from daddykaido.render.engine import render_project_to_mp4 as _r
        out = _r(project, cfg, output_mp4=work_dir / f"{project.id}_draft.mp4", draft=True, enforce_qc=False, generate_artifacts=False)
        return out.final_mp4, out.report
    except Exception:
        return None, None

def _rb(project: Project, snaps: Any, best_ver: str, cfg: AppConfig, caps: Any) -> Any:
    try:
        snaps.restore(project, best_ver)
    except Exception:
        pass
    return build_render_plan(project, cfg, caps, draft=True)
