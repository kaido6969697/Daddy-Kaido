---
name: shot_planning
description: Concrete rules for shot duration, cut-candidate alignment, query crafting, camera motion, and type variety.
tags: [shots, queries, b-roll, variety, camera, planning]
applies_to: [all, shorts, reels, tiktok, youtube, documentary]
priority: 97
---
### Hard Shot Timing & Cut Alignment Rules
- **Snap to Real Speech Boundaries:** Every shot `start` and `end` must land within **150 ms** of a `CutCandidate` (`sentence_end`,
  `breath`, `long_pause`, `emphasis_drop`, or `topic_shift`) with **0.0s gaps and 0.0s overlaps** across the full voiceover.
- **Duration Targets:** Short-form (`9:16`): average **1.8s – 3.5s** (hard bounds **0.8s – 6.0s**). Long-form (`16:9`): average
  **3.0s – 6.0s** (hard bounds **1.2s – 10.0s**). Shot 1 must create a visual pattern interrupt within **2.0s**.

### Stock Search Query Rules (English Only — Even for Hindi/Hinglish VO)
- **2 to 5 Concrete English Words:** Describe *visible objects + physical action + lighting/framing* (e.g., `"hands counting crisp banknotes"`,
  `"aerial cargo ship stormy ocean"`). Never use abstract words (`"success"`, `"mindset"`, `"nice"`, `"beautiful"`, `"person"`).
- **Zero Brands or Living Celebrities:** Never put trademarked brands or famous people in stock queries; for real historical or
  named public figures, choose `archive_photo` or `text_card`—never fabricate a lookalike stock person.
- **Always Supply 3 Ranked Alternates + Negative Keywords:** Broaden each alternate (`specific action` -> `wider environment` ->
  `symbolic object`) and exclude mismatches (`cartoon, watermark, blurry, text overlay`).

### Visual Variety & Motion Cadence
- **Break Streaks:** Never place **more than 2 consecutive shots** of the same `shot_type`, and **never repeat a primary query**.
- **Match Motion to Prosody:** Calm setup = `drift` or `static`; high emphasis (`>= 0.72`) = `push_in`; reveal/context = `pull_out` or `pan_right`.
- **Producer Routing:** Assign `produced_by="asset_hunter"` for stock/archive media and `produced_by="render_engine"` for maps, counters, quotes, and cards.
