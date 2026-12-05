# Daddy Kaido — Autonomous AI Agent Operating Guide

This guide is written **directly for AI coding/editing agents** operating Daddy Kaido (`v0.6.0`) via CLI or Python API. Every operation is deterministic, plain-text JSON, and self-describing.

---

## Golden Rules for AI Agents

1. **Always pass `--json` on CLI calls.** Every `daddykaido` subcommand returns structured JSON (`{"ok": true, ...}` on success, or `{"ok": false, "error": {"error_code": "...", "message": "...", "fix_hint": "..."}}` on failure).
2. **Never guess command arguments.** Discover all 24 undoable commands (`import_voiceover`, `apply_shot_plan`, `resolve_asset`, `swap_asset`, `set_export`, `render_project`, `qa_rollback`, `qa_lock_shot`, `qa_unlock_shot`) via `daddykaido commands --json`.
3. **Follow the pipeline order: `hear` -> `brain plan` -> `hunt` -> `render`.** Never invent timestamps, never scrape websites, and never hotlink remote URLs.
4. **Enforce strict commercial & attribution safety.** Leave license policy on `--policy strict` and `monetized: true` unless the user explicitly instructs otherwise. Freesound is disabled by default and blocked when `monetized: true`; unlabeled local audio is refused unless explicitly marked owned.
5. **Iterate fast with `--draft`, `--shots`, and `--range`.** Use `daddykaido render plan` before rendering, `--draft` (`draft_540`) during iterative previewing, and segment caching so single-shot edits re-render in sub-seconds.

---

## Step-by-Step Autonomous Workflow (Phases 1 -> 2 -> 3 -> 4 -> 5)

### Step 1 — Check System, FFmpeg Capabilities, Fonts & Sources
```bash
daddykaido doctor --json
daddykaido render doctor --json
daddykaido export presets --json
daddykaido fonts list --json
daddykaido sources list --json
```
*(Optional: install curated SIL Open Font License Latin/Devanagari fonts with `daddykaido fonts install noto_sans_devanagari --json`.)*

### Step 2 — Analyze the Voiceover (`daddykaido hear`)
```bash
daddykaido hear voice.mp3 \
  --script script.txt \
  --project workspace/edit_01.json \
  --out workspace/hear_01 \
  --json
```

### Step 3 — Plan Story, Style & Shots (`daddykaido brain plan`)
```bash
daddykaido brain plan workspace/hear_01/voice_analysis.json \
  --niche finance \
  --brief "Fast, high-contrast visual metaphors with proof counters" \
  --format short \
  --project workspace/edit_01.json \
  --out workspace/brain_01 \
  --json
```

### Step 4 — Hunt Visual & Audio Assets (`daddykaido hunt` & `daddykaido audio hunt`)
```bash
daddykaido hunt workspace/brain_01/shot_plan.json \
  --project workspace/edit_01.json \
  --policy strict \
  --out workspace/hunt_01 \
  --json

daddykaido audio hunt workspace/edit_01.json \
  --mood documentary \
  --json
```
*(For 100% offline deterministic runs, pass `--sources fake` to `hunt`; `audio hunt` automatically synthesizes seedable CC0 procedural mood beds and SFX when no licensed `local_pack` match exists.)*

### Step 5 — Inspect `RenderPlan`, Render Platform MP4 & Verify QC Gates (`daddykaido render`)

### Step 6 — QA Inspect, Auto-Fix Loop, Variants & Release Gate (`daddykaido qa` — Phase 6 "Aankhein")
```bash
# Deterministic inspection (always runs, zero API cost)
daddykaido qa inspect workspace/edit_01.json --video workspace/out/final.mp4 --json
daddykaido qa score workspace/edit_01.json --video workspace/out/final.mp4 --json

# Budgeted auto-re-edit loop (journal + snapshots + rollback)
daddykaido qa loop workspace/edit_01.json --vision auto --max-iters 3 --json
# Artifacts: workspace/qa/<project_id>/qa_journal.md, qa_summary.json, snapshots/vN.json

# Snapshot diff / rollback / locks
daddykaido qa diff workspace/edit_01.json --v1 v1 --v2 v2 --json
daddykaido qa rollback workspace/edit_01.json v1 --json
daddykaido qa lock workspace/edit_01.json shot_001 --json

# A/B variants (hook|pace|style|music)
daddykaido variants run workspace/edit_01.json --axes hook,pace --json

# Release gate (QC + credits + blockers + target score)
daddykaido release check workspace/edit_01.json --video workspace/out/final.mp4 --json

# Synthetic calibration benchmark (6 FFmpeg lavfi frames, no network)
daddykaido qa calibrate --json
```

### Step 7 — Inspect `RenderPlan`, Render Platform MP4 & Verify QC Gates (`daddykaido render` legacy alias)
1. Inspect the exact `RenderPlan` IR (segments, speed strategies, transitions, captions, polish rules) before running FFmpeg:
   ```bash
   daddykaido render plan workspace/edit_01.json --preset shorts_1080p --json
   ```
2. Run a fast 540p iteration draft or targeted shot/time-window preview:
   ```bash
   daddykaido render workspace/edit_01.json --out workspace/out/draft.mp4 --draft --json
   daddykaido render workspace/edit_01.json --out workspace/out/hook.mp4 --range 0:10 --draft --json
   daddykaido render workspace/edit_01.json --out workspace/out/fix.mp4 --shots shot_001,shot_002 --draft --json
   ```
3. Render the final mastered platform MP4 (`shorts_1080p`, `youtube_1080p`, or `youtube_4k`) with automatic 9-gate QC verification, `contact_sheet.jpg`, `shot_thumbs/`, 540p review proxy, and `credits/`:
   ```bash
   daddykaido render workspace/edit_01.json \
     --out workspace/out/final.mp4 \
     --preset shorts_1080p \
     --json
   ```
4. Re-run standalone QC checks on any MP4 at any time:
   ```bash
   daddykaido render qc workspace/out/final.mp4 --strict --json
   ```
