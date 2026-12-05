"""Extended Phase-3 StyleBible model, range validators, preset merging, and bounded LLM preset selector."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import BRAIN_SCHEMA_VERSION, StageFailure, StoryBlueprint
from daddykaido.brain.prompts import PromptTemplate
from daddykaido.project.models import StyleBible as BaseStyleBible

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ColorGradeParams(BaseModel):
    """Bounded FFmpeg-ready color grading parameters."""

    brightness: float = Field(default=0.0, ge=-0.35, le=0.35)
    contrast: float = Field(default=1.08, ge=0.70, le=1.50)
    saturation: float = Field(default=1.0, ge=0.0, le=1.60)
    temperature: float = Field(default=0.0, ge=-0.50, le=0.50)


class ExtendedStyleBible(BaseStyleBible):
    """Phase-3 StyleBible extending Phase-1 StyleBible backward-compatibly with concrete creative bounds."""

    schema_version: str = BRAIN_SCHEMA_VERSION
    preset_name: str = "documentary-dark"
    description: str = "High-contrast documentary style."
    color_grade: ColorGradeParams = Field(default_factory=ColorGradeParams)
    caption_position: Literal["bottom", "center", "top"] = "center"
    transition_set: list[str] = Field(default_factory=lambda: ["cut", "fade_transition"])
    motion_intensity: float = Field(default=0.60, ge=0.0, le=1.0)
    sfx_density: float = Field(default=0.45, ge=0.0, le=1.0)
    visual_keywords: list[str] = Field(default_factory=list)
    shot_type_mix: dict[str, float] = Field(default_factory=lambda: {"stock_video": 0.65, "text_card": 0.35})

    @field_validator("palette")
    @classmethod
    def _validate_hex_palette(cls, colors: list[str]) -> list[str]:
        if not colors:
            return ["#0D1117", "#FFFFFF", "#FFD600"]
        cleaned: list[str] = []
        for c in colors:
            s = c.strip().upper()
            if _HEX_RE.match(s):
                cleaned.append(s)
        if not cleaned:
            raise ValueError("palette must contain at least one valid 6-digit #RRGGBB hex color.")
        return cleaned

    def to_project_style(self) -> BaseStyleBible:
        """Convert to a Phase-1 Project StyleBible instance for backward-compatible timeline storage."""
        return BaseStyleBible(
            palette=list(self.palette),
            fonts=list(self.fonts),
            grade=self.grade,
            motion_style=self.motion_style,
            caption_style=self.caption_style,
            music_mood=self.music_mood,
        )


class LLMStyleChoice(BaseModel):
    """Bounded LLM selection output—chooses an existing preset ID and tweaks validated numeric knobs only."""

    preset_name: str
    motion_intensity: float | None = Field(default=None, ge=0.0, le=1.0)
    sfx_density: float | None = Field(default=None, ge=0.0, le=1.0)
    caption_position: Literal["bottom", "center", "top"] | None = None
    contrast: float | None = Field(default=None, ge=0.70, le=1.50)
    saturation: float | None = Field(default=None, ge=0.0, le=1.60)
    rationale: str = ""


NICHE_TO_PRESET_MAP: dict[str, str] = {
    "finance": "finance-bold",
    "money": "finance-bold",
    "business": "finance-bold",
    "history": "history-sepia",
    "ancient": "history-sepia",
    "science": "science-neon",
    "space": "science-neon",
    "ai": "tech-clean",
    "tech": "tech-clean",
    "coding": "tech-clean",
    "crime": "true-crime-noir",
    "horror": "true-crime-noir",
    "mystery": "mystery-teal-orange",
    "thriller": "mystery-teal-orange",
    "motivation": "motivational-cinematic",
    "motivational": "motivational-cinematic",
    "fitness": "motivational-cinematic",
    "health": "nature-calm",
    "nature": "nature-calm",
    "kids": "kids-bright",
    "education": "tech-clean",
}


def pick_preset_for_niche(niche: str, brief: str = "", available: dict[str, ExtendedStyleBible] | None = None) -> str:
    """Deterministically match niche/brief keywords to a built-in preset name."""
    haystack = f"{niche} {brief}".lower()
    for kw, preset_id in NICHE_TO_PRESET_MAP.items():
        if kw in haystack and (available is None or preset_id in available):
            return preset_id
    if available and "documentary-dark" not in available:
        return next(iter(available.keys()))
    return "documentary-dark"


def merge_style_bible(
    base_preset: ExtendedStyleBible,
    niche: str = "",
    user_brief: str = "",
    overrides: dict[str, Any] | None = None,
) -> ExtendedStyleBible:
    """Merge base preset + brief hints + explicit bounded overrides into a validated ExtendedStyleBible."""
    data = base_preset.model_dump(mode="python")
    brief_low = f"{niche} {user_brief}".lower()

    if "calm" in brief_low or "slow" in brief_low:
        data["motion_intensity"] = round(max(0.15, float(data["motion_intensity"]) - 0.2), 2)
    elif "fast" in brief_low or "energetic" in brief_low or "hype" in brief_low:
        data["motion_intensity"] = round(min(0.95, float(data["motion_intensity"]) + 0.15), 2)

    if "bottom caption" in brief_low:
        data["caption_position"] = "bottom"
    elif "top caption" in brief_low:
        data["caption_position"] = "top"

    if overrides:
        cg = dict(data.get("color_grade") or {})
        for k, v in overrides.items():
            if v is None:
                continue
            if k in ("brightness", "contrast", "saturation", "temperature"):
                cg[k] = max(-0.5, min(1.6, float(v)))
            elif k in data:
                data[k] = v
        # Clamp color grade subfields strictly to model ranges
        cg["brightness"] = max(-0.35, min(0.35, float(cg.get("brightness", 0.0))))
        cg["contrast"] = max(0.70, min(1.50, float(cg.get("contrast", 1.08))))
        cg["saturation"] = max(0.0, min(1.60, float(cg.get("saturation", 1.0))))
        cg["temperature"] = max(-0.50, min(0.50, float(cg.get("temperature", 0.0))))
        data["color_grade"] = cg

    return ExtendedStyleBible.model_validate(data)


def build_style_bible(
    presets: dict[str, ExtendedStyleBible],
    blueprint: StoryBlueprint,
    explicit_preset: str | None = None,
    user_brief: str = "",
    llm_caller: BrainLLMCaller | None = None,
    style_template: PromptTemplate | None = None,
) -> ExtendedStyleBible:
    """Resolve StyleBible via explicit preset, bounded LLM preset choice + tweak, or deterministic niche match."""
    if explicit_preset and explicit_preset in presets:
        return merge_style_bible(presets[explicit_preset], niche=blueprint.niche, user_brief=user_brief)

    default_name = pick_preset_for_niche(blueprint.niche, f"{blueprint.tone} {user_brief}", available=presets)
    base = presets.get(default_name) or next(iter(presets.values()))

    if llm_caller is None or llm_caller.offline or style_template is None:
        return merge_style_bible(base, niche=blueprint.niche, user_brief=user_brief)

    catalog_lines = "\n".join(f"- {name}: {p.description}" for name, p in sorted(presets.items()))
    bp_summary = f"Logline: {blueprint.logline} | Niche: {blueprint.niche} | Tone: {blueprint.tone}"
    choice = llm_caller.call_stage(
        stage="style",
        template=style_template,
        variables={"preset_catalog": catalog_lines, "blueprint_summary": bp_summary, "user_brief": user_brief or "none"},
        output_model=LLMStyleChoice,
        niche=blueprint.niche,
        temperature=0.2,
        max_tokens=450,
        max_repairs=1,
    )
    if isinstance(choice, StageFailure) or choice.preset_name not in presets:
        return merge_style_bible(base, niche=blueprint.niche, user_brief=user_brief)

    chosen_base = presets[choice.preset_name]
    tweaks: dict[str, Any] = {
        "motion_intensity": choice.motion_intensity,
        "sfx_density": choice.sfx_density,
        "caption_position": choice.caption_position,
        "contrast": choice.contrast,
        "saturation": choice.saturation,
    }
    return merge_style_bible(chosen_base, niche=blueprint.niche, user_brief=user_brief, overrides=tweaks)
