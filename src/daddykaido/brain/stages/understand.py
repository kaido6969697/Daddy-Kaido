"""Stage 1: Build global StoryBlueprint from VoiceAnalysis / analysis.md (with section map-reduce for long VOs)."""

from __future__ import annotations

from daddykaido.brain.fallback import build_blueprint_fallback
from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import BlueprintSection, StageFailure, StoryBlueprint, VideoFormat
from daddykaido.brain.prompts import PromptTemplate
from daddykaido.hear.models import VoiceAnalysis
from daddykaido.hear.report import format_analysis_markdown


def _format_section_slice_md(analysis: VoiceAnalysis, sec_start: float, sec_end: float, sec_id: str) -> str:
    sents = [s for s in analysis.sentences if s.end > sec_start and s.start < sec_end]
    lines = [f"Section {sec_id} [{sec_start:.2f}s -> {sec_end:.2f}s]:"]
    for s in sents[:25]:
        lines.append(f"- [{s.start:.2f}s-{s.end:.2f}s | {s.wpm:.0f} WPM | peak={s.emphasis_peak:.2f}] {s.text}")
    return "\n".join(lines)


def run_understand_stage(
    analysis: VoiceAnalysis,
    llm_caller: BrainLLMCaller,
    prompts: dict[str, PromptTemplate],
    analysis_md: str | None = None,
    niche_hint: str = "general",
    fmt: VideoFormat = "short",
    user_brief: str = "",
) -> tuple[StoryBlueprint, list[str]]:
    """Produce StoryBlueprint via LLM (using map-reduce when analysis exceeds max_input_chars), or deterministic fallback."""
    warnings: list[str] = []
    primary_tmpl: PromptTemplate | None = prompts.get("understand_v1")
    fb_tmpl: PromptTemplate | None = prompts.get("understand_fallback_v1")

    if llm_caller.offline or primary_tmpl is None:
        bp = build_blueprint_fallback(analysis, niche_hint=niche_hint, user_brief=user_brief)
        if llm_caller.offline:
            warnings.append("Understand stage ran in deterministic --offline mode.")
        return bp, warnings

    md_text = analysis_md or format_analysis_markdown(analysis)

    # Map-reduce path when raw/custom analysis text exceeds primary template budget and has multiple sections
    if len(md_text) > primary_tmpl.max_input_chars and len(analysis.sections) > 1:
        section_digests: list[str] = []
        collected_sections: list[BlueprintSection] = []
        for sec in analysis.sections:
            if not llm_caller.budget.can_spend(2):
                break
            slice_md = _format_section_slice_md(analysis, sec.start, sec.end, sec.id)
            part_res = llm_caller.call_stage(
                stage=f"understand_map_{sec.id}",
                template=fb_tmpl or primary_tmpl,
                variables={"analysis_md": slice_md, "niche": niche_hint, "format": fmt, "user_brief": user_brief or "none"},
                output_model=StoryBlueprint,
                niche=niche_hint,
                max_tokens=900,
                max_repairs=1,
            )
            if not isinstance(part_res, StageFailure):
                section_digests.append(
                    f"[{sec.start:.1f}s-{sec.end:.1f}s] {part_res.logline} | Facts: {', '.join(part_res.key_numbers_and_facts[:3])}"
                )
                collected_sections.append(
                    BlueprintSection(id=sec.id, start=sec.start, end=sec.end, purpose="section", key_message=part_res.logline)
                )
        if section_digests:
            md_text = "=== MAP-REDUCE SECTION SUMMARIES ===\n" + "\n".join(section_digests)

    res = llm_caller.call_stage(
        stage="understand",
        template=primary_tmpl,
        variables={
            "analysis_md": md_text,
            "niche": niche_hint or "general",
            "format": fmt,
            "user_brief": user_brief or "none",
        },
        output_model=StoryBlueprint,
        fallback_template=fb_tmpl,
        niche=niche_hint or "all",
        temperature=0.25,
        max_tokens=1600,
        max_repairs=2,
    )
    if isinstance(res, StageFailure):
        warnings.append(f"Understand stage LLM failed ({res.reason}); used deterministic StoryBlueprint fallback.")
        return build_blueprint_fallback(analysis, niche_hint=niche_hint, user_brief=user_brief), warnings

    if not res.sections and analysis.sections:
        res.sections = [
            BlueprintSection(id=s.id, start=s.start, end=s.end, purpose="narrative", key_message=res.logline)
            for s in analysis.sections
        ]
    return res, warnings
