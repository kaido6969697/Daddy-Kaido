"""Phase 6 QA Typer sub-app (`qa inspect|score|fix|loop|diff|rollback|lock|unlock|calibrate`)."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.config import AppConfig
from daddykaido.project.io import load_project
from daddykaido.qa.budget import QABudgetTracker
from daddykaido.qa.locks import LockSet

qa_app = typer.Typer(help="QA inspector, fix loop & calibration (Phase 6 Aankhein).")


def _load_project_for_qa(path: Path | None) -> tuple[object, Path | None]:
    if path is None:
        return None, None
    from daddykaido.project.io import load_project as _lp
    return _lp(path), path


def _default_qa_out_dir(rt: RuntimeBundle, project: object | None, project_path: Path | None) -> Path:
    if project is not None:
        return rt.config.ensure_workspace() / "qa" / project.id  # type: ignore[union-attr]
    return rt.config.ensure_workspace() / "qa" / "_noproject"


@qa_app.command("inspect")
def qa_inspect(
    project_path: Path | None = typer.Argument(None, help="Project JSON path (or omit for render-only inspection)."),
    video: Path | None = typer.Option(None, "--video", help="Rendered MP4 to sample frames from."),
    out_dir: Path | None = typer.Option(None, "--out", help="Directory for inspection.json/md."),
    as_json: bool = JsonOpt,
) -> None:
    """Run the deterministic 7-domain inspection (no API cost, always available)."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path) if project_path else None
        from daddykaido.qa.inspect.report import run_deterministic_inspection
        if proj is None:
            from daddykaido.project.models import Project
            proj = Project(name="qa_inspect_stub")
        dest = out_dir or _default_qa_out_dir(rt, proj, project_path)
        report, _, _ = run_deterministic_inspection(proj, video_path=video, config=rt.config, out_dir=dest)
        emit_output({"ok": True, "issue_count": len(report.issues), "issues": [i.model_dump(mode="json") for i in report.issues], "report": report.model_dump(mode="json")}, as_json, f"Inspection: {len(report.issues)} issue(s) written to {dest}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("score")
def qa_score(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    video: Path | None = typer.Option(None, "--video", help="Rendered MP4 path."),
    as_json: bool = JsonOpt,
) -> None:
    """Compute VideoScore (0-100) with per-shot breakdown."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        from daddykaido.qa.inspect.report import run_deterministic_inspection
        from daddykaido.qa.score import compute_video_score
        report, _, _ = run_deterministic_inspection(proj, video_path=video, config=rt.config)
        from daddykaido.render.caps import detect_render_capabilities
        from daddykaido.render.plan import build_render_plan
        plan = build_render_plan(proj, rt.config, detect_render_capabilities(), draft=True)
        score = compute_video_score(plan, report, weights=rt.config.qa.weights)
        if as_json:
            emit_output({"ok": True, "score": score.model_dump(mode="json")}, True)
        else:
            console = Console()
            t = Table(title=f"VideoScore {score.total:.1f}/100  (vision={'ON' if score.vision_assessed else 'OFF'})")
            t.add_column("Component"); t.add_column("Raw"); t.add_column("Eff. Wt")
            for comp in score.breakdown.values():
                t.add_row(comp.name, f"{comp.raw_0_to_100:.1f}", f"{comp.effective_weight:.1f}%")
            console.print(t)
            for note in score.notes:
                console.print(f"[dim]{note}[/dim]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("fix")
def qa_fix(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    save: bool = typer.Option(False, "--save", help="Apply suggested fixes and save the project."),
    as_json: bool = JsonOpt,
) -> None:
    """Plan fixes for the current deterministic issues (dry-run by default)."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        from daddykaido.qa.fix.planner import plan_fixes_for_issues
        from daddykaido.qa.fix.guard import filter_fixes_with_guards
        from daddykaido.qa.inspect.report import run_deterministic_inspection
        from daddykaido.render.caps import detect_render_capabilities
        from daddykaido.render.plan import build_render_plan
        report, _, _ = run_deterministic_inspection(proj, config=rt.config)
        caps = detect_render_capabilities()
        plan = build_render_plan(proj, rt.config, caps, draft=True)
        locks = LockSet.model_validate(proj.export.get("qa_locks", {}) or {})
        tracker = QABudgetTracker.from_qa_config(rt.config.qa)
        proposed, rejected = plan_fixes_for_issues(report.issues, proj, plan, locks, config=rt.config, budget=tracker)
        allowed, guard_rejected = filter_fixes_with_guards(proposed, proj, plan, locks, rt.config.qa, tracker)
        if save and allowed:
            from daddykaido.qa.fix.executor import execute_fix_actions
            from daddykaido.project.io import save_project
            applied, failed, dirty = execute_fix_actions(allowed, proj, config=rt.config)
            save_project(proj, project_path)
            payload = {"ok": True, "applied": len(applied), "failed": failed, "dirty_shots": sorted(dirty)}
            emit_output(payload, as_json, f"Applied {len(applied)} fix(es), dirty={sorted(dirty)}")
        else:
            emit_output({"ok": True, "proposed": [p.model_dump(mode="json") for p in proposed], "allowed": [a.model_dump(mode="json") for a in allowed], "rejected": rejected + guard_rejected}, as_json, f"Proposed {len(proposed)} -> allowed {len(allowed)} fix(es) (dry-run)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("loop")
def qa_loop(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    vision: str = typer.Option("auto", "--vision", help="Vision mode: auto|off|local."),
    max_iters: int | None = typer.Option(None, "--max-iters", help="Override max iterations."),
    target_score: float | None = typer.Option(None, "--target-score", help="Override target VideoScore."),
    as_json: bool = JsonOpt,
) -> None:
    """Run the budgeted non-regressing auto-re-edit loop (writes qa_journal.md + qa_summary.json)."""
    try:
        rt = RuntimeBundle()
        if max_iters is not None:
            rt.config.qa.max_iters = max_iters
        if target_score is not None:
            rt.config.qa.target_score = target_score
        proj = load_project(project_path)
        from daddykaido.qa.loop import run_qa_loop
        res = run_qa_loop(proj, config=rt.config, vision_mode=vision)
        from daddykaido.project.io import save_project
        try:
            save_project(proj, project_path)
        except Exception:
            pass
        emit_output({"ok": True, "stop_reason": res.stop_reason, "initial_score": res.initial_score.model_dump(mode="json"), "final_score": res.final_score.model_dump(mode="json"), "iterations": res.iterations}, as_json, f"QA loop done: {res.iterations} iter(s) {res.initial_score.total:.1f}->{res.final_score.total:.1f} ({res.stop_reason})")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("diff")
def qa_diff(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    v1: str = typer.Option(..., "--v1", help="First snapshot version (e.g. v1)."),
    v2: str = typer.Option(..., "--v2", help="Second snapshot version (e.g. v2)."),
    as_json: bool = JsonOpt,
) -> None:
    """Diff two QA snapshots."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        from daddykaido.qa.versions import SnapshotStore
        from daddykaido.storage.db import StorageDB
        sdir = rt.config.ensure_workspace() / "qa" / proj.id / "snapshots"
        store = SnapshotStore(sdir, db=StorageDB(rt.config.resolved_sqlite_path()), config=rt.config)
        diff = store.diff(v1, v2)
        emit_output({"ok": True, "diff": diff.model_dump(mode="json")}, as_json, "\n".join(diff.summary_lines) or "No diff summary.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("rollback")
def qa_rollback(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    version: str = typer.Argument(..., help="Snapshot version to restore (e.g. v1)."),
    as_json: bool = JsonOpt,
) -> None:
    """Restore the project to a previous QA snapshot."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        from daddykaido.qa.versions import SnapshotStore
        from daddykaido.storage.db import StorageDB
        from daddykaido.project.io import save_project
        sdir = rt.config.ensure_workspace() / "qa" / proj.id / "snapshots"
        store = SnapshotStore(sdir, db=StorageDB(rt.config.resolved_sqlite_path()), config=rt.config)
        meta = store.restore(proj, version)
        save_project(proj, project_path)
        emit_output({"ok": True, "restored_version": meta.version}, as_json, f"Restored to {meta.version} ({meta.label})")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("lock")
def qa_lock(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    shot_id: str = typer.Argument(..., help="Shot ID to lock."),
    as_json: bool = JsonOpt,
) -> None:
    """Lock a shot against QA auto-edits."""
    try:
        rt = RuntimeBundle(); _ = rt
        proj = load_project(project_path)
        locks = LockSet.model_validate(proj.export.get("qa_locks", {}) or {})
        locks.locked_shots.add(shot_id)
        proj.export["qa_locks"] = locks.model_dump(mode="json")
        from daddykaido.project.io import save_project
        save_project(proj, project_path)
        emit_output({"ok": True, "locked_shots": sorted(locks.locked_shots)}, as_json, f"Locked {shot_id}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("unlock")
def qa_unlock(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    shot_id: str = typer.Argument(..., help="Shot ID to unlock."),
    as_json: bool = JsonOpt,
) -> None:
    """Unlock a shot for QA auto-edits."""
    try:
        rt = RuntimeBundle(); _ = rt
        proj = load_project(project_path)
        locks = LockSet.model_validate(proj.export.get("qa_locks", {}) or {})
        locks.locked_shots.discard(shot_id)
        proj.export["qa_locks"] = locks.model_dump(mode="json")
        from daddykaido.project.io import save_project
        save_project(proj, project_path)
        emit_output({"ok": True, "locked_shots": sorted(locks.locked_shots)}, as_json, f"Unlocked {shot_id}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@qa_app.command("calibrate")
def qa_calibrate(
    iterations: int = typer.Option(1, "--iterations", help="Calibration repetitions per case."),
    as_json: bool = JsonOpt,
) -> None:
    """Run the 6-frame synthetic vision calibration benchmark (FFmpeg lavfi, no network)."""
    try:
        rt = RuntimeBundle()
        _iters = iterations
        from daddykaido.qa.vision.calibrate import run_vision_calibration
        # Use lazy Baddy if present
        baddy = None
        try:
            from daddykaido.llm.vault import KeyVault
            from daddykaido.llm.baddy import BaddyEngine
            baddy = BaddyEngine(rt.config, KeyVault(secrets_path=rt.config.secrets_file))
        except Exception:
            pass
        results = run_vision_calibration(rt.config, baddy=baddy)
        passed = sum(1 for r in results if r.passed)
        emit_output({"ok": True, "total": len(results), "passed": passed, "results": [r.model_dump(mode="json") for r in results]}, as_json, f"Calibration: {passed}/{len(results)} passed (deterministic-only baseline)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


