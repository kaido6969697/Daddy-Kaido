"""Tests for Phase-3 Part 2: 10+ built-in style presets, bounded StyleBible merging/LLM choice, and FFmpeg ReferenceDNA."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError as PydanticValidationError

from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.models import StoryBlueprint
from daddykaido.brain.prompts import discover_prompts
from daddykaido.brain.style import (
    ColorGradeParams,
    ExtendedStyleBible,
    build_style_bible,
    discover_style_presets,
    learn_style_from_reference,
    merge_style_bible,
    pick_preset_for_niche,
)
from daddykaido.media import run_ffmpeg
from tests.test_brain_part1_llm_and_prompts import FakeLLM

REQUIRED_10_PRESETS = {
    "documentary-dark",
    "history-sepia",
    "science-neon",
    "motivational-cinematic",
    "true-crime-noir",
    "tech-clean",
    "nature-calm",
    "finance-bold",
    "kids-bright",
    "mystery-teal-orange",
}


def test_all_10_builtin_style_presets_load_and_pass_range_validation() -> None:
    presets = discover_style_presets()
    assert REQUIRED_10_PRESETS.issubset(set(presets.keys()))
    for name, bible in presets.items():
        assert len(bible.palette) >= 3, name
        assert all(c.startswith("#") and len(c) == 7 for c in bible.palette), name
        assert 0.0 <= bible.motion_intensity <= 1.0
        assert 0.0 <= bible.sfx_density <= 1.0
        assert 0.70 <= bible.color_grade.contrast <= 1.50
        assert len(bible.fonts) >= 2
        assert abs(sum(bible.shot_type_mix.values()) - 1.0) < 0.05


def test_style_bible_rejects_out_of_range_values_and_invalid_hex() -> None:
    with pytest.raises(PydanticValidationError):
        ColorGradeParams(contrast=3.5)
    with pytest.raises(PydanticValidationError):
        ExtendedStyleBible(palette=["not-a-hex"])


def test_style_merge_and_bounded_llm_selection_never_invents_unvalidated_preset() -> None:
    presets = discover_style_presets()
    assert pick_preset_for_niche("history", "ancient Rome") == "history-sepia"
    assert pick_preset_for_niche("finance", "inflation") == "finance-bold"

    merged = merge_style_bible(presets["documentary-dark"], user_brief="calm bottom caption", overrides={"contrast": 1.3})
    assert merged.caption_position == "bottom"
    assert merged.color_grade.contrast == 1.3
    assert merged.motion_intensity < presets["documentary-dark"].motion_intensity

    # LLM chooses a valid preset + bounded tweaks
    prompts = discover_prompts()
    bp = StoryBlueprint(logline="Deep space exoplanet discovery", niche="science", tone="wonder")
    fake_ok = FakeLLM(['{"preset_name":"science-neon","motion_intensity":0.74,"contrast":1.2,"rationale":"Fits space."}'])
    chosen = build_style_bible(
        presets, bp, llm_caller=BrainLLMCaller(baddy=fake_ok), style_template=prompts["style_select_v1"]
    )
    assert chosen.preset_name == "science-neon"
    assert chosen.motion_intensity == 0.74
    assert chosen.to_project_style().grade == "science_neon"

    # LLM hallucinates a non-existent preset name -> safely falls back to niche preset
    fake_bad_name = FakeLLM(['{"preset_name":"invented-cyber-9999","motion_intensity":0.5}'])
    fallback_chosen = build_style_bible(
        presets, bp, llm_caller=BrainLLMCaller(baddy=fake_bad_name), style_template=prompts["style_select_v1"]
    )
    assert fallback_chosen.preset_name == "science-neon"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_reference_dna_extracts_known_scene_cuts_palette_and_saves_preset(tmp_path: Path) -> None:
    # Synthesize a 4.5s 9:16 video with 2 distinct high-contrast luma/color cuts at 1.5s and 3.0s:
    # Black (0..1.5s) -> White (1.5..3.0s) -> Dark Blue (3.0..4.5s) so FFmpeg select='gt(scene,0.3)' fires at both cuts
    ref_mp4 = tmp_path / "ref_cuts.mp4"
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=360x640:r=24:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=360x640:r=24:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=360x640:r=24:d=1.5",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(ref_mp4),
        ]
    )

    user_styles = tmp_path / "user_styles"
    dna, bible, saved_yaml = learn_style_from_reference(
        ref_mp4,
        save_as="custom-rgb-ref",
        user_styles_dir=user_styles,
        scene_threshold=0.3,
    )
    assert dna.aspect_ratio == "9:16"
    assert len(dna.scene_cut_times) == 2
    assert abs(dna.scene_cut_times[0] - 1.5) < 0.20
    assert abs(dna.scene_cut_times[1] - 3.0) < 0.20
    assert dna.shot_count == 3
    assert abs(dna.avg_shot_length_s - 1.5) < 0.20
    assert len(dna.dominant_palette_hex) >= 2
    assert saved_yaml.is_file()

    # Reload via discover_style_presets to confirm saved YAML is reusable
    reloaded = discover_style_presets(user_dir=user_styles)
    assert "custom-rgb-ref" in reloaded
    assert reloaded["custom-rgb-ref"].caption_position == "center"
