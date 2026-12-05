"""Built-in ASS v4+ caption style definitions (`bold_pop`, `minimal_lower`, `highlight_box`, `karaoke_sweep`).

ASS Color Note:
SubStation Alpha uses `&HAABBGGRR` (`AA` = transparency `00` opaque .. `FF` invisible, then Blue, Green, Red).
"""

from __future__ import annotations

from pydantic import BaseModel


def hex_to_ass_bgr(hex_rgb: str, alpha_hex: str = "00") -> str:
    """Convert `#RRGGBB` into ASS `&HAABBGGRR` hex format."""
    clean = (hex_rgb or "").strip().lstrip("#")
    if len(clean) != 6 or not all(c in "0123456789abcdefABCDEF" for c in clean):
        clean = "FFFFFF"
    rr, gg, bb = clean[0:2].upper(), clean[2:4].upper(), clean[4:6].upper()
    aa = (alpha_hex or "00").upper()[:2].zfill(2)
    return f"&H{aa}{bb}{gg}{rr}"


class CaptionStyleSpec(BaseModel):
    """Complete visual styling contract for `.ass` and `drawtext` fallback caption rendering."""

    id: str
    name: str
    description: str
    font_size_ratio: float = 0.046  # Relative to PlayResY on vertical (or 1.35x on landscape)
    bold: bool = True
    primary_hex: str = "#FFFFFF"
    highlight_hex: str = "#FFD43B"
    secondary_hex: str = "#CBD5E1"
    outline_hex: str = "#000000"
    back_hex: str = "#0F172A"
    back_alpha_hex: str = "80"
    border_style: int = 1  # 1 = outline + drop shadow, 3 = opaque box
    outline_px_1080: float = 5.0
    shadow_px_1080: float = 2.0
    alignment: int = 2  # Bottom-center (respecting MarginV safe zone)
    pop_in_animation: bool = False
    karaoke_mode: bool = False
    uppercase: bool = False


BUILTIN_CAPTION_STYLES: dict[str, CaptionStyleSpec] = {
    "bold_pop": CaptionStyleSpec(
        id="bold_pop",
        name="Bold Pop (Short-Form Hook)",
        description="High-impact bold uppercase/mixed cards with pop-in scale micro-animation and gold active-word accent.",
        font_size_ratio=0.048,
        bold=True,
        primary_hex="#FFFFFF",
        highlight_hex="#FFD43B",
        outline_hex="#000000",
        border_style=1,
        outline_px_1080=5.5,
        shadow_px_1080=2.5,
        alignment=2,
        pop_in_animation=True,
    ),
    "minimal_lower": CaptionStyleSpec(
        id="minimal_lower",
        name="Minimal Editorial Lower",
        description="Clean documentary/long-form lower-center subtitle with crisp stroke and calm pacing.",
        font_size_ratio=0.040,
        bold=False,
        primary_hex="#F8FAFC",
        highlight_hex="#38BDF8",
        outline_hex="#090D16",
        border_style=1,
        outline_px_1080=3.5,
        shadow_px_1080=1.5,
        alignment=2,
        pop_in_animation=False,
    ),
    "highlight_box": CaptionStyleSpec(
        id="highlight_box",
        name="Opaque Pill Box",
        description="High-legibility dark pill backing (`BorderStyle=3`) with vibrant coral emphasis highlights.",
        font_size_ratio=0.044,
        bold=True,
        primary_hex="#FFFFFF",
        highlight_hex="#FF6B4A",
        outline_hex="#0F172A",
        back_hex="#0F172A",
        back_alpha_hex="38",
        border_style=3,
        outline_px_1080=10.0,
        shadow_px_1080=0.0,
        alignment=2,
        pop_in_animation=False,
    ),
    "karaoke_sweep": CaptionStyleSpec(
        id="karaoke_sweep",
        name="Word-Level Karaoke Sweep",
        description=r"Synchronized word-by-word `\kf` progressive color fill driven by Phase 2 word timestamps.",
        font_size_ratio=0.046,
        bold=True,
        primary_hex="#FFD43B",
        secondary_hex="#FFFFFF",
        highlight_hex="#FF5A36",
        outline_hex="#000000",
        border_style=1,
        outline_px_1080=5.0,
        shadow_px_1080=2.0,
        alignment=2,
        karaoke_mode=True,
    ),
}


def resolve_caption_style(style_id: str) -> CaptionStyleSpec:
    """Return a built-in `CaptionStyleSpec`, falling back cleanly to `bold_pop`."""
    clean = (style_id or "bold_pop").strip().lower()
    if clean in BUILTIN_CAPTION_STYLES:
        return BUILTIN_CAPTION_STYLES[clean]
    if "min" in clean or "doc" in clean:
        return BUILTIN_CAPTION_STYLES["minimal_lower"]
    if "box" in clean:
        return BUILTIN_CAPTION_STYLES["highlight_box"]
    if "karaoke" in clean:
        return BUILTIN_CAPTION_STYLES["karaoke_sweep"]
    return BUILTIN_CAPTION_STYLES["bold_pop"]
