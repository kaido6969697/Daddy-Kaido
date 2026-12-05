"""Typer CLI commands for Phase 3 'Dimaag' (Brain), Style presets/DNA, and Prompt templates."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

import typer

from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import ShotPlan, StoryBlueprint
from daddykaido.brain.plan_io import (
    format_shot_plan_markdown,
    load_shot_plan,
    load_story_blueprint,
    run_brain_pipeline,
)
from daddykaido.brain.prompts import discover_prompts, render_prompt
from daddykaido.brain.score import compute_plan_stats_and_score
from daddykaido.brain.stages.critic import run_critic_stage
from daddykaido.brain.style import discover_style_presets, learn_style_from_reference
from daddykaido.brain.validate import validate_shot_plan
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.commands import CommandRegistry
from daddykaido.errors import ValidationError
from daddykaido.hear.align import align_script_to_asr
from daddykaido.hear.report import load_voice_analysis
from daddykaido.llm.baddy import BaddyEngine
from daddykaido.llm.hub import count_configured_providers
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Project

brain_app = typer.Typer(help="Phase 3 'Dimaag' (Brain): story blueprint, style bible, shot planning, critic, and scoring.")
style_app = typer.Typer(help="Inspect built-in/user style presets or learn Reference DNA from a video.")
prompts_app = typer.Typer(help="Inspect and test versioned Markdown prompt templates.")


def _make_baddy_if_available(rt: RuntimeBundle, offline: bool) -> BaddyEngine | None:
    if offline or count_configured_providers(rt.registry, rt.vault, rt.config) == 0:
        return None
    return BaddyEngine(config=rt.config, registry=rt.registry, vault=rt.vault, logger=rt.logger)


@brain_app.command("plan")
def brain_plan(
    analysis_path: Path = typer.Argument(..., help="Path to Phase-2 voice_analysis.json."),
    script_file: Optional[Path] = typer.Option(None, "--script", help="Optional script file to enrich context."),
    brief: str = typer.Option("", "--brief", help="Creative brief or direction note."),
    niche: str = typer.Option("", "--niche", help="Content niche (finance, history, tech, science, mystery, etc.)."),
    fmt: Literal["short", "long"] = typer.Option("short", "--format", help="Target video format ('short' or 'long')."),
    style_preset: Optional[str] = typer.Option(None, "--style", help="Explicit style preset ID."),
    offline: bool = typer.Option(False, "--offline", help="Run 100% deterministic no-LLM planner."),
    max_calls: Optional[int] = typer.Option(None, "--max-calls", help="Hard cap on LLM calls."),
    project_path: Optional[Path] = typer.Option(None, "--project", help="Project JSON to populate via apply_shot_plan."),
    out_dir: Optional[Path] = typer.Option(None, "--out", help="Output folder for blueprint, style_bible, shot_plan."),
    as_json: bool = JsonOpt,
) -> None:
    """Build StoryBlueprint, StyleBible, and ShotPlan from voice_analysis.json."""
    try:
        rt = RuntimeBundle()
        va = load_voice_analysis(analysis_path)
        if script_file is not None:
            s_text = Path(script_file).expanduser().read_text(encoding="utf-8")
            if not va.alignment.used_script and s_text.strip():
                va.words, va.alignment, _ = align_script_to_asr(s_text, va.words, audio_duration=va.audio.duration)

        target_out = Path(out_dir).expanduser().resolve() if out_dir else (rt.workspace.output / f"brain_{analysis_path.stem}")
        baddy = _make_baddy_if_available(rt, offline=offline)
        notice_fn = (lambda msg: rt.console.print(f"[cyan]{msg}[/cyan]")) if not as_json else None

        blueprint, style, plan, est = run_brain_pipeline(
            va,
            fmt=fmt,
            niche=niche,
            user_brief=brief,
            style_preset=style_preset,
            offline=offline,
            max_calls=max_calls,
            out_dir=target_out,
            config=rt.config,
            baddy=baddy,
            redactor=rt.redactor,
            notice_cb=notice_fn,
        )

        proj_res = None
        if project_path is not None:
            p_file = Path(project_path).expanduser().resolve()
            proj = load_project(p_file) if p_file.is_file() else Project(name=analysis_path.stem)
            cmd = CommandRegistry().create(
                "apply_shot_plan",
                proj,
                shot_plan_path=str(target_out / "shot_plan.json"),
                blueprint_path=str(target_out / "blueprint.json"),
                style_bible_path=str(target_out / "style_bible.json"),
                analysis_path=str(Path(analysis_path).expanduser().resolve()),
            )
            proj_res = cmd.execute()
            save_project(proj, p_file)

        payload = {
            "ok": True,
            "out_dir": str(target_out),
            "blueprint_path": str(target_out / "blueprint.json"),
            "style_bible_path": str(target_out / "style_bible.json"),
            "shot_plan_path": str(target_out / "shot_plan.json"),
            "shot_plan_md_path": str(target_out / "shot_plan.md"),
            "plan_score": plan.plan_score,
            "score_breakdown": plan.score_breakdown.model_dump(mode="json"),
            "shot_count": len(plan.shots),
            "style_preset": style.preset_name,
            "budget_estimate": est.model_dump(mode="json"),
            "project_apply": proj_res,
            "warnings": plan.warnings,
        }
        human = (
            f"[green]Brain ('Dimaag') Plan Ready[/green] -> {target_out}\n"
            f"  Logline: {blueprint.logline}\n"
            f"  Style: {style.preset_name} | Shots: {len(plan.shots)} | Plan Score: {plan.plan_score:.2f}/100"
        )
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@brain_app.command("review")
def brain_review(
    plan_path: Path = typer.Argument(..., help="Path to shot_plan.json."),
    analysis_path: Optional[Path] = typer.Option(None, "--analysis", help="Optional voice_analysis.json."),
    offline: bool = typer.Option(False, "--offline", help="Run deterministic validator only without Critic LLM."),
    as_json: bool = JsonOpt,
) -> None:
    """Run deterministic validation + senior-editor Critic review on an existing ShotPlan."""
    try:
        rt = RuntimeBundle()
        plan = load_shot_plan(plan_path)
        va = load_voice_analysis(analysis_path) if analysis_path else None
        issues = validate_shot_plan(plan, analysis=va)
        bp_cand = plan_path.parent / "blueprint.json"
        bp = load_story_blueprint(bp_cand) if bp_cand.is_file() else StoryBlueprint(logline="ShotPlan review")

        baddy = _make_baddy_if_available(rt, offline=offline)
        caller = BrainLLMCaller(baddy=baddy, redactor=rt.redactor, offline=(offline or baddy is None))
        prompts = discover_prompts(user_dir=rt.config.user_prompts_dir)
        reviewed, notes = run_critic_stage(plan, bp, caller, prompts, analysis=va)
        payload = {
            "ok": True,
            "plan_score_before": plan.plan_score,
            "plan_score_after": reviewed.plan_score,
            "issues": [i.model_dump(mode="json") for i in issues],
            "critic_notes": notes,
        }
        emit_output(payload, as_json, f"Review Score: {plan.plan_score:.2f} -> {reviewed.plan_score:.2f} | Issues: {len(issues)}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@brain_app.command("score")
def brain_score(
    plan_path: Path = typer.Argument(..., help="Path to shot_plan.json."),
    analysis_path: Optional[Path] = typer.Option(None, "--analysis", help="Optional voice_analysis.json."),
    as_json: bool = JsonOpt,
) -> None:
    """Compute and display the 0-100 plan_score breakdown for a ShotPlan."""
    try:
        plan = load_shot_plan(plan_path)
        va = load_voice_analysis(analysis_path) if analysis_path else None
        scored = compute_plan_stats_and_score(plan, analysis=va)
        bd = scored.score_breakdown
        payload = {"ok": True, "plan_score": scored.plan_score, "breakdown": bd.model_dump(mode="json")}
        human = f"Plan Score: {scored.plan_score:.2f}/100 (cov={bd.coverage}, time={bd.timing}, cuts={bd.cut_alignment}, var={bd.variety}, q={bd.query_quality}, hook={bd.hook}, fb={bd.fallback_readiness})"
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@brain_app.command("explain")
def brain_explain(
    shot_id: str = typer.Argument(..., help="Shot ID to inspect (e.g. shot_001)."),
    plan_path: Path = typer.Option(Path("shot_plan.json"), "--plan", help="Path to shot_plan.json."),
    as_json: bool = JsonOpt,
) -> None:
    """Explain rationale, queries, camera motion, producer, and fallback chain for one Shot."""
    try:
        plan = load_shot_plan(plan_path)
        shot = next((s for s in plan.shots if s.id == shot_id), None)
        if shot is None:
            raise ValidationError(f"Shot '{shot_id}' not found in '{plan_path}'.", fix_hint=f"Available: {', '.join(s.id for s in plan.shots[:10])}")
        human = (
            f"[{shot.id}] {shot.start:.2f}s–{shot.end:.2f}s ({shot.duration:.2f}s) | {shot.shot_type} ({shot.produced_by})\n"
            f"  Narration: {shot.narration_text}\n  Intent: {shot.visual_intent}\n"
            f"  Primary Query: {shot.queries.primary} | Alts: {shot.queries.alternates}\n"
            f"  Motion: {shot.camera_motion} | Rationale: {shot.rationale}"
        )
        emit_output({"ok": True, "shot": shot.model_dump(mode="json")}, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@style_app.command("list")
def style_list(as_json: bool = JsonOpt) -> None:
    """List all built-in and user style presets."""
    try:
        rt = RuntimeBundle()
        presets = discover_style_presets(user_dir=rt.config.user_styles_dir)
        rows = [{"name": k, "grade": v.grade, "motion_intensity": v.motion_intensity, "palette": v.palette, "description": v.description} for k, v in sorted(presets.items())]
        human = "\n".join(f"- {r['name']}: {r['description']} (palette={','.join(r['palette'][:3])})" for r in rows)
        emit_output({"ok": True, "count": len(rows), "presets": rows}, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@style_app.command("show")
def style_show(name: str = typer.Argument(..., help="Style preset name."), as_json: bool = JsonOpt) -> None:
    """Show full parameters of one style preset."""
    try:
        rt = RuntimeBundle()
        presets = discover_style_presets(user_dir=rt.config.user_styles_dir)
        if name not in presets:
            raise ValidationError(f"Unknown style preset '{name}'.", fix_hint=f"Available: {', '.join(sorted(presets))}")
        emit_output({"ok": True, "preset": presets[name].model_dump(mode="json")}, as_json)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@style_app.command("learn")
def style_learn(
    reference_video: Path = typer.Argument(..., help="Reference MP4/MOV video to extract pacing & color DNA from."),
    name: str = typer.Option("learned-reference", "--name", help="Preset name to save under user styles dir."),
    brief: str = typer.Option("", "--brief", help="Optional text note about the reference look."),
    threshold: float = typer.Option(0.3, "--threshold", help="FFmpeg scene-cut threshold (0.1..0.8)."),
    as_json: bool = JsonOpt,
) -> None:
    """Extract deterministic Reference DNA from a video and save as a reusable user style preset."""
    try:
        rt = RuntimeBundle()
        dna, bible, saved = learn_style_from_reference(
            reference_video, save_as=name, user_styles_dir=rt.config.user_styles_dir, description_hint=brief, scene_threshold=threshold
        )
        payload = {"ok": True, "saved_preset": str(saved), "dna": dna.model_dump(mode="json"), "style_bible": bible.model_dump(mode="json")}
        human = f"[green]Learned Style '{bible.preset_name}'[/green] -> {saved} ({dna.shot_count} shots, {dna.cuts_per_minute} cuts/min)"
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@prompts_app.command("list")
def prompts_list(as_json: bool = JsonOpt) -> None:
    """List all versioned Markdown prompt templates."""
    try:
        rt = RuntimeBundle()
        prompts = discover_prompts(user_dir=rt.config.user_prompts_dir)
        rows = [{"name": p.name, "version": p.version, "stage": p.stage, "output_schema": p.output_schema, "max_input_chars": p.max_input_chars} for p in prompts.values()]
        human = "\n".join(f"- {r['name']} (v{r['version']}, stage={r['stage']}, max_chars={r['max_input_chars']})" for r in rows)
        emit_output({"ok": True, "prompts": rows}, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@prompts_app.command("show")
def prompts_show(name: str = typer.Argument(..., help="Prompt template name."), as_json: bool = JsonOpt) -> None:
    """Display metadata and body of a prompt template."""
    try:
        rt = RuntimeBundle()
        prompts = discover_prompts(user_dir=rt.config.user_prompts_dir)
        if name not in prompts:
            raise ValidationError(f"Unknown prompt '{name}'.", fix_hint=f"Available: {', '.join(sorted(prompts))}")
        p = prompts[name]
        emit_output({"ok": True, "prompt": p.model_dump(mode="json")}, as_json, p.body)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@prompts_app.command("test")
def prompts_test(
    name: str = typer.Argument(..., help="Prompt template name to render with sample inputs."),
    niche: str = typer.Option("finance", "--niche", help="Sample niche for skill selection."),
    as_json: bool = JsonOpt,
) -> None:
    """Dry-render a prompt template with sample variables + injected skills and verify budget trimming."""
    try:
        rt = RuntimeBundle()
        prompts = discover_prompts(user_dir=rt.config.user_prompts_dir)
        if name not in prompts:
            raise ValidationError(f"Unknown prompt '{name}'.", fix_hint=f"Available: {', '.join(sorted(prompts))}")
        tmpl = prompts[name]
        sample_vars = {
            "analysis_md": "[0.0s-3.0s] Why 90% of savers lose purchasing power.", "niche": niche, "format": "short",
            "user_brief": "Punchy data-backed short", "batch_start": "0.000", "batch_end": "4.000",
            "orientation": "portrait", "is_first_batch": "true", "beats_json": '[{"beat_id":"b1","start":0.0,"end":4.0}]',
            "cut_candidates_json": '[{"time":1.8,"score":0.9}]', "shot_plan_compact": format_shot_plan_markdown(compute_plan_stats_and_score(ShotPlan())),
        }
        sys_m, usr_m = render_prompt(tmpl, sample_vars, niche=niche, user_skills_dir=rt.config.user_skills_dir)
        emit_output(
            {"ok": True, "name": tmpl.name, "version": tmpl.version, "system_chars": len(sys_m), "user_chars": len(usr_m), "rendered_user": usr_m},
            as_json,
            f"Rendered '{tmpl.name}' (v{tmpl.version}): system={len(sys_m)} chars, user={len(usr_m)} chars",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)
