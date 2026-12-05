"""Variants/Release/Feedback Typer apps split from `cli_qa.py` to keep modules <=300 lines."""

from __future__ import annotations

from pathlib import Path

import typer

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.project.io import load_project

variants_app = typer.Typer(help="Generate & rank A/B variants.")
release_app = typer.Typer(help="Evaluate the release gate.")
feedback_app = typer.Typer(help="Manage QA feedback & calibration.")


@variants_app.command("run")
def variants_run(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    axes: str = typer.Option("hook,pace", "--axes", help="Comma-separated axes: hook,pace,style,music"),
    as_json: bool = JsonOpt,
) -> None:
    """Plan, render & rank A/B variants."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        from daddykaido.qa.variants import plan_and_run_variants
        axis_list = [a.strip() for a in axes.split(",") if a.strip()]  # type: ignore[assignment]
        report = plan_and_run_variants(axis_list, proj, config=rt.config)
        emit_output({"ok": True, "report": report.model_dump(mode="json")}, as_json, f"Variants winner={report.winner.id if report.winner else 'none'} ranked {report.ranking}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@release_app.command("check")
def release_check(
    project_path: Path = typer.Argument(..., help="Project JSON path."),
    video: Path | None = typer.Option(None, "--video", help="Rendered MP4 path."),
    out_dir: Path | None = typer.Option(None, "--out", help="Directory for release_report.md/json."),
    as_json: bool = JsonOpt,
) -> None:
    """Evaluate the release gate and optionally write release_report.md/json."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        dest = out_dir or rt.config.ensure_workspace() / "release" / proj.id
        from daddykaido.qa.release import run_release_check
        report = run_release_check(proj, video_path=video, config=rt.config, out_dir=dest)
        emit_output({"ok": True, "passed": report.passed, "score": report.score, "report": report.model_dump(mode="json")}, as_json, f"Release gate: {'PASS' if report.passed else 'FAIL'} score={report.score:.1f} blockers={report.blockers}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@feedback_app.command("show")
def feedback_show(
    project_id: str = typer.Argument(..., help="Project ID."),
    as_json: bool = JsonOpt,
) -> None:
    """Show accumulated QA feedback for a project."""
    try:
        rt = RuntimeBundle()
        from daddykaido.storage.db import StorageDB
        from daddykaido.qa.feedback import QAFeedbackStore
        store = QAFeedbackStore(StorageDB(rt.config.resolved_sqlite_path()))
        with StorageDB(rt.config.resolved_sqlite_path()).connection() as conn:
            rows = conn.execute("SELECT * FROM qa_feedback WHERE project_id = ? ORDER BY created_ts DESC LIMIT 50", (project_id,)).fetchall()
        _ = store
        emit_output({"ok": True, "entries": [dict(r) for r in rows]}, as_json, f"Feedback: {len(rows)} entries for {project_id}")
    except Exception as exc:
        handle_cli_error(exc, as_json)
