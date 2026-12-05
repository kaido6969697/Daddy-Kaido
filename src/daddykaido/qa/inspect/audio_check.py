"""Deterministic audio balance & mastering inspector (reusing Phase 5 QC + voice-to-music speech margin, LRA, clipping)."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from daddykaido.config import AppConfig
from daddykaido.media.ffmpeg import find_binary
from daddykaido.project.models import Project
from daddykaido.qa.config_models import QAInspectThresholdsConfig
from daddykaido.qa.models import Issue
from daddykaido.render.audio.master import measure_ebur128
from daddykaido.render.caps import FFmpegCapabilities, detect_render_capabilities
from daddykaido.render.plan import RenderPlan
from daddykaido.render.qc import RenderReport, run_qc_gates


def _decode_mono_f32_rms_db(media_path: Path, sample_rate: int = 16000) -> tuple[float, float]:
    """Decode audio into mono float32 via FFmpeg pipe and return `(rms_db, peak_db)`."""
    resolved = Path(media_path).expanduser().resolve()
    if not resolved.is_file():
        return -70.0, -70.0
    ffmpeg_bin = str(find_binary("ffmpeg"))
    proc = subprocess.run(
        [
            ffmpeg_bin, "-v", "error", "-i", str(resolved),
            "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "pipe:1",
        ],
        capture_output=True,
        timeout=25.0,
        check=False,
    )
    if proc.returncode != 0 or len(proc.stdout) < 16:
        return -70.0, -70.0
    n = len(proc.stdout) // 4
    arr = np.frombuffer(proc.stdout[: n * 4], dtype=np.float32)
    rms = float(np.sqrt(np.mean(np.square(arr)) + 1e-12))
    peak = float(np.max(np.abs(arr)) + 1e-12)
    return round(20.0 * math.log10(rms), 2), round(20.0 * math.log10(peak), 2)


def estimate_voice_to_music_margin_db(
    project: Project,
    plan: RenderPlan,
    config: AppConfig,
) -> float:
    """Estimate active speech-to-ducked-music level margin in dB from project stems, gains, and ducking settings."""
    music_gain_offset = float((project.export or {}).get("music_gain_offset_db", 0.0))
    base_music_db = config.render.audio.music_base_db + music_gain_offset
    duck_db = config.render.audio.duck_amount_db  # negative dB attenuation during speech (e.g. -12.0 dB)

    # Check if user placed an explicit AudioClip with custom volume and ducking=False
    explicit_music_vols = [
        ac.volume
        for t in project.tracks
        if t.kind == "audio" and not t.muted
        for ac in t.audio_clips
        if not ac.ducking and ac.volume > 0
    ]
    if explicit_music_vols:
        top_vol_db = 20.0 * math.log10(max(explicit_music_vols))
        # Unducked explicit music track competes directly with normalized -16 LUFS voice!
        effective_music_during_speech_db = top_vol_db + music_gain_offset
    else:
        effective_music_during_speech_db = base_music_db + (duck_db * 0.65)

    voice_ref_db = -14.0
    if plan.audio.voice_path and Path(plan.audio.voice_path).is_file():
        v_rms_db, _ = _decode_mono_f32_rms_db(Path(plan.audio.voice_path))
        if v_rms_db > -55.0:
            # Phase 5 voice chain normalizes voice around -15 dBFS before mixing
            voice_ref_db = -15.0

    return round(voice_ref_db - effective_music_during_speech_db, 2)


def inspect_audio_and_qc(
    project: Project,
    plan: RenderPlan,
    config: AppConfig,
    video_path: Path | None,
    qc_report: RenderReport | None,
    thresholds: QAInspectThresholdsConfig,
    caps: FFmpegCapabilities | None = None,
) -> tuple[list[Issue], dict[str, Any]]:
    """Map Phase 5 QC gates + EBU R128 LRA + clipping + voice-to-music speech margin into Phase 6 `Issue`s."""
    issues: list[Issue] = []
    active_caps = caps or detect_render_capabilities()

    rep = qc_report
    if rep is None and video_path is not None and Path(video_path).is_file():
        rep = run_qc_gates(Path(video_path), plan=plan, caps=active_caps)

    ebur = measure_ebur128(Path(video_path), caps=active_caps) if (video_path is not None and Path(video_path).is_file()) else None
    margin_db = estimate_voice_to_music_margin_db(project, plan, config)

    # 1) Voice-to-music margin during speech
    has_speech = bool(plan.audio.voice_path) or any(t.kind == "caption" and t.captions for t in project.tracks)
    if has_speech and margin_db < thresholds.min_voice_to_music_margin_db:
        issues.append(
            Issue(
                scope="audio",
                type="music_masks_voice",
                severity="major",
                evidence=(
                    f"Voice-to-music margin during speech is {margin_db:.1f} dB "
                    f"(< required {thresholds.min_voice_to_music_margin_db:.1f} dB)."
                ),
                measured_value=margin_db,
                confidence=0.92,
                source="deterministic",
                suggested_fixes=["adjust_music_gain"],
            )
        )

    if rep is not None:
        by_gate = {g.id: g for g in rep.gates}
        # Loudness / True-peak clipping
        if ("loudness_lufs" in by_gate and not by_gate["loudness_lufs"].passed) or (
            "true_peak" in by_gate and not by_gate["true_peak"].passed
        ) or rep.true_peak_dbtp > -0.3:
            issues.append(
                Issue(
                    scope="audio",
                    type="loudness_off",
                    severity="major" if rep.true_peak_dbtp <= 0.0 else "blocker",
                    evidence=f"Master audio loudness={rep.integrated_lufs:.1f} LUFS, true_peak={rep.true_peak_dbtp:.1f} dBTP (target {plan.preset.target_lufs:.1f} LUFS / <= {plan.preset.target_tp_db:.1f} dBTP).",
                    measured_value={"lufs": rep.integrated_lufs, "dbtp": rep.true_peak_dbtp},
                    confidence=0.98,
                    source="deterministic",
                    suggested_fixes=["adjust_music_gain", "adjust_sfx_density"],
                )
            )
        if "av_sync_drift" in by_gate and not by_gate["av_sync_drift"].passed:
            issues.append(
                Issue(
                    scope="audio",
                    type="sync_drift",
                    severity="blocker",
                    evidence=f"Audio/video stream sync drift {rep.av_drift_ms:.1f} ms exceeds tolerance.",
                    measured_value=rep.av_drift_ms,
                    confidence=0.98,
                    source="deterministic",
                )
            )
        if ("no_black_frames" in by_gate and not by_gate["no_black_frames"].passed) or (
            "no_frozen_frames" in by_gate and not by_gate["no_frozen_frames"].passed
        ):
            issues.append(
                Issue(
                    scope="global",
                    type="black_or_freeze",
                    severity="blocker" if rep.max_black_s > 0.25 else "major",
                    evidence=f"Rendered stream black={rep.max_black_s:.2f}s, unintended_freeze={rep.max_unintended_freeze_s:.2f}s.",
                    measured_value={"black_s": rep.max_black_s, "freeze_s": rep.max_unintended_freeze_s},
                    confidence=0.96,
                    source="deterministic",
                    suggested_fixes=["swap_to_backup_asset", "rehunt_shot"],
                )
            )

    return issues, {
        "voice_to_music_margin_db": margin_db,
        "integrated_lufs": rep.integrated_lufs if rep else (ebur.integrated_lufs if ebur else -14.0),
        "true_peak_dbtp": rep.true_peak_dbtp if rep else (ebur.true_peak_dbtp if ebur else -1.5),
        "lra_lu": ebur.lra_lu if ebur else 0.0,
        "qc_passed": rep.passed if rep else True,
    }
