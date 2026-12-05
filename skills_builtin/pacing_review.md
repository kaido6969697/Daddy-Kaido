---
name: pacing_review
description: Editorial rhythm, shot-length distribution, motion variety, and breathing-room QA standards.
tags: [qa, pacing, rhythm, motion, editing]
applies_to: [all, shorts, reels, tiktok, youtube]
priority: 86
---
### Format-Appropriate Cadence
- **Short-Form (`9:16` Shorts / Reels):** Target an average shot length of **`1.4s–3.5s`**, tightening cuts on
  fast spoken lists while letting key reveal statistics breathe for **`2.0s–3.0s`**.
- **Long-Form (`16:9` YouTube / Documentary):** Target **`2.8s–6.0s`** average shot length, alternating brisk
  explanatory montages with calm **`4.0s–6.0s`** observational holds on emotional beats.
- **No Wall-to-Wall Sameness:** Identical shot durations (`2.0s, 2.0s, 2.0s, ...`) feel robotic; natural human
  editing modulates duration around spoken phrase boundaries and breath pauses.

### Motion & Shot-Type Variety Rules
- **Break Motion Streaks:** Never run **`3+` consecutive shots** with the exact same camera motion direction
  (`push_in -> push_in -> push_in`); alternate `push_in`, `pull_out`, `pan_left`, `pan_right`, and `drift`.
- **Cap Static Stretches:** Keep continuous `static` stretches under **`6.5 seconds`** unless anchored by live
  action inside the video frame.
- **Mix Visual Textures:** Interleave `stock_video`, `stock_image` Ken Burns, and `render_engine` proof cards
  so visual energy resets every **`8–12 seconds`**.

### Surgical Pacing Fixes
1. Use `split_shot` on sluggish `> 5.0s` shots and `merge_shots` on frantic `< 0.8s` micro-cuts.
2. Use `reorder_motion_directions` to eliminate repetitive motion streaks at zero network API cost.
