---
name: motion_restraint
description: Sub-pixel Ken Burns execution, alternating motion directions, emphasis punch-ins, and shake limits.
tags: [motion, ken_burns, camera, zoom, pacing, polish]
applies_to: [all, shorts, reels, youtube, documentary]
priority: 87
---
### Sub-Pixel Smoothness (Eliminating Zoom Jitter)
- **Never Quantize at 1x:** Standard `zoompan` rounds crop offsets to integer pixels at output resolution,
  causing visible 1px stair-step wobble on slow pushes over still photos and archival scans.
- **2x Oversampled Crop Pipeline:** Pre-scale frames to **`2x` target dimensions**, evaluate keyframed cubic
  or exponential easing curves per frame, crop in `2x` space, and Lanczos-downscale to achieve smooth motion.
- **Gentle Zoom Range:** Keep Ken Burns pushes and pulls between **`6%` and `14%`** over a 2-4s shot so camera
  movement feels like an intentional dolly rather than a restless digital resize.

### Directional Flow & Editorial Restraint
- **Alternate Adjacent Directions:** Never place two consecutive shots with the exact same non-static camera
  direction (`pan_left` -> `pan_left` or `push_in` -> `push_in`); alternate (`push_in` -> `pull_out` / `drift`).
- **Emphasis Micro Punch-In:** On stressed thesis words or hook payoffs, apply a clean **`4% to 6%`** (`1.05x`)
  framing punch-in to reinforce vocal energy without jarring jump-cut disorientation.
- **Reserve Camera Shake:** Use decaying `shake` strictly on dramatic impacts paired with a hit SFX—never on
  calm explanatory narration or typography cards.

### Upscale & Speed Discipline
1. **Upscale Cap (`1.8x`):** Switch low-res archival clips from `fill` crop to `blur_bg` rather than smearing.
2. **Slowdown Floor (`0.75x`):** Never stretch 24/30fps footage below `0.75x`; cross-dissolve loop instead.
