---
name: captions
description: Typography sizing, platform safe zones, reading speed limits, and keyword emphasis.
tags: [captions, subtitles, typography, safe-zone, accessibility]
applies_to: [all, shorts, reels, tiktok, youtube]
priority: 90
---
### Font Sizing & Legibility Standards
- **Vertical 1080x1920:** Primary caption size **64px - 78px** (bold geometric sans such as Inter Bold
  or Montserrat ExtraBold). Stroke outline **4px - 6px** `#000000` plus drop shadow (`opacity 0.55`, `4px`).
- **Horizontal 1920x1080:** Primary caption size **52px - 64px**, centered near `y = 82%` (`885px`).
- **Line & Word Caps:** Maximum **2 lines** and **3 to 5 words** per caption block (**<= 24 chars/line**).
  Keep reading speed at or below **17 - 20 characters/second**.

### Platform UI Safe Zones (1080x1920 Canvas)
- **Top Safe Margin:** Keep all captions below **`y = 260px`** (top 13.5% is covered by status/search bars).
- **Bottom Safe Margin:** Keep all captions above **`y = 1440px`** (bottom 25% / `480px` is covered by
  TikTok, Reels, and Shorts captions, usernames, music tickers, and scrub bars).
- **Side Safe Margins:** Left gutter **`>= 90px`**; right gutter **`>= 160px`** (`x <= 920px` to clear
  like/comment/share buttons). Ideal vertical anchor: **`y = 1260px - 1380px`** (`66% - 72%` height).

### Keyword Highlighting & Beginner Mistakes
- Highlight at most **1 power word per block** (numbers, action verbs, contrasts) in `#FFD600` or `#38FF62`
  paired with a subtle `1.08x` scale pop over **0.08s**.
- **Mistakes to avoid:**
  1. Highlighting every word in alternating rainbow colors (destroys hierarchy).
  2. Flashing single-word blocks shorter than **0.18s** (5 frames @ 30fps).
  3. Rendering white unstroked text directly over bright sky or skin highlights.
