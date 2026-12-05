"""Tests for Phase-2 audio prep (loudness, clipping, chunks, merge), hardware profile, and model manager."""

from __future__ import annotations

import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from daddykaido.errors import MediaError
from daddykaido.hear.hardware import detect_hardware
from daddykaido.hear.model_manager import MODEL_CATALOG, ModelManager
from daddykaido.hear.prep import (
    SAMPLE_RATE,
    AudioChunkSpec,
    measure_audio_metrics,
    merge_chunk_words,
    prepare_analysis_audio,
    split_audio_chunks,
    write_mono_wav16k,
)
from daddykaido.media import run_ffmpeg


def _synth_tone_bursts(
    sample_rate: int = SAMPLE_RATE,
    amplitude: float = 0.25,
    freq_hz: float = 220.0,
    bursts: list[tuple[float, float]] | None = None,
    total_dur: float = 4.0,
) -> np.ndarray:
    """Generate synthetic 16 kHz tone bursts separated by silence."""
    n = int(round(total_dur * sample_rate))
    buf = np.zeros(n, dtype=np.float32)
    spans = bursts or [(0.2, 1.2), (2.0, 3.2)]
    for s0, s1 in spans:
        i0 = int(round(s0 * sample_rate))
        i1 = min(n, int(round(s1 * sample_rate)))
        t = np.arange(i1 - i0, dtype=np.float32) / float(sample_rate)
        buf[i0:i1] = amplitude * np.sin(2.0 * np.pi * freq_hz * t)
    return buf


def test_hardware_detection_recommends_valid_model_and_compute() -> None:
    profile = detect_hardware()
    assert profile.cpu_cores >= 1
    assert profile.ram_gb > 0
    assert profile.recommended_model in MODEL_CATALOG
    assert profile.recommended_compute_type in ("int8", "float16")
    assert "core" in profile.summary_note


def test_measure_audio_metrics_normal_vs_clipping(tmp_path: Path) -> None:
    clean_samples = _synth_tone_bursts(amplitude=0.25, total_dur=3.0)
    clean_wav = write_mono_wav16k(clean_samples, tmp_path / "clean.wav")
    clean_info = measure_audio_metrics(clean_samples, SAMPLE_RATE, clean_wav, clean_wav)
    assert abs(clean_info.duration - 3.0) < 0.02
    assert clean_info.clipping_detected is False
    assert clean_info.noise_floor_db < -50.0
    assert -35.0 <= clean_info.integrated_lufs <= -10.0

    clipped_samples = _synth_tone_bursts(amplitude=1.25, total_dur=2.0)
    clipped_samples = np.clip(clipped_samples, -1.0, 1.0)
    clip_wav = write_mono_wav16k(clipped_samples, tmp_path / "clipped.wav")
    clip_info = measure_audio_metrics(clipped_samples, SAMPLE_RATE, clip_wav, clip_wav)
    assert clip_info.clipping_detected is True
    assert clip_info.peak_db >= -0.1


def test_prepare_analysis_audio_keeps_original_untouched(tmp_path: Path) -> None:
    orig = tmp_path / "orig_voice.wav"
    samples = _synth_tone_bursts(amplitude=0.3, total_dur=2.5)
    write_mono_wav16k(samples, orig)
    orig_bytes = orig.read_bytes()

    asr_wav, decoded, info = prepare_analysis_audio(orig, tmp_path / "work")
    assert orig.read_bytes() == orig_bytes
    assert asr_wav.is_file()
    assert len(decoded) == len(samples)
    assert info.sample_rate == SAMPLE_RATE and info.channels == 1


def test_split_audio_chunks_and_merge_without_duplicate_words(tmp_path: Path) -> None:
    samples = _synth_tone_bursts(total_dur=12.0)
    chunks = split_audio_chunks(samples, tmp_path / "chunks", chunk_seconds=6.0, overlap_seconds=2.0)
    assert len(chunks) == 3
    assert chunks[0].offset_seconds == 0.0
    assert chunks[1].offset_seconds == 4.0

    # Simulate seam word "hello" appearing near 5.1s in both chunk 0 (at local 5.1s) and chunk 1 (at local 1.1s)
    c0_words = [
        {"text": "first", "start": 1.0, "end": 1.5, "probability": 0.95},
        {"text": "seamword", "start": 5.05, "end": 5.45, "probability": 0.92},
    ]
    c1_words = [
        {"text": "seamword", "start": 1.05, "end": 1.45, "probability": 0.93},
        {"text": "middle", "start": 2.5, "end": 3.0, "probability": 0.96},
    ]
    c2_words = [
        {"text": "ending", "start": 2.2, "end": 2.8, "probability": 0.97},
    ]
    merged = merge_chunk_words([(chunks[0], c0_words), (chunks[1], c1_words), (chunks[2], c2_words)])
    texts = [w["text"] for w in merged]
    assert texts.count("seamword") == 1
    assert texts == ["first", "seamword", "middle", "ending"]


def test_model_manager_list_download_resume_delete_and_offline_error(tmp_path: Path) -> None:
    file_blobs = {
        "config.json": b'{"model":"tiny"}',
        "model.bin": b"0123456789ABCDEF" * 64,
        "tokenizer.json": b'{"tok":1}',
        "vocabulary.txt": b"hello\nworld\n",
    }

    class ModelHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            fname = self.path.rsplit("/", 1)[-1]
            data = file_blobs.get(fname, b"data")
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                offset = int(rng.split("=")[1].rstrip("-"))
                slice_data = data[offset:]
                self.send_response(206)
                self.send_header("Content-Length", str(len(slice_data)))
                self.end_headers()
                self.wfile.write(slice_data)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ModelHTTPHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        models_dir = tmp_path / "models"
        mgr = ModelManager(models_dir=models_dir, hf_base_url=f"http://127.0.0.1:{port}")
        assert all(not m.installed for m in mgr.list_models())

        # Pre-seed a partial .part file to test HTTP 206 Range resume
        tiny_dir = models_dir / "tiny"
        tiny_dir.mkdir(parents=True)
        (tiny_dir / "model.bin.part").write_bytes(file_blobs["model.bin"][:32])

        notices: list[str] = []
        mgr.download("tiny", notice_cb=notices.append)
        assert mgr.is_installed("tiny") is True
        assert (tiny_dir / "model.bin").read_bytes() == file_blobs["model.bin"]
        assert any("offline" in n.lower() for n in notices)

        assert mgr.delete("tiny") is True
        assert mgr.is_installed("tiny") is False
    finally:
        srv.shutdown()
        srv.server_close()

    # Offline error check with actionable fix_hint
    offline_mgr = ModelManager(models_dir=tmp_path / "offline_models", hf_base_url="http://127.0.0.1:9")
    with httpx.Client(timeout=0.5) as short_client:
        with pytest.raises(MediaError) as exc_info:
            offline_mgr.download("tiny", http_client=short_client)
        assert "daddykaido models download" in exc_info.value.fix_hint


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_lavfi_generated_tone_bursts_ebur128_and_silence(tmp_path: Path) -> None:
    wav_file = tmp_path / "lavfi_bursts.wav"
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=300:duration=1.0",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.9",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=300:duration=1.0",
            "-filter_complex",
            "[0:a][1:a][2:a]concat=n=3:v=0:a=1",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(wav_file),
        ]
    )
    _, samples, info = prepare_analysis_audio(wav_file, tmp_path / "prep_out")
    assert info.duration >= 2.8
    assert len(samples) > 40000
