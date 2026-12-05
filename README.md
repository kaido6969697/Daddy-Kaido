# Daddy Kaido

**Daddy Kaido** (`daddykaido`) is a 100% free, open-source, autonomous AI-operated video editing engine written in Python 3.10+.

Its architecture is built from the ground up so **any AI agent or human** can inspect, edit, validate, and render video timelines using plain JSON project files, a transactional command API, and a structured CLI—backed by **Baddy** (`Yes 🫦 Daddy`), an instant multi-provider free-LLM failover and parallel hedging hub.

> **Current Release:** Phase 1 of 7 — *The Foundation + The LLM Hub*

---

## Key Features (Phase 1)

- **Plain-Text JSON Project Format (`Project`):** Frame-snapped timelines, assets with license provenance, video/audio/caption/overlay tracks, keyframes, effects, transitions, markers, and a `StyleBible`. Atomic writes with automatic 10-backup rotation.
- **Transactional Command Engine:** 15 undoable/redoable editing commands (`add_track`, `add_clip`, `trim_clip`, `split_clip`, `move_clip`, `delete_clip`, `ripple_delete`, `set_keyframe`, `apply_effect`, `remove_effect`, `add_transition`, `add_caption_block`, `set_audio_gain`, `add_marker`, `set_style`), plus all-or-nothing batch execution (`--dry-run`) and machine-readable JSON schema discovery.
- **Fault-Tolerant Plugin & Editorial Skill Systems:** Manifest-validated FFmpeg filter plugins (`fade_transition`, `zoom_effect`, `basic_captions`) where a broken plugin never crashes the engine, paired with 5 real-world editorial Markdown skills (`hooks`, `pacing`, `captions`, `audio_mixing`, `shot_variety`).
- **Providers Hub + "Baddy" (`Yes 🫦 Daddy`) Failover Engine:** Data-driven registry of 24+ cloud and local LLM endpoints (`groq`, `google_ai_studio`, `openrouter`, `cerebras`, `mistral`, `nvidia_nim`, `github_models`, `ollama`, `lm_studio`, `llamacpp`, plus custom endpoints), `0600` secret vault with strict log redaction, `<50ms` failover switching, parallel request hedging, proactive `x-ratelimit-remaining` routing, `privacy_mode`, and `never_stop` cooldown recovery.
- **Media Probing, Storage & Smoke Render:** Cross-platform `ffmpeg`/`ffprobe` wrapper, SQLite asset/license & run store, SHA-256 content cache, and end-to-end H.264/AAC MP4 smoke renderer.

---

## 5-Step Quickstart

### Step 1 — Install Daddy Kaido & FFmpeg
Ensure Python 3.10+ and `ffmpeg`/`ffprobe` are installed on your system, then install the package:

```bash
pip install -e .
daddykaido doctor
```

### Step 2 — Launch the Providers Hub
Run `daddykaido` with no arguments. When no API keys are configured yet, Daddy Kaido automatically opens the **Providers Hub** showing free-tier options, card requirements, and data-training warnings:

```bash
daddykaido
```

### Step 3 — Add Your First Free API Key
Grab a free API key (for example from [Groq Console](https://console.groq.com/keys) or [Google AI Studio](https://aistudio.google.com/apikey)—no credit card required; always check the provider's page for current free-tier limits) and add it to your local `0600` vault:

```bash
daddykaido providers add-key groq YOUR_GROQ_API_KEY
daddykaido providers test groq
```

### Step 4 — Turn `Yes 🫦 Daddy` (Baddy) ON & Test Failover
Enable Baddy so requests automatically fail over, hedge slow responses, and recover across your configured providers:

```bash
daddykaido baddy on
daddykaido llm ask "Write a 2-sentence faceless video hook about deep-sea cables."
```

### Step 5 — Create, Edit, Validate & Summarize a Project
Create a new 9:16 vertical project, inspect available commands, validate, and print an AI-friendly timeline summary (add `--json` to any command for structured automation):

```bash
daddykaido new-project my_edit.json --name "Deep Sea Hook"
daddykaido validate my_edit.json
daddykaido summary my_edit.json
```

---

## Documentation

- [`ARCHITECTURE.md`](ARCHITECTURE.md) — Module breakdown and exact extension seams for Phases 2 through 7.
- [`AGENT_GUIDE.md`](AGENT_GUIDE.md) — Step-by-step operating manual written specifically for autonomous AI agents.
- [`config.example.yaml`](config.example.yaml) — Annotated configuration reference.
