---
name: shot_variety
description: Five-shot coverage sequencing, focal-length alternation, scale jumps, and B-roll matching.
tags: [b-roll, shots, framing, composition, visual-storytelling]
applies_to: [all, documentary, youtube, shorts, explainer]
priority: 85
---
### Shot Scale & The 30-Degree / 20%-Scale Rule
- Never cut between two shots of nearly identical framing and focal length; change scale by **>= 20%**
  (e.g., `1.00x` wide -> `1.22x` medium-close) or angle by **>= 30 degrees** to prevent accidental jump cuts.
- **Five-Shot Narrative Sequence:** Rotate across **(1) Extreme Close-Up (hands/detail)**, **(2) Close-Up
  (reaction)**, **(3) Wide Establishing**, **(4) Over-the-Shoulder / POV**, and **(5) Low/Tracking Angle**.
- **Motion Pairing:** Match motion vectors across cuts—follow a slow `1.00x -> 1.12x` push-in with either
  a lateral pan or a crisp static detail shot rather than four identical center zooms in a row.

### Semantic B-Roll Matching Rules
- **Literal vs. Metaphorical Balance:** Use **70% concrete literal visuals** (showing the exact object,
  interface, place, or action spoken in the voiceover) and **30% atmospheric visuals** for abstract mood.
- **Color & Aspect Consistency:** Normalize mixed stock footage to a unified color grade (`StyleBible.grade`).
  When reframing 16:9 clips into 9:16, offset `transform.x` onto the subject instead of center-cropping faces.

### Common Beginner Mistakes to Avoid
1. **Generic corporate stock:** Avoid cliché handshakes, blank whiteboards, or spinning globes—select
   tactile, specific close-ups with real lighting contrast.
2. **Over-scaling low-res clips:** Never scale an asset past **`1.35x`** of its native pixel height.
3. **Camera-wobble tails:** Trim the first and last **0.20s** of raw stock clips where operators settle framing.
