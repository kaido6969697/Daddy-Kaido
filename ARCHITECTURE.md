# Daddy Kaido — System Architecture

Daddy Kaido is deterministic, plain-text-operable, with zero global mutable state and strict module boundaries (every Python module ≤300 lines, skills 25–30 lines).

---

## 1. Module Map (Phases 1–6 — `v0.6.0`)

```text
src/daddykaido/
├── __init__.py          # v0.6.0, UTF-8 console & emoji fallback
├── errors.py            # JSON-serializable errors (QAError, NoVisionProviderError, Hunt*, Render*, QC*)
├── config.py            # AppConfig (contact, monetized, baddy, hear, hunt, render, qa) + DK_* overrides
├── logging_setup.py     # Rich stderr + JSONL + SecretRedactor
├── project/             # Pydantic Project (assets, tracks, export), IO, validator
├── commands/            # 24 undoable commands (+ qa_rollback, qa_lock_shot, qa_unlock_shot)
├── plugins/             # EventBus, plugin.yaml (46 plugins, 7 categories)
├── skills/              # Markdown skills (20 skills, 25–30 lines each)
├── llm/                 # ProviderRegistry (24+), KeyVault, adapters (LLMImage vision), Baddy, Hub
├── hear/                # Phase 2 "Kaan" — Transcript + TimeMap
├── brain/               # Phase 3 "Dimaag" — Blueprint + Shot Plans
├── hunt/                # Phase 4 "Hunter" — Policy + Search + Library + Credits
├── render/              # Phase 5 "Haath" — Segment cache + captions + audio + QC Gates (9)
├── qa/                  # Phase 6 "Aankhein" — Deterministic inspectors + vision judge + score + fix loop + variants + release
│   ├── config_models.py # QAConfig, QAScoreWeightsConfig, QAInspectThresholdsConfig
│   ├── models.py        # Issue, ShotVerdict, FixAction (16-action closed vocab), VideoScore, sanitize_untrusted_text
│   ├── versions.py      # SnapshotStore (v1..vN) + hunt_state + render_plan_hash + diff
│   ├── locks.py         # LockSet (locked_shots/styles never touched)
│   ├── feedback.py      # QAFeedbackStore (rejected assets, approvals, fix outcomes, calibration scores)
│   ├── budget.py        # QABudgetTracker (max_iters/calls/images/minutes + pre-flight estimate)
│   ├── inspect/         # 7 deterministic inspectors + frames + report (inspection.json/md)
│   ├── vision/          # prep (grid/montage), judge (batched LLMImage + caching), consistency, editor_review, calibrate
│   ├── score.py         # compute_video_score (0–100, per-shot, weight renormalization when vision off)
│   ├── fix/             # vocabulary (16 actions), planner (deterministic + LLM), guard (locks/caps), executor
│   ├── journal.py       # QAJournal (qa_journal.md + qa_summary.json)
│   ├── loop.py          # run_qa_loop (dirty-shot re-judge, rollback, plateau, budget, Ctrl+C safe)
│   ├── variants.py      # plan_and_run_variants (hook|pace|style|music, LLM or deterministic recipes)
│   ├── release.py       # run_release_check (QC + credits + blockers + score → release_report.md/json)
│   └── commands.py      # qa_rollback/lock/unlock undoable commands
├── media/               # FFmpeg wrapper (numpy-only), probe, smoke_render
├── storage/             # SQLite (assets, hunt_state, qa_* tables)
└── cli*.py              # Typer CLIs (cli_qa, cli_qa_variants, cli_render, cli_hunt, etc.)
```

## 2. Phase 5 Segment Architecture

Isolated per-shot segment rendering (SHA-256 cache), overlap-only xfade transitions, and final master audio+video mux (`-14 LUFS`, `-1 dBTP`).

## 3. Phase 6 "Aankhein" (Eyes) Handoff

- **Inputs:** `render_plan.json`, `render_report.json`, `contact_sheet.jpg`, `shot_thumbs/`, proxy MP4, `credits/`.
- **Deterministic Inspect (always):** 7 inspectors (technical, watermark, color, captions, pacing, audio, QC) → `inspection.json/md`.
- **Vision Judge (optional):** Contact grids (`≤768px, q70, ≤6 tiles`) via `BaddyEngine` vision providers; graceful degrade when `vision_mode=off` or `privacy_mode=true` (local-only). Prompt-injection defense: frame text = untrusted data, sanitized before prompts.
- **Score:** `compute_video_score` with renormalized weights when `visual_relevance` not assessed.
- **Fix Loop:** `FixAction` closed vocabulary (16 actions) → guard (`locks.json` + 25% cap + budget) → executor → dirty-shot incremental re-inspect → rollback on regression → `qa_journal.md`.
- **Variants & Release:** `variants.py` A/B ranking and `release.py` gate (`release_report.md/json`).
- **Artifacts:** `qa/inspection.json`, `qa/qa_journal.md`, `qa/qa_summary.json`, `release/release_report.json`, `snapshots/vN.json`.

## 4. Phase 7 Studio Dashboard (`src/daddykaido/ui/`)

Interactive timeline, candidate gallery, waveform/LUFS meter, contact-sheet viewer, live Providers Hub. Phase 6 exposes `run_qa_loop`, `plan_and_run_variants`, `run_release_check` as stable Python APIs for the UI.
