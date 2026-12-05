---
name: color_consistency
description: Matching mixed stock clips via luma normalization, unified StyleBible grading, and subtle texture.
tags: [color, grading, lut, exposure, consistency, polish]
applies_to: [all, shorts, reels, youtube, documentary]
priority: 86
---
### Solving the Mixed-Stock Look
- **Exposure Normalization First:** Stock clips from Pexels, Pixabay, NASA, and Wikimedia vary wildly in raw
  brightness; sample `signalstats` mean luma (`YAVG`) and nudge `eq=brightness` (`+/- 0.12` max) toward a
  consistent **`118` mid-luma target** before applying creative color grades.
- **One Unified Show Grade:** Apply a single `StyleBible` grade (`cinematic_warm`, `cinematic_teal_orange`,
  `cool_tech`, `moody_dark`, or `.cube` 3D LUT) across every b-roll segment so disparate cameras feel shot
  on the same lens package.
- **Broadcast Color Tagging:** Deliver every segment in **`yuv420p`**, **`SAR 1:1`**, and **`bt709`** matrix
  so skin tones and brand hex colors never shift between desktop browsers and mobile OLED screens.

### Contrast, Saturation & Finishing Texture
- **Protect Skin Tones:** Keep global contrast boosts gentle (**`1.04` to `1.14`**) and avoid pushing shadow
  tint (`colorbalance`) past **`+/- 0.08`** where compression macroblocks turn muddy.
- **Subtle Vignette & Grain:** Use light edge falloff (`vignette` **`0.28 - 0.40 rad`**) and temporal film
  grain (`alls=5..8`) only on moody or archival stories to mask slight upscale softness.

### Common Grading Mistakes to Avoid
1. **Crushed Blacks on Shot Openers:** Never begin a segment on an ungraded fade-from-black tail; advance
   `in_point` past dark frames (`YAVG < 18`) so cuts land immediately on exposed imagery.
2. **Clipped Highlights Under White Captions:** Avoid blowing highlights to pure `255` behind lower captions.
