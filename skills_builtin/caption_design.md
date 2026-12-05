---
name: caption_design
description: Mobile 9:16 safe zones, word-per-card rhythm, atomic number/name grouping, and active highlights.
tags: [captions, subtitles, typography, safe_zones, shorts, devanagari]
applies_to: [all, shorts, reels, tiktok, youtube]
priority: 94
---
### Platform Safe Zones & Card Geometry
- **Strict 9:16 Safe Margins:** Keep all caption glyphs clear of the **top `8%`** (status bar), **bottom `18%`**
  (channel handle, title, audio ticker), and **left/right `6%`** (like/share action rail and curved edges).
- **Card Density Limits:** Pack **`2 to 4` words per card** on vertical video (`<= 8` on 16:9), strictly
  capped at **`<= 22` characters per line** and **`<= 2` lines** so viewers read each beat in a single glance.
- **Minimum Hold Time:** Every caption card must stay on screen for at least **`0.25s`** with zero timestamp
  overlap; merge sub-250ms rapid-fire function words into the neighboring phrase card.

### Linguistic & Typographic Precision
- **Atomic Grouping:** Never orphan a number from its unit (`100 million`, `40%`, `2026`) or split a two-word
  proper name (`Albert Einstein`) across separate cards when they fit on one line.
- **Active Emphasis:** Highlight at most **one high-value keyword or statistic per card** in the `StyleBible`
  accent color (`#FFD43B` / `#FF6B4A`) while keeping base text crisp white with a **`4-6px` dark outline**.
- **Script Fidelity:** Render Hinglish Roman (`bold_pop`) or Devanagari (`Noto Sans Devanagari`) via `libass`
  with explicit `fontsdir` binding so complex conjuncts never fall back to tofu boxes.

### Non-Negotiable Completeness Rule
1. **Zero Dropped Words:** Every spoken word from Phase 2 `VoiceAnalysis` must appear in the rendered cards.
