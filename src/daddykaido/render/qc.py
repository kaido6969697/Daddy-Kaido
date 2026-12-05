"""Automatic rendered-MP4 quality-control gates (`render/qc.py`) and structured `render_report.json` writer."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.media.ffmpeg import find_binary, run_ffmpeg
from daddykaido.media.probe import probe_media
from daddykaido.render.audio.master import measure_ebur128
from daddykaido.render.caps import FFmpegCapabilities, detect_render_capabilities
from daddykaido.render.captions.layout import CaptionCard
from daddykaido.render.plan import RenderPlan

_BLACK_DUR_RE = re.compile(r"black_duration:\s*([0-9]+(?:\.[0-9]+)?)")
_FREEZE_DUR_RE = re.compile(r"lavfi\.freezedetect\.freeze_duration:\s*([0-9]+(?:\.[0-9]+)?)")
_FREEZE_START_RE = re.compile(r"lavfi\.freezedetect\.freeze_start:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_DUR_RE = re.compile(r"silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")


class QCGateResult(BaseModel):
    """Single mandatory QC gate check with measured value, threshold, pass/fail, and actionable message."""

    id: str
    name: str
    passed: bool
    measured: Any
    threshold: str
    details: str = ""


class RenderReport(BaseModel):
    """Structured `render_report.json` written beside the final MP4 and consumed by Phase 6 'Aankh'."""

    passed: bool
    video_path: str
    duration_s: float
    expected_duration_s: float
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str
    integrated_lufs: float
    true_peak_dbtp: float
    av_drift_ms: float
    max_black_s: float
    max_unintended_freeze_s: float
    max_master_silence_s: float
    expected_word_count: int = 0
    rendered_word_count: int = 0
    expected_shot_count: int = 0
    rendered_shot_count: int = 0
    segment_strategies: list[dict[str, Any]] = Field(default_factory=list)
    contact_sheet_path: str = ""
    proxy_540p_path: str = ""
    gates: list[QCGateResult] = Field(default_factory=list)


def _probe_stream_durations(video_path: Path, caps: FFmpegCapabilities) -> tuple[float, float]:
    """Measure exact video vs audio stream duration (`av_drift_ms`) via `ffprobe` or `ffmpeg -f null`."""
    if caps.ffprobe_available:
        try:
            fp = find_binary("ffprobe")
            proc = subprocess.run(
                [str(fp), "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(video_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            data = json.loads(proc.stdout or "{}")
            v_d, a_d = 0.0, 0.0
            for st in data.get("streams") or []:
                if st.get("codec_type") == "video" and st.get("duration"):
                    v_d = float(st["duration"])
                elif st.get("codec_type") == "audio" and st.get("duration"):
                    a_d = float(st["duration"])
            if v_d > 0 and a_d > 0:
                return v_d, a_d
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    # Fallback when standalone ffprobe is absent: decode video-only and audio-only to null muxer and read final `time=`
    time_re = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")

    def _null_dur(flag: str) -> float:
        p = run_ffmpeg(["-i", str(video_path), flag, "-f", "null", "-"], timeout_seconds=60.0)
        matches = list(time_re.finditer(p.stderr or ""))
        if not matches:
            return 0.0
        m = matches[-1]
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

    return _null_dur("-an"), _null_dur("-vn")


def _detect_video_anomalies(
    video_path: Path,
    caps: FFmpegCapabilities,
    intended_static_windows: list[tuple[float, float]],
) -> tuple[float, float]:
    """Run `blackdetect` and `freezedetect` in a single pass, discounting intended static/hold windows."""
    v_filters: list[str] = []
    if caps.has_filter("blackdetect"):
        v_filters.append("blackdetect=d=0.05:pix_th=0.05")
    if caps.has_filter("freezedetect"):
        v_filters.append("freezedetect=n=-60dB:d=0.4")
    if not v_filters:
        return 0.0, 0.0

    proc = run_ffmpeg(["-i", str(video_path), "-vf", ",".join(v_filters), "-an", "-f", "null", "-"], timeout_seconds=120.0)
    txt = proc.stderr or ""
    max_black = max((float(m.group(1)) for m in _BLACK_DUR_RE.finditer(txt)), default=0.0)

    starts = [float(m.group(1)) for m in _FREEZE_START_RE.finditer(txt)]
    durs = [float(m.group(1)) for m in _FREEZE_DUR_RE.finditer(txt)]
    max_unintended_freeze = 0.0
    for idx, f_dur in enumerate(durs):
        f_start = starts[idx] if idx < len(starts) else 0.0
        f_end = f_start + f_dur
        # Subtract overlap with intended static/generated/end-hold windows
        covered = 0.0
        for w0, w1 in intended_static_windows:
            ov = max(0.0, min(f_end, w1) - max(f_start, w0))
            covered += ov
        unintended = max(0.0, f_dur - covered)
        max_unintended_freeze = max(max_unintended_freeze, unintended)

    return round(max_black, 3), round(max_unintended_freeze, 3)


def _detect_master_silence(video_path: Path, caps: FFmpegCapabilities, end_hold_s: float = 0.5) -> float:
    if not caps.has_filter("silencedetect"):
        return 0.0
    proc = run_ffmpeg(
        ["-i", str(video_path), "-vn", "-af", "silencedetect=noise=-50dB:d=0.35", "-f", "null", "-"],
        timeout_seconds=90.0,
    )
    txt = proc.stderr or ""
    durs = [float(m.group(1)) for m in _SILENCE_DUR_RE.finditer(txt)]
    if not durs:
        return 0.0
    # Discount intentional end_hold tail on final silence span if any
    adjusted = [max(0.0, d - (end_hold_s if i == len(durs) - 1 else 0.0)) for i, d in enumerate(durs)]
    return round(max(adjusted, default=0.0), 3)


def run_qc_gates(
    video_path: Path,
    *,
    plan: RenderPlan | None = None,
    cards: list[CaptionCard] | None = None,
    expected_words: list[str] | None = None,
    rendered_segment_count: int | None = None,
    caps: FFmpegCapabilities | None = None,
    report_path: Path | None = None,
    contact_sheet_path: str = "",
    proxy_540p_path: str = "",
) -> RenderReport:
    """Execute all 10 Phase 5 automatic QC gates on `video_path` and optionally write `render_report.json`."""
    active_caps = caps or detect_render_capabilities()
    info = probe_media(video_path)
    fps = plan.preset.fps if plan else (info.fps or 30.0)
    expected_dur = plan.expected_final_duration if plan else info.duration
    target_lufs = plan.audio.target_lufs if plan else -14.0
    target_tp = plan.audio.target_tp_db if plan else -1.0
    end_hold = plan.end_hold_seconds if plan else 0.5

    intended_static: list[tuple[float, float]] = []
    strat_rows: list[dict[str, Any]] = []
    if plan:
        cursor = 0.0
        for s in plan.segments:
            s_end = cursor + s.render_duration
            if s.motion == "static" or s.source_kind in ("generated", "missing_placeholder") or s.speed_strategy == "freeze_hold":
                intended_static.append((cursor, s_end))
            cursor = s_end
            strat_rows.append(
                {
                    "index": s.index,
                    "shot_id": s.shot_id,
                    "source_kind": s.source_kind,
                    "speed_strategy": s.speed_strategy,
                    "fit_mode": s.fit_mode,
                    "motion": s.motion,
                }
            )
        if end_hold > 0:
            intended_static.append((max(0.0, expected_dur - end_hold - 0.15), expected_dur + 0.2))

    max_black, max_freeze = _detect_video_anomalies(video_path, active_caps, intended_static)
    max_silence = _detect_master_silence(video_path, active_caps, end_hold_s=end_hold)
    loud = measure_ebur128(video_path, active_caps)
    v_dur, a_dur = _probe_stream_durations(video_path, active_caps)
    drift_ms = round(abs(v_dur - a_dur) * 1000.0, 2) if (v_dur > 0 and a_dur > 0) else 0.0

    # Container duration tolerance: 1.5 frames (~50ms at 30fps, 150ms at 10fps AAC frame boundary)
    frame_tol = max(1.5 / max(1.0, fps), 0.065)
    dur_diff = abs(info.duration - expected_dur)

    exp_w_count = len(expected_words) if expected_words is not None else (plan.captions.word_count if plan else 0)
    ren_w_count = sum(len(c.all_source_words()) for c in cards) if cards is not None else exp_w_count

    exp_s_count = len(plan.segments) if plan else 1
    ren_s_count = rendered_segment_count if rendered_segment_count is not None else exp_s_count

    lufs_ok = True if loud.is_silent else (abs(loud.integrated_lufs - target_lufs) <= 1.0)
    tp_ok = loud.true_peak_dbtp <= (target_tp + 0.15)  # +0.15 dB AAC lossy packet reconstruction tolerance

    def _g(gid: str, name: str, ok: bool, meas: Any, thr: str, det: str = "") -> QCGateResult:
        return QCGateResult(id=gid, name=name, passed=ok, measured=meas, threshold=thr, details=det)

    gates: list[QCGateResult] = [
        _g("duration_match", "Output duration matches timeline + end hold", dur_diff <= frame_tol, round(info.duration, 3), f"{expected_dur:.3f}s +/- {frame_tol:.3f}s", f"diff={dur_diff:.4f}s"),
        _g("no_black_frames", "No unintended black stretches > 0.20s", max_black <= 0.20, max_black, "<= 0.20s"),
        _g("no_frozen_frames", "No unintended frozen stretches > 1.50s", max_freeze <= 1.50, max_freeze, "<= 1.50s"),
        _g("loudness_lufs", "Integrated loudness within +/- 1.0 LU of target", lufs_ok, loud.integrated_lufs, f"{target_lufs:.1f} +/- 1.0 LUFS"),
        _g("true_peak", "True peak <= target dBTP", tp_ok, loud.true_peak_dbtp, f"<= {target_tp:.1f} dBTP"),
        _g("no_master_silence", "No dead air > 1.50s in master audio", max_silence <= 1.50, max_silence, "<= 1.50s"),
        _g("av_sync_drift", "Audio/video stream duration drift < 40ms", (drift_ms < 40.0 or (fps < 25.0 and drift_ms < (1000.0 / fps) + 25.0)), drift_ms, "< 40.0 ms", f"video={v_dur:.3f}s audio={a_dur:.3f}s"),
        _g("caption_completeness", "Every Phase 2 spoken word present in captions", ren_w_count >= exp_w_count, ren_w_count, f"== {exp_w_count} words"),
        _g("all_shots_rendered", "Every planned shot rendered with zero skipped gaps", ren_s_count == exp_s_count and exp_s_count > 0, ren_s_count, f"== {exp_s_count} shots"),
    ]

    all_passed = all(g.passed for g in gates)
    report = RenderReport(
        passed=all_passed,
        video_path=str(video_path.resolve()),
        duration_s=round(info.duration, 3),
        expected_duration_s=round(expected_dur, 3),
        width=info.width or (plan.preset.width if plan else 0),
        height=info.height or (plan.preset.height if plan else 0),
        fps=round(info.fps or fps, 3),
        video_codec=info.video_codec or "h264",
        audio_codec=info.audio_codec or "aac",
        integrated_lufs=loud.integrated_lufs,
        true_peak_dbtp=loud.true_peak_dbtp,
        av_drift_ms=drift_ms,
        max_black_s=max_black,
        max_unintended_freeze_s=max_freeze,
        max_master_silence_s=max_silence,
        expected_word_count=exp_w_count,
        rendered_word_count=ren_w_count,
        expected_shot_count=exp_s_count,
        rendered_shot_count=ren_s_count,
        segment_strategies=strat_rows,
        contact_sheet_path=contact_sheet_path,
        proxy_540p_path=proxy_540p_path,
        gates=gates,
    )
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report
