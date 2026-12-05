---
name: asset_selection
description: Visual footage selection rules for matching shot intent, framing, pacing, and visual continuity.
tags: [assets, broll, stock_video, ranking, shot_planning, asset_hunter]
applies_to: [general, documentary, history, science, finance, motivational, tech, crime, kids]
priority: 90
version: "1.0"
---
# Asset Selection Principles for Automated B-Roll

- **Concrete Subject First:**
  - Prefer clips where the primary physical noun from `visual_intent` fills the center-safe frame cleanly.
  - Reject clips with burned-in watermarks, baked text overlays, UI borders, or distracting split-screens.
- **Framing & Aspect Safety:**
  - For `9:16` vertical shorts, prefer native portrait clips or sharp `>=1920x1080` clips whose center subject survives cropping.
  - For `16:9` long-form edits, prefer native `1920x1080` or `4K` renditions at `24–60 fps` in H.264 MP4.
  - For still images (`stock_image` / `archive_photo`), require `>=1.3x` pixel headroom so Ken Burns moves never upscale.
- **Duration & Trim Discipline:**
  - Prefer clips at least `0.5s` longer than `shot.duration`.
  - Trim from the middle of the source clip to skip shaky first/last `0.5s` camera starts and stops.
  - Never slow a short clip below `0.75x` playback speed.
- **Visual Continuity & Diversity:**
  - Match brightness, contrast, and palette to the `StyleBible` using small FFmpeg-decoded preview frames.
  - Penalize perceptual near-duplicates (`dHash`), same-author streaks, and assets reused from recent projects.
  - Keep one verified backup candidate per shot so `hunt swap --next` works offline without re-querying APIs.
