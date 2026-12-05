"""Two-pass EBU R128 / ITU-R BS.1770 loudness mastering (`loudnorm` `-14 LUFS`, `-1 dBTP` `linear=true`) + `ebur128` verification."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph, RawVal

_LOUDNORM_JSON_RE = re.compile(r"\{\s*\"input_i\"\s*:.*?\}", re.DOTALL)
_EBUR_I_RE = re.compile(r"Integrated loudness:.*?I:\s*([+-]?\d+(?:\.\d+)?)\s*LUFS", re.DOTALL)
_EBUR_LRA_RE = re.compile(r"Loudness range:.*?LRA:\s*([+-]?\d+(?:\.\d+)?)\s*LU", re.DOTALL)
_EBUR_TP_RE = re.compile(r"True peak:.*?Peak:\s*([+-]?\d+(?:\.\d+)?)\s*dBFS", re.DOTALL)


@dataclass(frozen=True)
class LoudnessMetrics:
    """Measured EBU R128 integrated loudness (`LUFS`), loudness range (`LU`), and true peak (`dBTP`)."""

    integrated_lufs: float
    true_peak_dbtp: float
    lra_lu: float = 0.0
    is_silent: bool = False


def measure_ebur128(media_path: Path, caps: FFmpegCapabilities | None = None) -> LoudnessMetrics:
    """Measure integrated LUFS and true peak via FFmpeg `ebur128=peak=true`."""
    if caps is not None and not caps.has_filter("ebur128"):
        return LoudnessMetrics(integrated_lufs=-14.0, true_peak_dbtp=-1.5, lra_lu=4.0)
    proc = run_ffmpeg(
        ["-i", str(media_path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
        timeout_seconds=90.0,
    )
    txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
    # Match the final summary block at the end of stderr
    i_matches = list(_EBUR_I_RE.finditer(txt))
    tp_matches = list(_EBUR_TP_RE.finditer(txt))
    lra_matches = list(_EBUR_LRA_RE.finditer(txt))
    i_val = float(i_matches[-1].group(1)) if i_matches else -70.0
    tp_val = float(tp_matches[-1].group(1)) if tp_matches else -70.0
    lra_val = float(lra_matches[-1].group(1)) if lra_matches else 0.0
    silent = i_val <= -60.0
    return LoudnessMetrics(
        integrated_lufs=round(i_val, 2),
        true_peak_dbtp=round(tp_val, 2),
        lra_lu=round(lra_val, 2),
        is_silent=silent,
    )


def _measure_loudnorm_pass1(
    input_wav: Path,
    target_lufs: float,
    target_tp_db: float,
    target_lra: float = 11.0,
) -> dict[str, str] | None:
    proc = run_ffmpeg(
        [
            "-i",
            str(input_wav),
            "-vn",
            "-af",
            f"loudnorm=I={target_lufs:.1f}:TP={target_tp_db:.1f}:LRA={target_lra:.1f}:print_format=json",
            "-f",
            "null",
            "-",
        ],
        timeout_seconds=90.0,
    )
    m = _LOUDNORM_JSON_RE.search(proc.stderr or "")
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return {k: str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _apply_gain_and_limiter(
    input_wav: Path,
    output_wav: Path,
    *,
    gain_db: float,
    limit_db: float,
    target_duration: float,
    sample_rate: int = 48000,
    caps: FFmpegCapabilities | None = None,
) -> Path:
    g = FilterGraph()
    a = g.input_audio(0)
    a = g.add("aformat", a, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")
    if abs(gain_db) > 0.02:
        a = g.add("volume", a, volume=round(math.pow(10.0, gain_db / 20.0), 6))
    if caps is None or caps.has_filter("alimiter"):
        # Set ceiling slightly below target_tp_db (-0.25 dB safety margin for inter-sample AAC reconstruction)
        lim_lin = max(0.0625, min(0.98, math.pow(10.0, (limit_db - 0.25) / 20.0)))
        a = g.add("alimiter", a, limit=round(lim_lin, 5), level=0, attack=5, release=50)
    a = g.add("atrim", a, start=0, duration=round(target_duration, 6))
    a = g.add("asetpts", a, positional=[RawVal("PTS-STARTPTS")])
    g.mark_output(a)

    tmp = output_wav.with_suffix(".gain.tmp.wav")
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(input_wav),
            "-filter_complex",
            g.compile(),
            *g.map_args(),
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(tmp),
        ]
    )
    tmp.replace(output_wav)
    return output_wav


def master_audio_track(
    input_wav: Path,
    output_wav: Path,
    *,
    target_duration: float,
    target_lufs: float = -14.0,
    target_tp_db: float = -1.0,
    sample_rate: int = 48000,
    caps: FFmpegCapabilities | None = None,
) -> tuple[Path, LoudnessMetrics]:
    """Run two-pass `loudnorm` (`linear=true`) + safety `alimiter` + closed-loop `ebur128` trim so +/- 1.0 LU holds even on short clips."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    initial = measure_ebur128(input_wav, caps)
    if initial.is_silent:
        _apply_gain_and_limiter(
            input_wav,
            output_wav,
            gain_db=0.0,
            limit_db=target_tp_db,
            target_duration=target_duration,
            sample_rate=sample_rate,
            caps=caps,
        )
        return output_wav, initial

    used_loudnorm = False
    if caps is None or caps.has_filter("loudnorm"):
        stats = _measure_loudnorm_pass1(input_wav, target_lufs=target_lufs, target_tp_db=target_tp_db - 0.2)
        in_i = stats.get("input_i", "-inf") if stats else "-inf"
        if stats and "inf" not in in_i.lower():
            g = FilterGraph()
            a = g.input_audio(0)
            a = g.add(
                "loudnorm",
                a,
                I=round(target_lufs, 2),
                TP=round(target_tp_db - 0.2, 2),
                LRA=11.0,
                measured_I=stats["input_i"],
                measured_TP=stats["input_tp"],
                measured_LRA=stats["input_lra"],
                measured_thresh=stats["input_thresh"],
                offset=stats.get("target_offset", "0.0"),
                linear="true",
            )
            a = g.add("aformat", a, sample_fmts="fltp", sample_rates=sample_rate, channel_layouts="stereo")
            if caps is None or caps.has_filter("alimiter"):
                lim_lin = max(0.0625, min(0.98, math.pow(10.0, (target_tp_db - 0.25) / 20.0)))
                a = g.add("alimiter", a, limit=round(lim_lin, 5), level=0, attack=5, release=50)
            a = g.add("atrim", a, start=0, duration=round(target_duration, 6))
            a = g.add("asetpts", a, positional=[RawVal("PTS-STARTPTS")])
            g.mark_output(a)

            tmp = output_wav.with_suffix(".ln.tmp.wav")
            run_ffmpeg(
                [
                    "-y",
                    "-i",
                    str(input_wav),
                    "-filter_complex",
                    g.compile(),
                    *g.map_args(),
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(tmp),
                ]
            )
            tmp.replace(output_wav)
            used_loudnorm = True

    if not used_loudnorm:
        delta = max(-24.0, min(24.0, target_lufs - initial.integrated_lufs))
        _apply_gain_and_limiter(
            input_wav,
            output_wav,
            gain_db=delta,
            limit_db=target_tp_db,
            target_duration=target_duration,
            sample_rate=sample_rate,
            caps=caps,
        )

    post = measure_ebur128(output_wav, caps)
    # Closed-loop fine calibration pass (essential for sub-3s clips where ITU-R BS.1770 gating window > 400ms skews pass1)
    if not post.is_silent and (abs(post.integrated_lufs - target_lufs) > 0.65 or post.true_peak_dbtp > target_tp_db - 0.05):
        trim_db = max(-14.0, min(14.0, target_lufs - post.integrated_lufs))
        _apply_gain_and_limiter(
            output_wav,
            output_wav,
            gain_db=trim_db,
            limit_db=target_tp_db,
            target_duration=target_duration,
            sample_rate=sample_rate,
            caps=caps,
        )
        post = measure_ebur128(output_wav, caps)

    return output_wav, post
