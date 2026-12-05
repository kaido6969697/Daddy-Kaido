---
name: voice_reading
description: How a senior editor reads voiceover prosody, breath pauses, WPM shifts, and emphasis peaks to place visual cuts.
tags: [voiceover, prosody, pauses, emphasis, wpm, cuts, pacing]
applies_to: [all, shorts, reels, tiktok, youtube, documentary]
priority: 96
---
### Speaking Rate (WPM) Targets & What Pace Shifts Mean
- **Short-Form Vertical (9:16, <60s):** Ideal delivery sits at **165 – 195 WPM** (speech ratio **84% – 92%**).
  At **185+ WPM**, keep visual shot holds tight (**1.4s – 2.8s**) so imagery never lags behind rapid nouns.
- **Long-Form Narrative / Documentary (16:9):** Ideal delivery sits at **135 – 160 WPM** (speech ratio **74% – 83%**).
  When WPM suddenly drops by **>= 25%** inside a beat, the speaker is underlining a thesis turn—widen or push in slowly.

### Reading Pause Classes (`pause_after`) Like a Senior Editor
- **Micro Pause (`< 150 ms`):** Continuous breath stream; **do NOT cut** unless matching a sharp action noun.
- **Short Pause (`150 – 320 ms`):** Clause comma boundary; ideal for a `1.08x` punch-in or graphic callout reveal.
- **Natural Breath (`320 – 600 ms`):** Clean sentence boundary; **primary B-roll cut window**. Place the video cut
  **`60 – 120 ms` into the pause** (or use a `250 ms` L-cut) so cuts breathe naturally without feeling clipped.
- **Long Dramatic Pause (`> 600 ms`):** Signals a **topic shift, thesis reveal, or emotional reset**. Compress raw
  dead air above `700 ms` down to **`350 – 450 ms`** for Shorts, or hold a **reaction/detail shot + subtle riser** in long-form.

### Mapping Acoustic Emphasis (`0.0 – 1.0`) to Visual Changes
- **Peak Emphasis (`emphasis >= 0.72`):** Triggered by simultaneous RMS dB rise, F0 pitch lift above speaker median,
  or deliberate vowel stretch. Land your **sharpest visual reveal, number overlay, or keyword highlight** within **2 frames**
  of `word.start`, and cut to a fresh angle on the `emphasis_drop` immediately after the stressed phrase finishes.
- **Hook Cadence (0.0s – 3.0s):** Pair the first emphasized noun (`0.3s – 0.9s`) with Frame-1 motion, then execute your
  first B-roll cut on the earliest `sentence_end` or `breath` candidate between **`1.2s` and `1.9s`**.
