"""Save/load Phase-3 artifacts (blueprint.json, style_bible.json, shot_plan.json, shot_plan.md) & end-to-end orchestrator."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

from daddykaido.brain.budget import BudgetEstimateModel, CallBudgetTracker, estimate_brain_budget
from daddykaido.brain.llm_call import AskEngineProtocol, BrainLLMCaller
from daddykaido.brain.models import Shot, ShotPlan, ShotQueries, StoryBlueprint, VideoFormat, infer_produced_by
from daddykaido.brain.prompts import discover_prompts
from daddykaido.brain.repair import repair_shot_plan
from daddykaido.brain.score import compute_plan_stats_and_score
from daddykaido.brain.stages import (
    run_critic_stage,
    run_shots_stage,
    run_strategy_stage,
    run_understand_stage,
)
from daddykaido.brain.style import ExtendedStyleBible, build_style_bible, discover_style_presets
from daddykaido.brain.validate import validate_shot_plan
from daddykaido.config import AppConfig, load_config
from daddykaido.errors import ValidationError
from daddykaido.hear.models import VoiceAnalysis
from daddykaido.hear.report import format_analysis_markdown
from daddykaido.logging_setup import SecretRedactor
from daddykaido.skills.loader import discover_skills
from daddykaido.storage.cache import ContentCache, sha256_bytes
from daddykaido.storage.db import StorageDB


def format_shot_plan_markdown(
    plan: ShotPlan,
    blueprint: StoryBlueprint | None = None,
    style: ExtendedStyleBible | None = None,
) -> str:
    """Render a clean human- and AI-editable Markdown table of the ShotPlan."""
    lines: list[str] = [
        "# Daddy Kaido — Shot Plan (`shot_plan.md`)",
        f"- **Format:** `{plan.format}` | **Style Preset:** `{plan.style_preset}` | **Plan Score:** `{plan.plan_score:.2f} / 100`",
        (
            f"- **Coverage:** `{plan.coverage_stats.covered_duration:.2f}s / {plan.coverage_stats.voiceover_duration:.2f}s` "
            f"(`{plan.coverage_stats.coverage_ratio * 100:.1f}%`, cut-aligned `{plan.coverage_stats.cut_aligned_ratio * 100:.0f}%`)"
        ),
        (
            f"- **Variety:** `{plan.variety_stats.shot_count}` shots (avg `{plan.variety_stats.average_shot_duration:.2f}s`), "
            f"`{plan.variety_stats.unique_shot_types}` types, max streak `{plan.variety_stats.max_type_streak}`"
        ),
    ]
    if blueprint is not None:
        lines.append(f"- **Logline:** {blueprint.logline}")
    if style is not None:
        lines.append(f"- **Palette & Motion:** `{', '.join(style.palette)}` | `{style.motion_style}` (`{style.motion_intensity}`)")

    lines.extend(
        [
            "",
            "| Shot | Time (s) | Dur | Type (`produced_by`) | Motion | Narration | Visual Intent | Primary & Alternate Queries |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for sh in plan.shots:
        narr = sh.narration_text.replace("|", "/").replace("\n", " ")[:68]
        intent = sh.visual_intent.replace("|", "/").replace("\n", " ")[:62]
        alts = ", ".join(sh.queries.alternates[:2]).replace("|", "/")
        q_cell = f"**{sh.queries.primary}** _(alts: {alts})_"
        lines.append(
            f"| `{sh.id}` | `{sh.start:.2f}–{sh.end:.2f}` | `{sh.duration:.2f}s` | "
            f"`{sh.shot_type}` (`{sh.produced_by}`) | `{sh.camera_motion}` | {narr} | {intent} | {q_cell} |"
        )

    bd = plan.score_breakdown
    lines.extend(
        [
            "",
            "## Score Breakdown",
            (
                f"- Coverage: `{bd.coverage}/20` | Timing: `{bd.timing}/15` | Cut Alignment: `{bd.cut_alignment}/15` | "
                f"Variety: `{bd.variety}/15` | Queries: `{bd.query_quality}/15` | Hook: `{bd.hook}/10` | Fallbacks: `{bd.fallback_readiness}/10`"
            ),
        ]
    )
    if plan.warnings:
        lines.append("\n## Warnings & Notes")
        for w in plan.warnings[:12]:
            lines.append(f"- {w}")
    return "\n".join(lines) + "\n"


def save_brain_artifacts(
    out_dir: Path | str,
    blueprint: StoryBlueprint,
    style: ExtendedStyleBible,
    plan: ShotPlan,
) -> dict[str, Path]:
    """Write blueprint.json, style_bible.json, shot_plan.json, and shot_plan.md atomically to `out_dir`."""
    dest = Path(out_dir).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)

    bp_path = dest / "blueprint.json"
    st_path = dest / "style_bible.json"
    sp_path = dest / "shot_plan.json"
    md_path = dest / "shot_plan.md"

    bp_path.write_text(json.dumps(blueprint.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    st_path.write_text(json.dumps(style.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    sp_path.write_text(json.dumps(plan.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(format_shot_plan_markdown(plan, blueprint=blueprint, style=style), encoding="utf-8")
    return {"blueprint": bp_path, "style_bible": st_path, "shot_plan": sp_path, "shot_plan_md": md_path}


_MD_ROW_RE = re.compile(r"^\|(?P<cells>.+)\|\s*$")
_PRIMARY_Q_RE = re.compile(r"\*\*(?P<primary>[^*]+)\*\*")


def _parse_shot_plan_markdown(md_file: Path) -> ShotPlan:
    """Parse an edited `shot_plan.md` table (optionally merging richer metadata from sibling `shot_plan.json`)."""
    text = md_file.read_text(encoding="utf-8")
    sibling_json = md_file.parent / "shot_plan.json"
    base = ShotPlan.model_validate_json(sibling_json.read_text(encoding="utf-8")) if sibling_json.is_file() else ShotPlan()
    by_id = {s.id: s for s in base.shots}

    fmt_m = re.search(r"\*\*Format:\*\*\s*`(short|long)`", text)
    preset_m = re.search(r"\*\*Style Preset:\*\*\s*`([^`]+)`", text)
    parsed_shots: list[Shot] = []
    for line in text.splitlines():
        m = _MD_ROW_RE.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group("cells").split("|")]
        if len(cells) < 8 or cells[0].lower() in ("shot", ":---") or cells[0].startswith(":---"):
            continue
        sid = cells[0].strip("` ")
        t_parts = re.split(r"[–\-]", cells[1].strip("` "))
        start_s, end_s = float(t_parts[0]), float(t_parts[1])
        type_token = cells[3].split("(")[0].strip("` ")
        motion_token = cells[4].strip("` ")
        narr, intent = cells[5].strip(), cells[6].strip()
        qm = _PRIMARY_Q_RE.search(cells[7])
        primary_q = qm.group("primary").strip() if qm else cells[7].strip()
        if sid in by_id:
            prev = by_id[sid]
            q_obj = prev.queries.model_copy(update={"primary": primary_q})
            parsed_shots.append(
                prev.model_copy(
                    update={
                        "start": start_s,
                        "end": end_s,
                        "duration": round(end_s - start_s, 4),
                        "shot_type": type_token,
                        "produced_by": infer_produced_by(type_token),  # type: ignore[arg-type]
                        "camera_motion": motion_token,
                        "narration_text": narr,
                        "visual_intent": intent,
                        "queries": q_obj,
                    }
                )
            )
        else:
            parsed_shots.append(
                Shot(
                    id=sid,
                    start=start_s,
                    end=end_s,
                    duration=round(end_s - start_s, 4),
                    narration_text=narr,
                    visual_intent=intent,
                    shot_type=type_token,  # type: ignore[arg-type]
                    camera_motion=motion_token,  # type: ignore[arg-type]
                    queries=ShotQueries(primary=primary_q),
                )
            )
    plan = base.model_copy(
        update={
            "format": fmt_m.group(1) if fmt_m else base.format,
            "style_preset": preset_m.group(1) if preset_m else base.style_preset,
            "shots": parsed_shots,
        }
    )
    return compute_plan_stats_and_score(plan)


def load_shot_plan(path: Path | str) -> ShotPlan:
    """Load and validate a `shot_plan.json` or edited `shot_plan.md` file."""
    file_path = Path(path).expanduser().resolve()
    try:
        if file_path.suffix.lower() == ".md":
            return _parse_shot_plan_markdown(file_path)
        return ShotPlan.model_validate_json(file_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError(f"Invalid ShotPlan file '{file_path}': {exc}", fix_hint="Re-run 'daddykaido brain plan'.") from exc


def load_story_blueprint(path: Path | str) -> StoryBlueprint:
    """Load and validate a StoryBlueprint JSON file."""
    file_path = Path(path).expanduser().resolve()
    return StoryBlueprint.model_validate_json(file_path.read_text(encoding="utf-8"))


def load_style_bible_json(path: Path | str) -> ExtendedStyleBible:
    """Load and validate a style_bible.json file."""
    file_path = Path(path).expanduser().resolve()
    return ExtendedStyleBible.model_validate_json(file_path.read_text(encoding="utf-8"))


def run_brain_pipeline(
    analysis: VoiceAnalysis,
    fmt: VideoFormat = "short",
    niche: str = "",
    user_brief: str = "",
    style_preset: str | None = None,
    offline: bool = False,
    max_calls: int | None = None,
    out_dir: Path | str | None = None,
    config: AppConfig | None = None,
    baddy: AskEngineProtocol | None = None,
    redactor: SecretRedactor | None = None,
    use_cache: bool = True,
    notice_cb: Callable[[str], None] | None = None,
) -> tuple[StoryBlueprint, ExtendedStyleBible, ShotPlan, BudgetEstimateModel]:
    """Execute the full Phase-3 'Dimaag' pipeline (Estimate -> Understand -> Style -> Strategy -> Shots -> Repair -> Score -> Critic)."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    analysis_md = format_analysis_markdown(analysis)
    source_hash = sha256_bytes(json.dumps(analysis.model_dump(mode="json"), sort_keys=True).encode("utf-8"))[:16]

    estimate = estimate_brain_budget(
        voiceover_duration_s=analysis.audio.duration,
        beat_count=len(analysis.beats),
        section_count=len(analysis.sections),
        analysis_md_chars=len(analysis_md),
        max_calls=max_calls,
        include_critic=not offline,
    )
    if notice_cb is not None:
        notice_cb(estimate.summary_line)

    target_out = Path(out_dir).expanduser().resolve() if out_dir else (ws.output / f"brain_{source_hash}")
    debug_dir = target_out / "_llm_debug"
    cache = ContentCache(ws.cache, db=StorageDB(cfg.resolved_sqlite_path())) if use_cache else None
    tracker = CallBudgetTracker(max_calls=max_calls)
    skills = discover_skills(user_skills_dir=cfg.user_skills_dir)
    prompts = discover_prompts(user_dir=cfg.user_prompts_dir)
    presets = discover_style_presets(user_dir=cfg.user_styles_dir)

    caller = BrainLLMCaller(
        baddy=baddy,
        cache=cache,
        budget=tracker,
        debug_dir=debug_dir,
        redactor=redactor or SecretRedactor(),
        skills=skills,
        offline=(offline or baddy is None),
    )

    blueprint, u_warn = run_understand_stage(
        analysis, caller, prompts, analysis_md=analysis_md, niche_hint=niche, fmt=fmt, user_brief=user_brief
    )
    style = build_style_bible(
        presets, blueprint, explicit_preset=style_preset, user_brief=user_brief, llm_caller=caller, style_template=prompts.get("style_select_v1")
    )
    strategy, st_warn = run_strategy_stage(blueprint, style, caller, prompts, fmt=fmt)
    raw_shots, sh_warn = run_shots_stage(analysis, blueprint, style, strategy, caller, prompts, fmt=fmt)

    draft_plan = ShotPlan(
        source_analysis_hash=source_hash,
        format=fmt,
        style_preset=style.preset_name,
        shots=raw_shots,
        warnings=[*u_warn, *st_warn, *sh_warn],
    )
    repaired_plan, _ = repair_shot_plan(draft_plan, analysis=analysis)
    scored_plan = compute_plan_stats_and_score(repaired_plan, analysis=analysis)

    final_plan, critic_notes = run_critic_stage(scored_plan, blueprint, caller, prompts, analysis=analysis)
    final_plan.warnings.extend(critic_notes)

    val_issues = validate_shot_plan(final_plan, analysis=analysis)
    for iss in val_issues:
        if iss.severity == "error":
            final_plan.warnings.append(f"[{iss.code}] {iss.message}")

    save_brain_artifacts(target_out, blueprint, style, final_plan)
    return blueprint, style, final_plan, estimate
