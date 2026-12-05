"""Tests for STT engines, plugin registration, privacy_mode Groq blocking, whisper.cpp parsers, and hallucination guards."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from daddykaido.config import AppConfig, BaddyConfig
from daddykaido.errors import LLMError, MediaError
from daddykaido.hear.engines import (
    FakeSTTEngine,
    FasterWhisperEngine,
    GroqSTTEngine,
    build_engine_by_name,
    resolve_stt_engine,
)
from daddykaido.hear.engines.whisper_cpp_engine import parse_srt_fallback, parse_whisper_cpp_json
from daddykaido.hear.guards import apply_transcript_guards, collapse_ngram_loops
from daddykaido.hear.model_manager import ModelManager
from daddykaido.hear.prep import write_mono_wav16k
from daddykaido.llm.registry import ProviderRegistry, ProviderSpec
from daddykaido.llm.vault import KeyVault
from daddykaido.plugins.loader import discover_plugins


def test_stt_plugins_discovered_in_plugin_registry() -> None:
    reg = discover_plugins()
    enabled = reg.enabled_names()
    assert "stt_faster_whisper" in enabled
    assert "stt_whisper_cpp" in enabled
    assert "stt_groq" in enabled


def test_faster_whisper_lazy_check_never_crashes_when_missing(tmp_path: Path) -> None:
    eng = FasterWhisperEngine(model_name="small", models_dir=tmp_path / "empty_models")
    ok, hint = eng.is_available()
    if not ok:
        assert "faster-whisper" in hint or "models download" in hint


def test_whisper_cpp_json_and_srt_parsers() -> None:
    sample_json = {
        "result": {"language": "hi"},
        "transcription": [
            {
                "offsets": {"from": 0, "to": 1400},
                "text": " नमस्ते दोस्तों",
                "tokens": [
                    {"text": "[_BEG_]", "offsets": {"from": 0, "to": 0}, "p": 1.0},
                    {"text": " नमस्ते", "offsets": {"from": 50, "to": 650}, "p": 0.94},
                    {"text": " दोस्तों", "offsets": {"from": 700, "to": 1380}, "p": 0.91},
                ],
            }
        ],
    }
    lang, segs = parse_whisper_cpp_json(sample_json)
    assert lang == "hi"
    assert len(segs) == 1 and [w.text for w in segs[0].words] == ["नमस्ते", "दोस्तों"]

    srt = "1\n00:00:00,100 --> 00:00:01,500\nHello world test\n\n2\n00:00:02,000 --> 00:00:03,000\nSecond line\n"
    srt_segs = parse_srt_fallback(srt, language="en")
    assert len(srt_segs) == 2 and len(srt_segs[0].words) == 3


def test_groq_stt_blocked_by_privacy_mode(tmp_path: Path) -> None:
    wav = write_mono_wav16k(np.zeros(8000, dtype=np.float32), tmp_path / "s.wav")
    vault = KeyVault(tmp_path / "secrets.yaml", environ={})
    vault.add_key("groq", "gsk_ValidDummyKey12345")
    eng = GroqSTTEngine(vault=vault, privacy_mode=True)
    ok, hint = eng.is_available()
    assert ok is False and "privacy_mode" in hint
    with pytest.raises(LLMError) as exc_info:
        eng.transcribe(wav)
    assert "privacy_mode" in exc_info.value.message


def test_groq_stt_verbose_json_and_rate_limit_cooldown_retry(tmp_path: Path) -> None:
    calls = {"n": 0}

    class GroqAudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls["n"] += 1
            if calls["n"] == 1:
                raw_err = b'{"error":"rate limit"}'
                self.send_response(429)
                self.send_header("Retry-After", "0.05")
                self.send_header("Content-Length", str(len(raw_err)))
                self.end_headers()
                self.wfile.write(raw_err)
                return
            body = json.dumps(
                {
                    "language": "en",
                    "text": "Fast cloud words",
                    "words": [
                        {"word": "Fast", "start": 0.0, "end": 0.3},
                        {"word": "cloud", "start": 0.32, "end": 0.65},
                        {"word": "words", "start": 0.68, "end": 1.05},
                    ],
                    "segments": [{"start": 0.0, "end": 1.05, "text": "Fast cloud words", "no_speech_prob": 0.01}],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), GroqAudioHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        wav = write_mono_wav16k(np.zeros(16000, dtype=np.float32), tmp_path / "vo.wav")
        reg = ProviderRegistry([ProviderSpec(id="groq", name="Groq", base_url=f"http://127.0.0.1:{port}/v1")])
        vault = KeyVault(tmp_path / "sec.yaml", environ={})
        vault.add_key("groq", "gsk_SecretGroqKey9999")
        notices: list[str] = []
        eng = GroqSTTEngine(vault=vault, registry=reg, privacy_mode=False, notice_cb=notices.append)
        tr = eng.transcribe(wav)
        assert calls["n"] == 2
        assert [w.text for w in tr.segments[0].words] == ["Fast", "cloud", "words"]
        assert any("Cloud STT Notice" in n for n in notices)
    finally:
        srv.shutdown()
        srv.server_close()


def test_guards_drop_silence_hallucinations_collapse_loops_and_warn(tmp_path: Path) -> None:
    # 3s WAV: active tone 0..1.5s, pure silence 1.5..3.0s
    samples = np.zeros(48000, dtype=np.float32)
    t_arr = np.arange(24000, dtype=np.float32) / 16000.0
    samples[:24000] = 0.3 * np.sin(2.0 * np.pi * 200.0 * t_arr)
    wav = write_mono_wav16k(samples, tmp_path / "guard.wav")

    fake = FakeSTTEngine(
        scripted_words=[
            {"text": "Real", "start": 0.1, "end": 0.5, "probability": 0.95},
            {"text": "speech", "start": 0.55, "end": 1.0, "probability": 0.35},
        ],
        simulate_repetition_loop=True,
        simulate_silence_hallucination=True,
    )
    raw_tr = fake.transcribe(wav)
    guarded, warnings = apply_transcript_guards(raw_tr, samples=samples, sample_rate=16000, noise_floor_db=-65.0)

    all_words = [w.text for seg in guarded.segments for w in seg.words]
    assert "Subscribe" not in all_words  # Silence hallucination dropped
    assert all_words.count("thank") == 1  # 6x "thank you" loop collapsed to 1x
    assert any("silence hallucination" in w for w in warnings)
    assert any("repetition loop" in w for w in warnings)
    assert any("Low ASR confidence" in w for w in warnings)


def test_engine_fallback_resolution_raises_clear_error_when_none_ready(tmp_path: Path) -> None:
    cfg = AppConfig(
        workspace_dir=tmp_path / "ws",
        baddy=BaddyConfig(privacy_mode=True),
    )
    cfg.hear.models_dir = tmp_path / "empty_models"
    cfg.hear.whisper_cpp_bin = "nonexistent_wcpp_binary_xyz"
    vault = KeyVault(tmp_path / "empty_sec.yaml", environ={})
    with pytest.raises(MediaError) as exc_info:
        resolve_stt_engine(None, config=cfg, vault=vault)
    assert exc_info.value.fix_hint


@pytest.mark.slow
def test_real_faster_whisper_when_model_installed() -> None:
    mgr = ModelManager()
    installed = [m.name for m in mgr.list_models() if m.installed]
    if not installed:
        pytest.skip("No local faster-whisper model downloaded")
    eng = FasterWhisperEngine(model_name=installed[0])
    ok, _ = eng.is_available()
    if not ok:
        pytest.skip("faster-whisper optional extra not installed")
