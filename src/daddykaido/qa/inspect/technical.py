"""Deterministic per-shot technical inspector: Laplacian sharpness, exposure/clipping/flatness, black/freeze, cropdetect, upscale risk."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from daddykaido.media.ffmpeg import find_binary
from daddykaido.project.models import Project
from daddykaido.qa.config_models import QAInspectThresholdsConfig
from daddykaido.qa.inspect.frames import ExtractedShotFrames, rgb_to_luma
from daddykaido.qa.models import Issue
from daddykaido.render.plan import RenderPlan, SegmentSpec

_CROPDETECT_RE = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")


def normalized_laplacian_variance(luma: np.ndarray) -> float:
    """Compute resolution-normalized 2D discrete Laplacian variance in pure NumPy."""
    h, w = luma.shape
    if h < 4 or w < 4:
        return 0.0
    center = luma[1:-1, 1:-1]
    lap = (
        luma[:-2, 1:-1]
        + luma[2:, 1:-1]
        + luma[1:-1, :-2]
        + luma[1:-1, 2:]
        - 4.0 * center
    )
    norm_scale = (320.0 * 180.0) / max(1.0, float(h * w))
    return float(np.var(lap) * (norm_scale ** 0.5))


def detect_black_bars_cropdetect(media_path: Path, sample_time_s: float = 0.2) -> tuple[float, str] | None:
    """Run FFmpeg `cropdetect` on a short window and return `(bar_area_fraction, crop_str)` if significant."""
    resolved = Path(media_path).expanduser().resolve()
    if not resolved.is_file():
        return None
    ffmpeg_bin = str(find_binary("ffmpeg"))
    proc = subprocess.run(
        [
            ffmpeg_bin, "-v", "info", "-ss", f"{max(0.0, sample_time_s):.2f}",
            "-t", "0.4", "-i", str(resolved), "-vf", "cropdetect=24:2:0", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    matches = _CROPDETECT_RE.findall(proc.stderr or "")
    if not matches:
        return None
    cw, ch, cx, cy = (int(x) for x in matches[-1])
    size_m = re.search(r",\s*(\d{2,5})x(\d{2,5})", proc.stderr or "")
    if not size_m or cw <= 0 or ch <= 0:
        return None
    sw, sh = int(size_m.group(1)), int(size_m.group(2))
    if sw <= 0 or sh <= 0:
        return None
    kept_frac = (cw * ch) / float(sw * sh)
    bar_frac = max(0.0, 1.0 - kept_frac)
    if bar_frac >= 0.16 and (cx >= 12 or cy >= 12 or cw <= int(sw * 0.86) or ch <= int(sh * 0.86)):
        return round(bar_frac, 3), f"{cw}:{ch}:{cx}:{cy}"
    return None


def inspect_shot_technical(
    shot_frames: list[ExtractedShotFrames],
    plan: RenderPlan,
    project: Project,
    thresholds: QAInspectThresholdsConfig,
) -> tuple[list[Issue], dict[str, dict[str, Any]]]:
    """Run deterministic sharpness, exposure, black/freeze, cropdetect, and upscale checks per shot."""
    issues: list[Issue] = []
    metrics_by_shot: dict[str, dict[str, Any]] = {}
    seg_by_shot: dict[str, SegmentSpec] = {s.shot_id: s for s in plan.segments}

    for sf in shot_frames:
        sid = sf.shot_id
        seg = seg_by_shot.get(sid)
        is_generated = seg is not None and seg.source_kind == "generated"
        l_start, l_mid, l_end = rgb_to_luma(sf.start_rgb), rgb_to_luma(sf.mid_rgb), rgb_to_luma(sf.end_rgb)

        sharpness = normalized_laplacian_variance(l_mid)
        mean_luma = float(np.mean(l_mid))
        std_luma = float(np.std(l_mid))
        hi_clip = float(np.mean(l_mid >= 248.0))
        lo_clip = float(np.mean(l_mid <= 7.0))
        temporal_diff = float(0.5 * (np.mean(np.abs(l_mid - l_start)) + np.mean(np.abs(l_end - l_mid))))

        metrics_by_shot[sid] = {
            "sharpness": round(sharpness, 2),
            "mean_luma": round(mean_luma, 2),
            "std_luma": round(std_luma, 2),
            "highlight_clipped_frac": round(hi_clip, 4),
            "shadow_clipped_frac": round(lo_clip, 4),
            "temporal_luma_diff": round(temporal_diff, 3),
        }

        # 1) Black frame check
        if mean_luma < 8.0 and std_luma < 4.0:
            issues.append(
                Issue(
                    scope="shot",
                    shot_id=sid,
                    type="black_or_freeze",
                    severity="blocker",
                    evidence=f"Shot '{sid}' midpoint frame is near-black (mean_luma={mean_luma:.1f}, std={std_luma:.1f}).",
                    measured_value=round(mean_luma, 2),
                    confidence=0.98,
                    source="deterministic",
                    thumbnail_path=sf.mid_jpg_path,
                    suggested_fixes=["swap_to_backup_asset", "rehunt_shot"],
                )
            )
            continue

        # 2) Frozen video shot check (only when source is video without static motion and duration >= 1.0s)
        if (
            seg is not None
            and seg.source_kind == "video"
            and seg.motion == "static"
            and sf.duration_s >= 1.0
            and temporal_diff < 0.35
        ):
            issues.append(
                Issue(
                    scope="shot",
                    shot_id=sid,
                    type="black_or_freeze",
                    severity="major",
                    evidence=f"Video shot '{sid}' shows near-zero frame motion across {sf.duration_s:.1f}s (diff={temporal_diff:.2f}).",
                    measured_value=round(temporal_diff, 3),
                    confidence=0.88,
                    source="deterministic",
                    thumbnail_path=sf.mid_jpg_path,
                    suggested_fixes=["change_camera_motion", "trim_asset_segment", "swap_to_backup_asset"],
                )
            )

        # 3) Exposure / flat-frame check (skip generated graphic slates which intentionally use flat solid backgrounds)
        if not is_generated:
            if mean_luma < thresholds.min_mean_luma or mean_luma > thresholds.max_mean_luma:
                issues.append(
                    Issue(
                        scope="shot",
                        shot_id=sid,
                        type="exposure_problem",
                        severity="major",
                        evidence=f"Shot '{sid}' mean luma {mean_luma:.1f} outside [{thresholds.min_mean_luma}, {thresholds.max_mean_luma}].",
                        measured_value=round(mean_luma, 2),
                        confidence=0.9,
                        source="deterministic",
                        thumbnail_path=sf.mid_jpg_path,
                        suggested_fixes=["adjust_grade", "swap_to_backup_asset"],
                    )
                )
            elif std_luma < thresholds.min_flat_std or hi_clip > thresholds.max_clipped_fraction:
                issues.append(
                    Issue(
                        scope="shot",
                        shot_id=sid,
                        type="exposure_problem",
                        severity="minor" if hi_clip <= thresholds.max_clipped_fraction else "major",
                        evidence=f"Shot '{sid}' flat/clipped exposure (std={std_luma:.1f}, hi_clip={hi_clip:.2%}).",
                        measured_value={"std_luma": round(std_luma, 2), "hi_clip": round(hi_clip, 4)},
                        confidence=0.82,
                        source="deterministic",
                        thumbnail_path=sf.mid_jpg_path,
                        suggested_fixes=["adjust_grade", "swap_to_backup_asset"],
                    )
                )

        # 4) Sharpness & upscale-blur check (skip generated cards)
        if not is_generated and sharpness < thresholds.min_sharpness_laplacian:
            issues.append(
                Issue(
                    scope="shot",
                    shot_id=sid,
                    type="low_quality_blur",
                    severity="major",
                    evidence=f"Shot '{sid}' normalized Laplacian sharpness {sharpness:.1f} < {thresholds.min_sharpness_laplacian:.1f}.",
                    measured_value=round(sharpness, 2),
                    confidence=0.92,
                    source="deterministic",
                    thumbnail_path=sf.mid_jpg_path,
                    suggested_fixes=["swap_to_backup_asset", "rehunt_shot"],
                )
            )

        if seg is not None and not is_generated:
            asset = project.assets.get(seg.asset_id)
            if asset is not None and asset.width > 0 and asset.height > 0:
                up_ratio = max(plan.preset.width / float(asset.width), plan.preset.height / float(asset.height))
                metrics_by_shot[sid]["upscale_ratio"] = round(up_ratio, 2)
                if up_ratio > thresholds.max_upscale_ratio * 1.25 and seg.fit_mode == "fill":
                    issues.append(
                        Issue(
                            scope="shot",
                            shot_id=sid,
                            type="low_quality_blur",
                            severity="minor",
                            evidence=f"Source asset ({asset.width}x{asset.height}) upscaled {up_ratio:.2f}x for target {plan.preset.width}x{plan.preset.height}.",
                            measured_value=round(up_ratio, 2),
                            confidence=0.8,
                            source="deterministic",
                            thumbnail_path=sf.mid_jpg_path,
                            suggested_fixes=["swap_to_backup_asset", "rehunt_shot"],
                        )
                    )
                if asset.type == "video" and (asset.duration or 0.0) > 0 and (asset.duration or 0.0) < seg.timeline_duration * 0.65:
                    issues.append(
                        Issue(
                            scope="shot",
                            shot_id=sid,
                            type="asset_too_short",
                            severity="minor",
                            evidence=f"Source video ({asset.duration:.2f}s) is much shorter than shot ({seg.timeline_duration:.2f}s).",
                            measured_value=round(float(asset.duration or 0.0), 2),
                            confidence=0.9,
                            source="deterministic",
                            thumbnail_path=sf.mid_jpg_path,
                            suggested_fixes=["swap_to_backup_asset", "rehunt_shot", "adjust_shot_duration"],
                        )
                    )

            # 5) Source black-bars check via FFmpeg cropdetect
            if seg.asset_path and Path(seg.asset_path).is_file() and seg.source_kind == "video":
                bars = detect_black_bars_cropdetect(Path(seg.asset_path))
                if bars is not None:
                    bar_frac, crop_s = bars
                    metrics_by_shot[sid]["black_bars"] = crop_s
                    issues.append(
                        Issue(
                            scope="shot",
                            shot_id=sid,
                            type="exposure_problem",
                            severity="minor",
                            evidence=f"Source video for '{sid}' contains letterbox/pillarbox black bars ({bar_frac:.0%}, crop={crop_s}).",
                            measured_value=bar_frac,
                            confidence=0.78,
                            source="deterministic",
                            thumbnail_path=sf.mid_jpg_path,
                            suggested_fixes=["swap_to_backup_asset", "rehunt_shot"],
                        )
                    )

    return issues, metrics_by_shot
