"""Tests for prosody (F0/energy/emphasis), segmentation, TimeMap round-trip, pipeline cache, import_voiceover undo, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from daddykaido.cli import app
from daddykaido.commands import CommandRegistry
from daddykaido.config import AppConfig
from daddykaido.hear.cleanup import (
    build_clean_audio_and_timemap,
    build_cleanup_commands_plan,
    detect_silences_and_breaths,
    tag_filler_words,
)
from daddykaido.hear.engines import FakeSTTEngine
from daddykaido.hear.models import Word
from daddykaido.hear.pipeline import run_hear_pipeline
from daddykaido.hear.prep import SAMPLE_RATE, write_mono_wav16k
from daddykaido.hear.prosody import analyze_prosody
from daddykaido.hear.report import format_analysis_markdown
from daddykaido.hear.segment import (
    build_beats,
    build_sections,
    build_sentences,
    classify_pause,
    compute_analysis_stats,
    rank_cut_candidates,
)
from daddykaido.plugins.events import EventBus
from daddykaido.project.models import Project
from daddykaido.skills import discover_skills

runner = CliRunner()


def _make_prosody_test_audio() -> tuple[np.ndarray, list[Word]]:
    """Create 5.5s 16 kHz signal where word 2 is louder, higher-pitched, and preceded by a pause."""
    sr = SAMPLE_RATE
    samples = np.zeros(int(5.5 * sr), dtype=np.float32)

    def _put_tone(t0: float, t1: float, amp: float, f0: float) -> None:
        i0, i1 = int(t0 * sr), int(t1 * sr)
        t = np.arange(i1 - i0, dtype=np.float32) / float(sr)
        # Fundamental + 2nd harmonic for clear autocorrelation periodicity
        samples[i0:i1] = amp * (0.75 * np.sin(2 * np.pi * f0 * t) + 0.25 * np.sin(2 * np.pi * 2 * f0 * t))

    _put_tone(0.10, 0.45, 0.12, 130.0)   # w1: calm baseline
    _put_tone(0.50, 0.85, 0.12, 135.0)   # w2: calm baseline
    # 0.55s dramatic pause before w3!
    _put_tone(1.40, 2.15, 0.55, 220.0)   # w3: LOUD + HIGH F0 + STRETCHED ("MASSIVE.")
    # 0.90s long silence gap -> triggers section split & cleanup compression
    _put_tone(3.05, 3.45, 0.14, 132.0)   # w4: calm follow-up
    _put_tone(3.50, 3.95, 0.14, 130.0)   # w5: calm outro

    words = [
        Word(id="w1", text="This", start=0.10, end=0.45),
        Word(id="w2", text="is", start=0.50, end=0.85),
        Word(id="w3", text="MASSIVE.", start=1.40, end=2.15),
        Word(id="w4", text="Next", start=3.05, end=3.45),
        Word(id="w5", text="point.", start=3.50, end=3.95),
    ]
    return samples, words


def test_prosody_detects_energy_pitch_and_peaks_emphasis_on_stressed_word() -> None:
    samples, raw_words = _make_prosody_test_audio()
    enriched, intensity = analyze_prosody(raw_words, samples, SAMPLE_RATE, total_duration=5.5)
    assert len(intensity) == 6
    by_id = {w.id: w for w in enriched}
    assert by_id["w3"].energy_db > by_id["w1"].energy_db + 8.0
    assert 190.0 <= by_id["w3"].pitch_hz <= 250.0
    assert by_id["w3"].emphasis > by_id["w1"].emphasis
    assert by_id["w3"].emphasis >= 0.70


def test_segmentation_pause_classes_beats_sections_and_cut_candidates() -> None:
    assert classify_pause(0.08) == "micro"
    assert classify_pause(0.22) == "short"
    assert classify_pause(0.45) == "natural"
    assert classify_pause(0.85) == "long"

    samples, raw_words = _make_prosody_test_audio()
    enriched, intensity = analyze_prosody(raw_words, samples, SAMPLE_RATE, total_duration=5.5)
    sents = build_sentences(enriched)
    assert len(sents) == 2
    beats = build_beats(sents, {w.id: w for w in enriched})
    assert len(beats) >= 2 and beats[0].label == "hook"
    sections = build_sections(beats, enriched)
    assert len(sections) == 2  # Split across the 0.90s long pause
    stats = compute_analysis_stats(enriched, duration=5.5, intensity_1s=intensity)
    assert stats.pause_histogram["long"] >= 1

    cuts = rank_cut_candidates(enriched, sents, sections, stats.average_wpm)
    assert len(cuts) >= 1
    top = cuts[0]
    assert "sentence_end" in top.reasons and "long_pause" in top.reasons
    assert top.min_hold < top.max_hold


def test_cleanup_plan_and_timemap_bidirectional_roundtrip(tmp_path: Path) -> None:
    samples, raw_words = _make_prosody_test_audio()
    raw_words.insert(1, Word(id="w_fil", text="um", start=0.46, end=0.49, source="asr"))
    enriched, _ = analyze_prosody(tag_filler_words(raw_words, "en"), samples, SAMPLE_RATE, total_duration=5.5)
    silences = detect_silences_and_breaths(enriched, samples, SAMPLE_RATE, pause_threshold_s=0.50)
    assert len(silences) >= 1

    plan = build_cleanup_commands_plan(enriched, silences, audio_clip_id="vo_main")
    cmd_names = [step["command"] for step in plan]
    assert "add_marker" in cmd_names
    assert "split_clip" in cmd_names and "ripple_delete" in cmd_names

    clean_wav = tmp_path / "cleaned.wav"
    tmap = build_clean_audio_and_timemap(
        samples, enriched, SAMPLE_RATE, pause_threshold_s=0.50, target_pause_s=0.35, output_wav=clean_wav
    )
    assert clean_wav.is_file()
    assert tmap.cleaned_duration < tmap.original_duration

    # Round-trip inside spoken regions must invert cleanly within <5ms
    for probe_t in (0.20, 1.60, 3.25):
        mapped = tmap.map(probe_t)
        restored = tmap.inverse_map(mapped)
        assert abs(restored - probe_t) < 0.01


def test_pipeline_caching_events_report_budget_and_undoable_import_voiceover(tmp_path: Path) -> None:
    samples, _ = _make_prosody_test_audio()
    vo_wav = write_mono_wav16k(samples, tmp_path / "voice.wav")
    cfg = AppConfig(workspace_dir=tmp_path / "ws")
    cfg.hear.models_dir = tmp_path / "models"

    call_counter = {"runs": 0}

    class CountingFakeEngine(FakeSTTEngine):
        def transcribe(self, *args: object, **kwargs: object) -> object:  # type: ignore[override]
            call_counter["runs"] += 1
            return super().transcribe(*args, **kwargs)  # type: ignore[arg-type]

    fake = CountingFakeEngine(
        scripted_words=[
            {"text": "Why", "start": 0.10, "end": 0.45},
            {"text": "do", "start": 0.50, "end": 0.85},
            {"text": "creators", "start": 1.40, "end": 2.15},
            {"text": "quit", "start": 3.05, "end": 3.45},
            {"text": "early?", "start": 3.50, "end": 3.95},
        ]
    )
    events: list[str] = []
    bus = EventBus()
    bus.on("*", lambda name, _: events.append(name))

    out_dir = tmp_path / "hear_out"
    va1 = run_hear_pipeline(
        vo_wav, script_text="Why do creators quit early?", out_dir=out_dir, config=cfg, stt_engine=fake, event_bus=bus
    )
    assert call_counter["runs"] == 1
    assert "hear.progress" in events and "hear.done" in events
    assert (out_dir / "voice_analysis.json").is_file()
    assert (out_dir / "analysis.md").is_file()

    # Second run hits SQLite ContentCache without invoking STT engine again
    va2 = run_hear_pipeline(
        vo_wav, script_text="Why do creators quit early?", out_dir=out_dir, config=cfg, stt_engine=fake, event_bus=bus
    )
    assert call_counter["runs"] == 1
    assert len(va2.words) == len(va1.words)

    md_text = format_analysis_markdown(va1)
    assert len(md_text) <= 6000 and "Peak Emphasis" in md_text

    # Test import_voiceover command + full undo/redo
    proj = Project(name="VO Import Test")
    cmd = CommandRegistry().create(
        "import_voiceover",
        proj,
        audio_path=str(vo_wav),
        analysis_path=str(out_dir / "voice_analysis.json"),
    )
    res = cmd.execute()
    assert res["ok"] is True
    assert len(proj.assets) == 1
    assert any(t.kind == "audio" and len(t.audio_clips) == 1 for t in proj.tracks)
    assert any(t.kind == "caption" and len(t.captions) >= 1 for t in proj.tracks)
    assert len(proj.markers) >= 2

    cmd.undo()
    assert len(proj.assets) == 0 and len(proj.tracks) == 0 and len(proj.markers) == 0
    cmd.redo()
    assert len(proj.assets) == 1 and len(proj.markers) >= 2


def test_voice_reading_skill_is_loaded() -> None:
    skills = discover_skills()
    assert "voice_reading" in {s.name for s in skills}


def test_cli_hear_end_to_end_doctor_run_show_fix_and_models_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DK_CONFIG_PATH", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("DK_SECRETS_FILE", str(tmp_path / "secrets.yaml"))

    samples, _ = _make_prosody_test_audio()
    vo_wav = write_mono_wav16k(samples, tmp_path / "voice.wav")
    script_file = tmp_path / "script.txt"
    script_file.write_text("Most editors miss this simple hook secret.", encoding="utf-8")
    proj_file = tmp_path / "my.json"
    out_dir = tmp_path / "out"

    r_doc = runner.invoke(app, ["hear", "doctor", "--json"])
    assert r_doc.exit_code == 0 and json.loads(r_doc.stdout)["ok"] is True

    r_models = runner.invoke(app, ["models", "list", "--json"])
    assert r_models.exit_code == 0 and len(json.loads(r_models.stdout)["models"]) == 5

    r_hear = runner.invoke(
        app,
        [
            "hear",
            str(vo_wav),
            "--script",
            str(script_file),
            "--engine",
            "fake",
            "--clean-silence",
            "--project",
            str(proj_file),
            "--out",
            str(out_dir),
            "--json",
        ],
    )
    assert r_hear.exit_code == 0, r_hear.stdout
    hear_payload = json.loads(r_hear.stdout)
    assert hear_payload["ok"] is True
    assert proj_file.is_file()
    analysis_json = out_dir / "voice_analysis.json"
    assert analysis_json.is_file() and (out_dir / "analysis.md").is_file()

    r_show = runner.invoke(app, ["hear", "show", str(analysis_json), "--json"])
    assert r_show.exit_code == 0 and "Overview" in json.loads(r_show.stdout)["markdown"]

    va_raw = json.loads(analysis_json.read_text(encoding="utf-8"))
    first_wid = va_raw["words"][0]["id"]
    corr_file = tmp_path / "corrections.json"
    corr_file.write_text(json.dumps({first_wid: "Nearly"}), encoding="utf-8")

    r_fix = runner.invoke(app, ["hear", "fix", str(analysis_json), str(corr_file), "--json"])
    assert r_fix.exit_code == 0
    va_after = json.loads(analysis_json.read_text(encoding="utf-8"))
    assert va_after["words"][0]["text"] == "Nearly"
