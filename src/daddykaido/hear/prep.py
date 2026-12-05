"""Audio ingestion (16kHz mono WAV), LUFS/peak/clipping/noise measurement, PCM decoding, and chunk merging."""

from __future__ import annotations

import math
import re
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from daddykaido.errors import MediaError
from daddykaido.hear.models import AudioAnalysisInfo
from daddykaido.media.ffmpeg import ffmpeg_install_hint, find_binary, run_ffmpeg

SAMPLE_RATE = 16000
_EBUR128_I_RE = re.compile(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")


@dataclass(frozen=True)
class AudioChunkSpec:
    """Metadata for one overlapping WAV slice used during long-form ASR."""

    index: int
    wav_path: Path
    offset_seconds: float
    duration_seconds: float
    overlap_left: float
    overlap_right: float


def decode_pcm_float32(media_path: Path | str, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Decode any audio/video file to mono float32 [-1.0, 1.0] numpy samples via FFmpeg pipe (or stdlib wave fallback)."""
    target = Path(media_path).expanduser().resolve()
    if not target.is_file():
        raise MediaError(f"Audio source file not found: '{target}'.", fix_hint="Check the voiceover file path.")

    try:
        ffmpeg_bin = find_binary("ffmpeg")
        cmd = [
            str(ffmpeg_bin),
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(target),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "pipe:1",
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=300, check=False)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise MediaError(f"FFmpeg PCM decode failed on '{target}': {err}", fix_hint="Verify audio stream integrity.")
        pcm_i16 = np.frombuffer(proc.stdout, dtype=np.int16)
        return pcm_i16.astype(np.float32) / 32768.0
    except MediaError:
        if target.suffix.lower() == ".wav":
            return _read_wav_stdlib(target, target_sr=sample_rate)
        raise
    except OSError as exc:
        raise MediaError(f"Failed running FFmpeg pipe decode: {exc}", fix_hint=ffmpeg_install_hint()) from exc


def _read_wav_stdlib(wav_path: Path, target_sr: int = SAMPLE_RATE) -> np.ndarray:
    """Read uncompressed 16-bit PCM WAV via Python's standard wave module when FFmpeg is absent."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
    except (wave.Error, OSError) as exc:
        raise MediaError(f"Cannot read WAV file '{wav_path}': {exc}", fix_hint=ffmpeg_install_hint()) from exc
    if sampwidth != 2:
        raise MediaError("Fallback WAV reader supports 16-bit PCM WAV; install FFmpeg for arbitrary formats.", fix_hint=ffmpeg_install_hint())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        samples = samples.reshape(-1, n_channels).mean(axis=1)
    if sr != target_sr and len(samples) > 1:
        new_len = max(1, int(round(len(samples) * target_sr / sr)))
        x_old = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
        samples = np.interp(x_new, x_old, samples).astype(np.float32)
    return samples


def write_mono_wav16k(samples: np.ndarray, dest_wav: Path, sample_rate: int = SAMPLE_RATE) -> Path:
    """Write float32 [-1.0, 1.0] mono numpy array to a 16-bit PCM WAV file."""
    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(dest_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return dest_wav


def measure_audio_metrics(samples: np.ndarray, sample_rate: int, source_path: Path, wav_path: Path) -> AudioAnalysisInfo:
    """Measure LUFS (via FFmpeg ebur128 when available, K-weighted RMS fallback), peak dBFS, clipping, and noise floor."""
    if len(samples) == 0:
        return AudioAnalysisInfo(source_path=str(source_path), analysis_wav_path=str(wav_path))

    duration = round(len(samples) / float(sample_rate), 4)
    abs_samples = np.abs(samples)
    peak_lin = float(np.max(abs_samples))
    peak_db = round(20.0 * math.log10(max(peak_lin, 1e-7)), 2)

    clipped_count = int(np.sum(abs_samples >= 0.998))
    clipping_detected = clipped_count >= 3 or peak_db >= -0.05

    frame_len = max(1, int(0.02 * sample_rate))
    usable = (len(samples) // frame_len) * frame_len
    if usable >= frame_len:
        frames = samples[:usable].reshape(-1, frame_len)
        frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
        frame_db = 20.0 * np.log10(np.maximum(frame_rms, 1e-6))
        noise_floor_db = round(float(np.percentile(frame_db, 10)), 2)
    else:
        noise_floor_db = -65.0

    integrated_lufs = _measure_ebur128_lufs(wav_path)
    if integrated_lufs is None:
        rms_all = float(np.sqrt(np.mean(samples * samples) + 1e-12))
        integrated_lufs = round(max(-70.0, 20.0 * math.log10(max(rms_all, 1e-6)) - 0.691), 2)

    return AudioAnalysisInfo(
        source_path=str(source_path),
        analysis_wav_path=str(wav_path),
        duration=duration,
        sample_rate=sample_rate,
        channels=1,
        integrated_lufs=integrated_lufs,
        peak_db=peak_db,
        clipping_detected=clipping_detected,
        noise_floor_db=noise_floor_db,
    )


def _measure_ebur128_lufs(wav_path: Path) -> float | None:
    """Run FFmpeg ebur128 filter if FFmpeg is installed; return integrated LUFS or None."""
    try:
        res = run_ffmpeg(["-i", str(wav_path), "-af", "ebur128=framelog=verbose", "-f", "null", "-"], timeout_seconds=120.0)
        matches = _EBUR128_I_RE.findall(res.stderr)
        if matches:
            return round(float(matches[-1]), 2)
    except MediaError:
        return None
    return None


def prepare_analysis_audio(
    source_media: Path | str,
    work_dir: Path | str,
    gentle_asr_cleanup: bool = False,
) -> tuple[Path, np.ndarray, AudioAnalysisInfo]:
    """Ingest media into untouched 16 kHz mono analysis WAV (plus optional gentle ASR-only filtered WAV)."""
    src = Path(source_media).expanduser().resolve()
    out_dir = Path(work_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_wav = out_dir / f"{src.stem}_16k_mono.wav"

    samples = decode_pcm_float32(src, sample_rate=SAMPLE_RATE)
    write_mono_wav16k(samples, raw_wav, sample_rate=SAMPLE_RATE)
    metrics = measure_audio_metrics(samples, SAMPLE_RATE, source_path=src, wav_path=raw_wav)

    asr_wav = raw_wav
    if gentle_asr_cleanup:
        cleaned_asr_wav = out_dir / f"{src.stem}_16k_asr_clean.wav"
        try:
            run_ffmpeg(
                [
                    "-y",
                    "-i",
                    str(raw_wav),
                    "-af",
                    "highpass=f=80,afftdn=nf=-25",
                    "-ar",
                    str(SAMPLE_RATE),
                    "-ac",
                    "1",
                    str(cleaned_asr_wav),
                ],
                timeout_seconds=180.0,
            )
            asr_wav = cleaned_asr_wav
        except MediaError:
            asr_wav = raw_wav

    return asr_wav, samples, metrics


def split_audio_chunks(
    samples: np.ndarray,
    work_dir: Path | str,
    sample_rate: int = SAMPLE_RATE,
    chunk_seconds: float = 300.0,
    overlap_seconds: float = 2.0,
) -> list[AudioChunkSpec]:
    """Split 16 kHz mono PCM samples into overlapping WAV chunks (default 5 min + 2s overlap)."""
    out_dir = Path(work_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    total_s = len(samples) / float(sample_rate)
    if total_s <= chunk_seconds + 0.05:
        single_path = out_dir / "chunk_000.wav"
        write_mono_wav16k(samples, single_path, sample_rate=sample_rate)
        return [AudioChunkSpec(0, single_path, 0.0, round(total_s, 4), 0.0, 0.0)]

    step_s = max(1.0, chunk_seconds - overlap_seconds)
    specs: list[AudioChunkSpec] = []
    cursor = 0.0
    idx = 0
    while cursor < total_s - 1e-3:
        end_s = min(total_s, cursor + chunk_seconds)
        start_idx = int(round(cursor * sample_rate))
        end_idx = int(round(end_s * sample_rate))
        c_path = out_dir / f"chunk_{idx:03d}.wav"
        write_mono_wav16k(samples[start_idx:end_idx], c_path, sample_rate=sample_rate)
        ov_left = overlap_seconds if idx > 0 else 0.0
        ov_right = overlap_seconds if end_s < total_s - 1e-3 else 0.0
        specs.append(AudioChunkSpec(idx, c_path, round(cursor, 4), round(end_s - cursor, 4), ov_left, ov_right))
        if end_s >= total_s - 1e-3:
            break
        cursor += step_s
        idx += 1
    return specs


def merge_chunk_words(
    chunk_word_lists: list[tuple[AudioChunkSpec, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    """Offset chunk-local word timestamps and deduplicate seam overlaps cleanly."""
    merged: list[dict[str, Any]] = []
    for spec, words in chunk_word_lists:
        left_cut = spec.offset_seconds + (spec.overlap_left * 0.5)
        right_cut = spec.offset_seconds + spec.duration_seconds - (spec.overlap_right * 0.5)
        for w in words:
            g_start = round(spec.offset_seconds + float(w["start"]), 4)
            g_end = round(spec.offset_seconds + float(w["end"]), 4)
            mid = 0.5 * (g_start + g_end)
            if spec.overlap_left > 0 and mid < left_cut:
                continue
            if spec.overlap_right > 0 and mid >= right_cut:
                continue
            if merged:
                prev = merged[-1]
                same_text = str(prev["text"]).strip().lower() == str(w["text"]).strip().lower()
                if same_text and abs(g_start - float(prev["start"])) < 0.35:
                    continue
            item = dict(w)
            item["start"] = max(merged[-1]["end"] if merged and g_start < merged[-1]["end"] - 0.15 else 0.0, g_start)
            item["end"] = max(item["start"] + 0.02, g_end)
            merged.append(item)
    return merged
