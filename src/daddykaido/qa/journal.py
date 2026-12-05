"""QA Journal writer producing `qa_journal.md` + `qa_summary.json` audit artifacts."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from daddykaido.qa.models import FixAction, Issue, QA_SCHEMA_VERSION, VideoScore
from daddykaido.qa.versions import SnapshotMeta


class QAJournalEntry(BaseModel):
    """Single iteration line in the QA journal."""

    index: int = Field(ge=0)
    snapshot_version: str = ""
    score_before: float = 0.0
    score_after: float = 0.0
    best_score: float = 0.0
    delta: float = 0.0
    blockers: int = 0
    majors: int = 0
    dirty_shots: list[str] = Field(default_factory=list)
    fixes_applied: list[FixAction] = Field(default_factory=list)
    fixes_rejected: list[dict[str, object]] = Field(default_factory=list)
    rolled_back: bool = False
    rollback_reason: str = ""
    calls_used: int = 0
    duration_s: float = 0.0


class QAJournal(BaseModel):
    """Full QA run journal persisted as Markdown + JSON."""

    schema_version: str = QA_SCHEMA_VERSION
    project_id: str
    started_at: str = Field(default_factory=lambda: datetime.now(tz=timezone.utc).isoformat())
    finished_at: str = ""
    initial_score: float = 0.0
    final_score: float = 0.0
    stop_reason: str = ""
    snapshots: list[SnapshotMeta] = Field(default_factory=list)
    entries: list[QAJournalEntry] = Field(default_factory=list)
    budget_calls_used: int = 0
    budget_images_used: int = 0
    elapsed_minutes: float = 0.0
    issues_closed: int = 0


def _fmt_fixes(fixes: list[FixAction]) -> str:
    if not fixes:
        return "_none_"
    return ", ".join(f"`{fx.action}`:{fx.target}" for fx in fixes)


def format_journal_markdown(journal: QAJournal) -> str:
    """Render `QAJournal` as human-readable Markdown with an iteration table."""
    lines = [
        f"# QA Journal — `{journal.project_id}`",
        "",
        f"- **Started:** `{journal.started_at}` | **Finished:** `{journal.finished_at or 'in-progress'}`",
        f"- **Initial → Final Score:** `{journal.initial_score:.1f} → {journal.final_score:.1f}` (Δ {journal.final_score - journal.initial_score:+.1f})",
        f"- **Stop Reason:** `{journal.stop_reason or 'running'}`",
        f"- **Budget Used:** `{journal.budget_calls_used}` calls, `{journal.budget_images_used}` images, `{journal.elapsed_minutes:.1f}m` elapsed",
        f"- **Snapshots:** {', '.join(s.version for s in journal.snapshots) or '_none_'}",
        "",
        "| Iter | Snapshot | Before → After | Δ | Blockers | Fixes | Dirty Shots | Rolled Back |",
        "|-----:|----------|----------------|---|---------:|-------|-------------|-------------|",
    ]
    for e in journal.entries:
        rb = "YES" if e.rolled_back else "—"
        drt = ", ".join(e.dirty_shots) if e.dirty_shots else "—"
        lines.append(
            f"| {e.index} | {e.snapshot_version} | {e.score_before:.1f} → {e.score_after:.1f} | {e.delta:+.1f} | {e.blockers} | {_fmt_fixes(e.fixes_applied)} | {drt} | {rb} |"
        )
    lines.append("")
    for e in journal.entries:
        if e.fixes_rejected:
            lines.append(f"- **Iter {e.index} rejected:** {len(e.fixes_rejected)} fix(es) blocked by guard/validation.")
        if e.rollback_reason:
            lines.append(f"- **Iter {e.index} rollback:** {e.rollback_reason}")
    lines.append("")
    return "\n".join(lines)


def write_qa_journal(journal: QAJournal, out_dir: Path) -> tuple[Path, Path]:
    """Write `qa_journal.md` and `qa_summary.json` into `out_dir`, returning both paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    md_p = out_dir / "qa_journal.md"
    js_p = out_dir / "qa_summary.json"
    md_p.write_text(format_journal_markdown(journal), encoding="utf-8")
    js_p.write_text(json.dumps(journal.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return md_p, js_p


def write_qa_summary_json(
    journal: QAJournal,
    final_score: VideoScore,
    final_issues: list[Issue],
    out_dir: Path,
) -> Path:
    """Write the compact `qa_summary.json` snapshot consumed by the release gate and CLI --json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": QA_SCHEMA_VERSION,
        "project_id": journal.project_id,
        "started_at": journal.started_at,
        "finished_at": journal.finished_at or datetime.now(tz=timezone.utc).isoformat(),
        "initial_score": journal.initial_score,
        "final_score": journal.final_score,
        "final_breakdown": final_score.model_dump(mode="json"),
        "remaining_issues": [i.model_dump(mode="json") for i in final_issues],
        "stop_reason": journal.stop_reason,
        "snapshots": [s.model_dump(mode="json") for s in journal.snapshots],
        "entries": [e.model_dump(mode="json") for e in journal.entries],
        "budget": {"calls_used": journal.budget_calls_used, "images_used": journal.budget_images_used, "elapsed_minutes": journal.elapsed_minutes},
    }
    p = out_dir / "qa_summary.json"
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return p
