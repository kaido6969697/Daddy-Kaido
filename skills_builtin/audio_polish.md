---
name: audio_polish
description: Voiceover clarity chain, sidechain music ducking, SFX restraint, and two-pass EBU R128 mastering.
tags: [audio, mastering, loudnorm, ducking, sfx, voiceover]
applies_to: [all, shorts, reels, tiktok, youtube]
priority: 91
---
### Voiceover Clarity & Sync Preservation
- **Dialogue First:** Roll off sub-bass rumble with an **80 Hz high-pass filter**, apply gentle **3:1 dynamic
  compression** (`12ms` attack, `140ms` release), and engage narrow 6.5 kHz de-essing only when sibilant.
- **Zero Drift Tolerance:** Keep audio and video streams locked within **`< 40ms`** at `48 kHz` stereo; when
  Phase 2 breath/filler cuts are active, project cues through `TimeMap` anchors and hold **`+0.5s`** at the end.

### Musical Bed & Sidechain Ducking
- **Seamless Bed Loops:** Loop shorter mood beds with **`1.0s - 1.5s` equal-power (`qsin`) crossfades** plus
  clean **`0.35s` fade-in** and **`0.85s` fade-out** envelopes so cuts never click.
- **Sidechain Ducking:** Set the music bed at **`-16 dB`** nominal and duck **`10 to 14 dB`** via
  `sidechaincompress` (`20ms` fast attack so consonants stay crisp, `400ms` smooth release across micro-pauses).

### SFX Restraint & Two-Pass Loudness Mastering
- **SFX Spacing Rule:** Tuck transition whooshes **`80ms` ahead** of visual cuts at **`-12 dB`** relative to
  speech, strictly enforcing **at most 1 SFX event per `1.5s`** so effects punctuate rather than clutter.
- **Two-Pass Linear Loudnorm:** Measure integrated loudness in Pass 1 and apply `loudnorm` (`linear=true`) +
  brickwall `alimiter` in Pass 2 to hit **`-14.0 LUFS` (`+/- 1.0 LU`)** and **`<= -1.0 dBTP`** verified by `ebur128`.
- **Commercial License Hygiene:** Refuse unlabeled local audio and block non-commercial APIs when `monetized`.
