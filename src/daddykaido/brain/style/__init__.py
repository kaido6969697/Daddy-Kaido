"""Style system exports: presets, ExtendedStyleBible, and ReferenceDNA."""

from daddykaido.brain.style.bible import (
    ColorGradeParams,
    ExtendedStyleBible,
    LLMStyleChoice,
    build_style_bible,
    merge_style_bible,
    pick_preset_for_niche,
)
from daddykaido.brain.style.presets import (
    default_builtin_styles_dir,
    discover_style_presets,
    load_style_preset_file,
    save_user_style_preset,
)
from daddykaido.brain.style.reference_dna import (
    ReferenceDNA,
    dna_to_style_bible,
    extract_reference_dna,
    learn_style_from_reference,
)

__all__ = [
    "ColorGradeParams",
    "ExtendedStyleBible",
    "LLMStyleChoice",
    "ReferenceDNA",
    "build_style_bible",
    "default_builtin_styles_dir",
    "discover_style_presets",
    "dna_to_style_bible",
    "extract_reference_dna",
    "learn_style_from_reference",
    "load_style_preset_file",
    "merge_style_bible",
    "pick_preset_for_niche",
    "save_user_style_preset",
]
