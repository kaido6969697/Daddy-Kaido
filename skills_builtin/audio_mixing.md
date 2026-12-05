---
name: audio_mixing
description: Broadcast LUFS targets, true-peak ceilings, voiceover EQ, music ducking, and SFX levels.
tags: [audio, mixing, lufs, ducking, voiceover, music, sfx]
applies_to: [all, shorts, reels, youtube, podcast]
priority: 92
---
### Loudness & Level Targets
- **Master Integrated Loudness:** Target **`-14.0 LUFS`** (+/- 1.0 LU) for YouTube, Shorts, Reels, and TikTok,
  with a strict True Peak ceiling of **`-1.0 dBTP`** so platform limiters never pump your mix.
- **Voiceover (Dialogue Anchor):** Peaks between **`-6 dBFS` and `-3 dBFS`**, integrated dialogue around
  **`-15 LUFS`**. High-pass at **80 Hz** (12 dB/oct) for rumble and apply **3:1 compression** (3-5 dB GR).
- **Background Music Bed:** Sit at **`-24 dBFS` to `-28 dBFS`** under active speech (**15 dB - 20 dB quieter**
  than voiceover). Swell smoothly up to **`-14 dBFS` to `-12 dBFS`** during intentional **1.5s+** pauses.
- **Sound Effects (SFX):** Subtle UI clicks/whooshes at **`-18 dBFS` to `-14 dBFS`**; risers and impacts
  at **`-12 dBFS` to `-9 dBFS`**—never louder than the spoken lead syllable.

### Sidechain Ducking & Crossfade Timing
- **Ducking Envelope:** Attack **`40ms - 80ms`** ahead of speech onset; hold across micro-pauses under
  **`350ms`** (prevents volume pumping between words); release smoothly over **`450ms - 700ms`**.
- **Clip Fades:** Apply **`15ms - 30ms`** (`0.02s`) micro-fades on every cut audio clip to prevent digital
  zero-crossing pops, and **`1.2s - 2.5s`** music fade-outs on endings.

### Common Beginner Mistakes to Avoid
1. **Midrange vocal clash:** Tracks with vocals or heavy **1 kHz - 4 kHz** leads mask speech consonants;
   carve **`-3 dB` at `2.5 kHz`** on the music bed.
2. **SFX spam:** Dropping raw 0 dBFS whooshes on every cut fatigues ears in 10s—reserve SFX for beat shifts.
