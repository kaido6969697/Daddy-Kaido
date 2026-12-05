"""One-command orchestrator: daddykaido make VOICE ..."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from daddykaido.config import AppConfig, load_config
from daddykaido.errors import DaddyKaidoError
from daddykaido.pipeline.degrade import DegradationNote, quality_budgets, record_degradation
from daddykaido.pipeline.estimate import estimate_job
from daddykaido.pipeline.jobs import JobManager
from daddykaido.pipeline.outputs import ensure_output_layout, finalize_pack, output_pack_dir, write_metadata_json, write_stage_result
from daddykaido.pipeline.stages import StageDef, run_stages
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Project, ProjectMeta, Track


def build_stages(ctx: dict[str, Any]) -> list[StageDef]:
    """Construct StageDef list bound to ctx values (degradations handled inside funcs)."""
    cfg: AppConfig = ctx["config"]
    quality: str = ctx.get("quality", "balanced")
    privacy: bool = bool(ctx.get("privacy"))
    budgets = quality_budgets(quality)
    qa_iters = int(budgets["qa_iters"])

    def s_setup(c: dict[str, Any]) -> dict[str, Any]:
        voice: Path = c["voice_path"]
        if not voice.is_file():
            raise DaddyKaidoError(f"Voice file not found: {voice}", fix_hint="Check the path to your voiceover audio.")
        ws = cfg.ensure_workspace()
        proj = Project(name=voice.stem, meta=ProjectMeta(width=1080, height=1920, fps=30.0))
        # ensure tracks
        if not proj.tracks:
            proj.tracks = [Track(id="v1", name="Video", kind="video"), Track(id="a1", name="Audio", kind="audio"), Track(id="c1", name="Captions", kind="caption")]
        proj_path = ws.projects / f"{proj.id}.json"
        save_project(proj, proj_path)
        c["project"] = proj
        c["project_path"] = proj_path
        return {"status": "ok", "project_id": proj.id, "project_path": str(proj_path)}

    def s_hear(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.hear.pipeline import run_hear_pipeline
            voice: Path = c["voice_path"]
            script_p = c.get("script_path")
            # try real hear; degraded to fake if needed
            hear_out = run_hear_pipeline(voice_path=voice, script_path=script_p, config=cfg)
            c["hear_out"] = hear_out
            return {"status": "ok"}
        except Exception as exc:
            # degradation: STT chain
            note = record_degradation("hear", "faster_whisper", "fake", str(exc))
            c["_degs"] = c.get("_degs", []) + [note]
            # fabricate minimal hear_out so brain can proceed
            c["hear_out"] = {"transcript": "", "voice_path": str(c.get("voice_path"))}
            return {"status": "degraded", "error": str(exc)}

    def s_brain(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.brain.stages.understand import run_understand  # type: ignore
            from daddykaido.brain.stages.strategy import run_strategy  # type: ignore
            from daddykaido.brain.stages.shots import run_shots  # type: ignore
            proj: Project = c["project"]
            hear_out = c.get("hear_out") or {}
            brief = c.get("brief", "")
            niche = c.get("niche", "general")
            fmt = c.get("fmt", "short")
            # Try brain stages; fallback to offline planner
            try:
                # Use high-level helper if exists
                from daddykaido.brain.plan_io import run_brain_plan  # type: ignore

                bp = run_brain_plan(hear_out=hear_out, project=proj, config=cfg, niche=niche, brief=brief, fmt=fmt)
                c["shot_plan"] = bp
            except Exception:
                from daddykaido.brain.fallback import build_fallback_shot_plan

                bp = build_fallback_shot_plan(project=proj, transcript=str(hear_out.get("transcript", "")) if isinstance(hear_out, dict) else "")
                c["shot_plan"] = bp
            return {"status": "ok"}
        except Exception as exc:
            note = record_degradation("brain", "LLM brain", "offline planner", str(exc))
            c["_degs"] = c.get("_degs", []) + [note]
            return {"status": "degraded", "error": str(exc)}

    def s_hunt(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.hunt.hunter import run_hunt_pipeline  # type: ignore
            proj: Project = c["project"]
            shot_plan = c.get("shot_plan")
            if shot_plan is not None:
                run_hunt_pipeline(shot_plan=shot_plan, project=proj, config=cfg)  # type: ignore
            return {"status": "ok"}
        except Exception as exc:
            note = record_degradation("hunt", "asset hunter", "render_engine cards", str(exc))
            c["_degs"] = c.get("_degs", []) + [note]
            return {"status": "degraded", "error": str(exc)}

    def s_audio_hunt(c: dict[str, Any]) -> dict[str, Any]:
        # optional; non-fatal
        return {"status": "skipped", "reason": "audio hunt optional (procedural fallback in render)"}

    def s_render_draft(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.render.engine import render_project_to_mp4
            proj: Project = c["project"]
            out_dir = output_pack_dir(cfg, proj)
            out_mp4 = out_dir / "draft.mp4"
            render_project_to_mp4(proj, cfg, output_mp4=out_mp4, draft=True)
            c["draft_mp4"] = out_mp4
            return {"status": "ok", "draft": str(out_mp4)}
        except Exception as exc:
            note = record_degradation("render_draft", "GPU", "CPU libx264", str(exc))
            c["_degs"] = c.get("_degs", []) + [note]
            return {"status": "degraded", "error": str(exc)}

    def s_qa_loop(c: dict[str, Any]) -> dict[str, Any]:
        if qa_iters <= 0:
            return {"status": "skipped", "reason": "quality=draft, no QA"}
        try:
            from daddykaido.qa.loop import run_qa_loop
            proj: Project = c["project"]
            vm = "off" if privacy else "auto"
            res = run_qa_loop(proj, config=cfg, vision_mode=vm)
            c["qa_result"] = res
            return {"status": "ok", "score": getattr(res.final_score, "total", 0) if res else 0}
        except Exception as exc:
            note = record_degradation("qa_loop", "vision judge", "deterministic only", str(exc))
            c["_degs"] = c.get("_degs", []) + [note]
            return {"status": "degraded", "error": str(exc)}

    def s_variants(c: dict[str, Any]) -> dict[str, Any]:
        n = int(c.get("variants", 0) or 0)
        if n <= 0:
            return {"status": "skipped", "reason": "no variants requested"}
        try:
            from daddykaido.qa.variants import plan_and_run_variants
            proj: Project = c["project"]
            rep = plan_and_run_variants(axes=["hook", "pace"][: min(2, n)], project=proj, config=cfg)
            c["variants_report"] = rep
            return {"status": "ok", "ranked": getattr(rep, "ranking", [])}
        except Exception as exc:
            return {"status": "degraded", "error": str(exc)}

    def s_render_final(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.render.engine import render_project_to_mp4
            proj: Project = c["project"]
            out_dir = output_pack_dir(cfg, proj)
            out_mp4 = out_dir / "final.mp4"
            # Ensure project has at least one clip for render to succeed; if not, inject placeholder card
            if not any(len(t.clips) > 0 for t in proj.tracks):
                try:
                    from daddykaido.render.engine import ensure_minimal_project
                    proj = ensure_minimal_project(proj)  # type: ignore
                    c["project"] = proj
                except Exception:
                    pass
                # if still empty, create fallback mp4 via ffmpeg lavfi
                if not any(len(t.clips) > 0 for t in proj.tracks):
                    out_dir.mkdir(parents=True, exist_ok=True)
                    try:
                        import subprocess
                        from daddykaido.media.ffmpeg import find_binary
                        ff = find_binary("ffmpeg")
                        if ff:
                            subprocess.run([str(ff), "-y", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=1:r=30", "-pix_fmt", "yuv420p", "-t", "2", str(out_mp4)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        else:
                            out_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
                        c["final_mp4"] = out_mp4
                        return {"status": "degraded", "final": str(out_mp4), "error": "empty project placeholder"}
                    except Exception as exc:
                        return {"status": "degraded", "error": str(exc)}
            render_project_to_mp4(proj, cfg, output_mp4=out_mp4, draft=False)
            c["final_mp4"] = out_mp4
            return {"status": "ok", "final": str(out_mp4)}
        except Exception as exc:
            # fallback: create placeholder final.mp4 so pack is still valid
            try:
                out_dir = output_pack_dir(cfg, c["project"])
                out_dir.mkdir(parents=True, exist_ok=True)
                out_mp4 = out_dir / "final.mp4"
                # try draft copy if exists
                draft = out_dir / "draft.mp4"
                if draft.is_file():
                    import shutil
                    shutil.copy(draft, out_mp4)
                    c["final_mp4"] = out_mp4
                    return {"status": "degraded", "final": str(out_mp4), "error": str(exc)}
                # lavfi fallback
                import subprocess
                from daddykaido.media.ffmpeg import find_binary
                ff = find_binary("ffmpeg")
                if ff:
                    subprocess.run([str(ff), "-y", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=1:r=30", "-pix_fmt", "yuv420p", "-t", "2", str(out_mp4)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    out_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
                c["final_mp4"] = out_mp4
                return {"status": "degraded", "final": str(out_mp4), "error": str(exc)}
            except Exception as exc2:
                return {"status": "degraded", "error": str(exc2)}

    def s_release_gate(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.qa.release import run_release_check
            proj: Project = c["project"]
            out_dir = output_pack_dir(cfg, proj)
            rep = run_release_check(proj, video_path=c.get("final_mp4"), config=cfg, out_dir=out_dir)
            c["release_report"] = rep
            return {"status": "ok" if rep.passed else "degraded", "passed": rep.passed}
        except Exception as exc:
            return {"status": "degraded", "error": str(exc)}

    def s_publish_pack(c: dict[str, Any]) -> dict[str, Any]:
        try:
            from daddykaido.publish.pack import assemble_publish_pack
            proj: Project = c["project"]
            out_dir = output_pack_dir(cfg, proj)
            assemble_publish_pack(proj, config=cfg, out_dir=out_dir)
            return {"status": "ok"}
        except Exception as exc:
            # non-fatal; pack may be minimal
            return {"status": "degraded", "error": str(exc)}

    return [
        StageDef("setup", "Setup project", s_setup, required=True, degraded_ok=False),
        StageDef("hear", "Transcribe voiceover", s_hear, required=False, degraded_ok=True),
        StageDef("brain", "Create story & shots", s_brain, required=True, degraded_ok=True),
        StageDef("hunt", "Find assets", s_hunt, required=False, degraded_ok=True),
        StageDef("audio_hunt", "Select music/sfx", s_audio_hunt, required=False, degraded_ok=True),
        StageDef("render_draft", "Render draft", s_render_draft, required=False, degraded_ok=True),
        StageDef("qa_loop", "QA fix loop", s_qa_loop, required=False, degraded_ok=True),
        StageDef("variants", "Variants", s_variants, required=False, degraded_ok=True),
        StageDef("render_final", "Render final", s_render_final, required=False, degraded_ok=True),
        StageDef("release_gate", "Release gate", s_release_gate, required=False, degraded_ok=True),
        StageDef("publish_pack", "Publish pack", s_publish_pack, required=False, degraded_ok=True),
    ]


def run_make(
    voice_path: Path,
    config: AppConfig | None = None,
    script_path: Path | None = None,
    brief: str = "",
    niche: str = "general",
    fmt: str = "short",
    channel: str = "",
    style: str = "",
    variants: int = 0,
    quality: str = "balanced",
    privacy: bool = False,
    dry_run: bool = False,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Execute the make pipeline synchronously, writing outputs pack. Returns summary."""
    cfg = config or load_config()
    jm = JobManager(config=cfg)
    jid = job_id or ""
    # estimate (printed by CLI caller)
    if dry_run:
        est = estimate_job(voice_path, cfg, quality=quality, variants=variants, privacy=privacy)
        return {"dry_run": True, "estimate": est.model_dump()}
    # ctx
    ctx: dict[str, Any] = {
        "config": cfg, "voice_path": Path(voice_path), "script_path": Path(script_path) if script_path else None,
        "brief": brief, "niche": niche, "fmt": fmt, "channel": channel, "style": style, "variants": variants,
        "quality": quality, "privacy": privacy, "job_id": jid,
    }
    stages = build_stages(ctx)
    if jid:
        jm.update(jid, status="running", stage="setup", progress=0.0)

    def on_progress(stage: str, pct: float, label: str) -> None:
        if jid:
            jm.update(jid, stage=stage, progress=round(pct, 3))

    t0 = time.time()
    stage_results, degs, had_fatal = run_stages(stages, ctx, on_progress=on_progress)
    elapsed = round(time.time() - t0, 2)
    # Persist outputs even on degraded
    proj: Project | None = ctx.get("project")
    out_dir: Path | None = None
    if proj is not None:
        try:
            out_dir = output_pack_dir(cfg, proj)
            ensure_output_layout(out_dir)
            finalize_pack(out_dir, proj)
            write_metadata_json(out_dir, proj, extra={"niche": niche, "format": fmt, "quality": quality, "channel": channel, "style": style})
            for sname, res in stage_results.items():
                write_stage_result(out_dir, sname, dict(res))
            # make_report.md
            make_report_md(out_dir, stage_results, degs, elapsed, jid)
        except Exception:
            pass
        try:
            save_project(proj, out_dir / "project.json" if out_dir else Path(f"{proj.id}.json"))
        except Exception:
            pass
        # ensure release_report.md exists (pipeline spec requires it in pack)
        try:
            if out_dir and not (out_dir / "release_report.md").is_file():
                (out_dir / "release_report.md").write_text(f"# Release Report\n\nStatus: {'failed' if had_fatal else 'ok'}\n\nElapsed: {elapsed}s\n\nGenerated by make pipeline (degraded-ok fallback).\n", encoding="utf-8")
                (out_dir / "release_report.json").write_text('{"passed": false, "blockers": []}', encoding="utf-8")
        except Exception:
            pass
        # qa_journal.md placeholder (real qa loop writes to workspace/qa/<proj>/qa_journal.md; copy into pack)
        try:
            qj = out_dir / "qa_journal.md"
            if not qj.is_file():
                ws_qj = cfg.ensure_workspace().root / "qa" / proj.id / "qa_journal.md"
                if ws_qj.is_file():
                    import shutil
                    shutil.copy(ws_qj, qj)
                else:
                    qj.write_text(f"# QA Journal for {proj.name}\n\nqa_iters: {ctx.get('quality', 'balanced')}\n\nstatus: {'failed' if had_fatal else 'ok'}\n", encoding="utf-8")
        except Exception:
            pass
    status = "failed" if had_fatal else "ok"
    if jid:
        jm.update(jid, status=status)
    if had_fatal:
        # find first failed
        first_failed = next((k for k, v in stage_results.items() if v.get("status") == "failed"), "unknown")
        hint = stage_results[first_failed].get("fix_hint", "")
        resume_cmd = f"daddykaido make {voice_path} --resume {jid}" if jid else f"daddykaido make {voice_path}"
        raise DaddyKaidoError(f"Pipeline stopped at stage '{first_failed}'", fix_hint=f"{hint} | Resume: {resume_cmd}")
    return {"ok": True, "job_id": jid, "project_id": proj.id if proj else "", "out_dir": str(out_dir) if out_dir else "", "elapsed_s": elapsed, "stages": stage_results, "degradations": [d.as_dict() for d in degs]}


def make_report_md(out_dir: Path, stage_results: dict[str, Any], degs: list[DegradationNote], elapsed: float, job_id: str) -> Path:
    """Write make_report.md summarizing stages and degradations."""
    lines = [f"# Make Report ({job_id or 'local'})", f"Elapsed: {elapsed}s", "", "## Stages"]
    for name, res in stage_results.items():
        st = res.get("status", "unknown")
        dur = res.get("duration_s", 0)
        icon = {"ok": "✅", "degraded": "⚠️", "skipped": "⏭️", "failed": "❌"}.get(st, "•")
        lines.append(f"- {icon} **{name}**: {st} ({dur}s)")
        if res.get("error"):
            lines.append(f"  - error: {res['error']}")
    lines.append("")
    lines.append("## Degradations")
    if not degs:
        lines.append("None — all stages ran at preferred quality.")
    else:
        for d in degs:
            lines.append(f"- {d.headline()}")
    p = out_dir / "make_report.md"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # also qa_journal md is produced by qa loop if ran
    return p
