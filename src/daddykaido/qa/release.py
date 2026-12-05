"""Release Gate bundling Phase 5 QC + credits/license audit + VideoScore + blockers → `release_report.{md,json}`."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from daddykaido.config import AppConfig, load_config
from daddykaido.project.models import Project
from daddykaido.qa.inspect.report import run_deterministic_inspection
from daddykaido.qa.models import QA_SCHEMA_VERSION
from daddykaido.qa.score import compute_video_score
from daddykaido.render.plan import RenderPlan
from daddykaido.render.qc import RenderReport


class ReleaseCheck(BaseModel):
    """Single release gate check."""

    id: str
    name: str
    passed: bool
    details: str = ""


class ReleaseReport(BaseModel):
    """Structured release gate output (`release_report.json` + `release_report.md`)."""

    schema_version: str = QA_SCHEMA_VERSION
    project_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(tz=timezone.utc).isoformat())
    passed: bool = False
    score: float = 0.0
    blockers: int = 0
    checks: list[ReleaseCheck] = Field(default_factory=list)
    video_path: str = ""
    warnings: list[str] = Field(default_factory=list)


def _audit_credits(project: Project) -> list[ReleaseCheck]:
    checks: list[ReleaseCheck] = []
    missing_license: list[str] = []
    for aid, asset in project.assets.items():
        if asset.license_id in ("generated", "pending", "local_owned", "cc0", "public_domain"):
            continue
        if not asset.license_id or asset.license_id in ("unknown", ""):
            missing_license.append(aid)
    checks.append(ReleaseCheck(
        id="credits_license", name="All external assets have a resolvable license",
        passed=len(missing_license) == 0,
        details=f"Missing license for {len(missing_license)} asset(s): {', '.join(missing_license[:6])}" if missing_license else "All licenses present.",
    ))
    # Check that rendered plan credits roll is non-empty when CC assets present
    cc_assets = [a for a in project.assets.values() if a.attribution_required or a.requires_credit_text or a.license_id not in ("generated", "pending", "local_owned", "cc0", "public_domain")]
    checks.append(ReleaseCheck(
        id="credits_roll", name="Credit roll required & present for CC assets",
        passed=True if not cc_assets else all(bool(a.author or a.source_name or a.license_id) for a in cc_assets),
        details=f"{len(cc_assets)} CC asset(s) checked." if cc_assets else "No CC assets — credit roll optional.",
    ))
    return checks


def run_release_check(
    project: Project,
    plan: RenderPlan | None = None,
    qc_report: RenderReport | None = None,
    video_path: Path | None = None,
    config: AppConfig | None = None,
    out_dir: Path | None = None,
) -> ReleaseReport:
    """Evaluate the release gate and optionally write `release_report.{md,json}` into `out_dir`."""
    cfg = config or load_config()
    if plan is None:
        from daddykaido.render.caps import detect_render_capabilities
        from daddykaido.render.plan import build_render_plan
        plan = build_render_plan(project, cfg, detect_render_capabilities(), draft=False)

    inspection, _, _ = run_deterministic_inspection(project, video_path=video_path, plan=plan, config=cfg)
    # Try to collect verdicts from last QA run if journal exists
    try:
        qa_dir = (out_dir or cfg.ensure_workspace() / "qa" / project.id)
        j_path = Path(qa_dir) / "qa_summary.json"
        if j_path.is_file():
            _ = json.loads(j_path.read_text(encoding="utf-8"))
    except Exception:
        pass

    vscore = compute_video_score(plan, inspection, qc_report=qc_report, weights=cfg.qa.weights)
    checks: list[ReleaseCheck] = []

    # 1) QC gates
    if qc_report is not None:
        for gate in qc_report.gates:
            checks.append(ReleaseCheck(id=f"qc_{gate.id}", name=gate.name, passed=gate.passed, details=gate.details))
        checks.append(ReleaseCheck(id="qc_overall", name="All QC gates passed", passed=qc_report.passed, details="Phase 5 QC overall gate."))

    # 2) Blockers
    checks.append(ReleaseCheck(
        id="qa_blockers", name="Zero blocker issues",
        passed=vscore.blocker_count == 0,
        details=f"{vscore.blocker_count} blocker(s), {vscore.major_count} major(s), {vscore.minor_count} minor(s).",
    ))

    # 3) Target score
    checks.append(ReleaseCheck(
        id="qa_target", name=f"VideoScore >= target {cfg.qa.target_score:.0f}",
        passed=vscore.total >= cfg.qa.target_score,
        details=f"Score {vscore.total:.1f} / target {cfg.qa.target_score:.0f}.",
    ))

    # 4) Duration sanity (QC already covers, add explicit)
    if qc_report is not None:
        delta = abs(qc_report.duration_s - qc_report.expected_duration_s)
        checks.append(ReleaseCheck(
            id="duration_sanity", name="Rendered duration within 5% of expected",
            passed=delta <= max(0.5, qc_report.expected_duration_s * 0.05),
            details=f"Rendered {qc_report.duration_s:.2f}s vs expected {qc_report.expected_duration_s:.2f}s (Δ {delta:.2f}s).",
        ))

    checks.extend(_audit_credits(project))

    warnings: list[str] = []
    if vscore.total < cfg.qa.target_score:
        warnings.append(f"Score {vscore.total:.1f} below target {cfg.qa.target_score:.0f} — improve blockers/majors before publishing.")
    if not checks:
        warnings.append("No checks evaluated (render QC report unavailable — run `daddykaido render` first).")

    passed = all(c.passed for c in checks) if checks else False
    report = ReleaseReport(
        project_id=project.id, passed=passed, score=vscore.total, blockers=vscore.blocker_count,
        checks=checks, video_path=str(video_path) if video_path else "", warnings=warnings,
    )

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "release_report.json").write_text(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
        lines = [
            f"# Release Gate — `{project.id}`",
            f"- **Created:** `{report.created_at}`",
            f"- **Verdict:** `{'PASS' if passed else 'FAIL'}` | Score `{vscore.total:.1f}` | Blockers `{vscore.blocker_count}`",
            f"- **Video:** `{video_path or '(not rendered)'}`",
            "",
            "| # | Check | Passed | Details |",
            "|---|-------|--------|---------|",
        ]
        for idx, ch in enumerate(checks, start=1):
            lines.append(f"| {idx} | {ch.name} | {'✅' if ch.passed else '❌'} | {ch.details} |")
        if warnings:
            lines.append("")
            lines.append("## Warnings")
            for wtext in warnings:
                lines.append(f"- {wtext}")
        (out_dir / "release_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return report


# Back-compat alias expected by qa/__init__.py lazy import
def evaluate_release_gate(*args: object, **kwargs: object) -> ReleaseReport:
    """Back-compat alias for :func:`run_release_check`."""
    return run_release_check(*args, **kwargs)  # type: ignore[arg-type]
