---
name: licensing_basics
description: Plain-language media licensing rules for automated video editing (not legal advice).
tags: [licensing, copyright, attribution, asset_hunter, compliance]
applies_to: [general, documentary, history, science, finance, motivational, tech, crime, kids]
priority: 95
version: "1.0"
---
# Media Licensing Basics for Autonomous Video Editing

> **Note:** This skill summarizes operational licensing rules for Daddy Kaido and is **not legal advice**.

- **Why ND and NC Are Always Blocked:**
  - Video editing crops, trims, grades, and synchronizes footage to voiceover, creating a **derivative work** (blocking `CC-BY-ND`).
  - Monetized channels and client edits are **commercial uses** (blocking `CC-BY-NC`, `CC-BY-NC-SA`, and `CC-BY-NC-ND`).
- **Safe Default (`strict` Policy):**
  - Allow `CC0`, `Public Domain` (`PDM`, US-Gov/NASA), `Pexels License`, `Pixabay Content License`, and `CC-BY` (with full credit).
- **Share-Alike (`relaxed` Policy Only):**
  - `CC-BY-SA` requires distributing your finished composite video under a compatible Share-Alike license; keep it off unless opted in.
- **Unknown Means Denied:**
  - Missing, ambiguous, `"fair use"`, `"GFDL"`, or `"All Rights Reserved"` strings are rejected before ranking or download.
- **Source Terms & Attribution:**
  - Never hotlink Pixabay or Pexels URLs: always download local files and cache Pixabay API responses for at least 24 hours.
  - Record license ID, URL, creator, source page URL, and `retrieved_at` for every asset.
  - Fail `credits build` immediately if any `attribution_required` asset lacks creator metadata.
