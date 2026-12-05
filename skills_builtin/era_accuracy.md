---
name: era_accuracy
description: Historical, cultural, and contextual anachronism detection rules for documentary and story edits.
tags: [qa, era_accuracy, history, documentary, fact_check]
applies_to: [all, documentary, history, finance, youtube, shorts]
priority: 87
---
### Anachronism & Context Verification (`era_mismatch`)
- **Modern Tech in Historical Beats:** Flag `era_mismatch` whenever pre-1990s narration is paired with modern
  smartphones, flat-screen monitors, LED streetlamps, contemporary cars, or glass curtain-wall skyscrapers.
- **Wardrobe, Currency & Signage:** Check clothing silhouettes, banknotes, vehicle plates, and street signs
  against the story's stated decade and geography so archival beats feel authentic.
- **Color vs Archival Texture:** When a beat depicts pre-1950 events, prefer authentic `archive_photo` or
  sepia/monochrome archival footage over neon-lit modern stock reenactments.

### Cultural & Niche Authenticity
- **Geographic Fit:** Match architectural cues, landscapes, and transit visuals to the spoken region rather
  than defaulting to mismatched suburban stock clips.
- **Finance & Science Rigor:** Replace gimmicky 3D crypto coins or sci-fi holograms with tactile physical
  anchors (vault doors, laboratory optics, printed ledgers, or clean `simple_diagram` cards).

### Repair Strategy for Era Mismatches
1. **Targeted `rehunt_shot`:** Rewrite `queries` using era-specific nouns (`"1920s vintage steam locomotive"`,
   `"antique brass telegraph"`, `"archival monochrome factory"`), excluding the rejected modern asset ID.
2. **Procedural Fallback:** When authentic free stock for a niche historical moment does not exist, switch to
   `replace_with_generated` (`quote_card`, `location_card`, or `text_card`) in `StyleBible` typography.
