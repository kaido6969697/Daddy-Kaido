---
name: hook_review
description: First-3-seconds visual hook evaluation criteria for scroll-stopping retention and clarity.
tags: [qa, hooks, retention, opening, shorts]
applies_to: [all, shorts, reels, tiktok, youtube]
priority: 90
---
### First-3-Seconds Scroll-Stop Mandate
- **Immediate Visual Motion:** Frame 1 (`0.0s`) must open with kinetic energy (`push_in`, `pull_out`, or crisp
  subject action)—never hold a flat, static wide shot across the entire first **`3.0s`** hook window.
- **Concrete Stake Visualization:** Pair the opening spoken claim or statistic with an unmistakable visual
  metaphor, archival proof frame, or high-contrast `number_counter` card within the first **`1.8s–2.2s`**.
- **Clean Focal Hierarchy:** Avoid cluttered crowd scenes or tiny unreadable details in Shot 1; mobile viewers
  decide within **`1.5 seconds`** whether the subject matches the spoken promise.

### Hook Failure Modes to Flag (`weak_hook`)
- **Static Dead Start:** `shot_001` lasts `> 3.0s` with `static` camera motion and zero pattern-interrupt cut.
- **Low-Contrast Opening:** Murky underexposed footage (`mean_luma < 35`) or washed-out highlights hiding the
  hook caption card on mobile screens.
- **Generic Wallpaper B-Roll:** Vague office handshakes or abstract clouds that fail to anchor the spoken hook.

### High-Gain Hook Repairs
1. Add purposeful `push_in` camera motion or split an overlong opening shot at the first spoken emphasis beat.
2. Swap generic B-roll for a concrete close-up metaphor or bold `number_counter` / `text_card` proof slate.
3. Ensure the hook emphasis marker triggers a subtle `-12 dB` accent hit without masking the first spoken word.
