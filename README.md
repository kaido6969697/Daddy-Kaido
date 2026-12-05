# Daddy Kaido — Autonomous AI Video Editing Engine

**Zero telemetry.** 100% free and open-source. Nothing is ever sent anywhere except your own chosen LLM and asset-source calls.

Daddy Kaido turns a voiceover into a finished video: hear → brain → hunt → render → QA → publish, all locally if you wish.

## Quick Start
```bash
pip install "daddykaido[studio]"
daddykaido setup
daddykaido studio --open          # add LLM keys in Providers Hub
daddykaido make voice.mp3 --script script.txt --format short --variants 2
```

## What You Get
Pack at `outputs/<project>/`: `final.mp4`, `variants/`, `thumbnails/`, `metadata.json`, `title_options.md`, `description.txt`, `credits.txt`, `chapters.txt`, `release_report.md`, `make_report.md`, `qa_journal.md`, `project.json`, `shot_plan.json`.

## Privacy
- Baddy failover never leaks keys (masked only).
- Debug bundle redacts secrets.
- Offline: use `fake` engines + local STT.

See `docs/` for full guides. License: MIT.
