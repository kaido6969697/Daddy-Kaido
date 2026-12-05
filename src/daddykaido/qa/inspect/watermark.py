"""Deterministic source-asset watermark/logo & burned-in text likelihood detector (pure NumPy, ~5 sampled frames)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from daddykaido.qa.config_models import QAInspectThresholdsConfig
from daddykaido.qa.inspect.frames import rgb_to_luma, sample_media_frames
from daddykaido.qa.models import Issue
from daddykaido.render.plan import RenderPlan


def _edge_magnitude_map(luma: np.ndarray, threshold: float = 26.0) -> np.ndarray:
    """Return boolean `(H, W)` strong-gradient edge map via central finite differences."""
    gx = np.zeros_like(luma)
    gy = np.zeros_like(luma)
    gx[:, 1:-1] = np.abs(luma[:, 2:] - luma[:, :-2]) * 0.5
    gy[1:-1, :] = np.abs(luma[2:, :] - luma[:-2, :]) * 0.5
    mag = np.hypot(gx, gy)
    return mag >= threshold


def analyze_source_watermark_and_text(
    frames_rgb: list[np.ndarray],
    thresholds: QAInspectThresholdsConfig,
) -> dict[str, Any]:
    """Detect static high-edge corner/center watermarks across >=2 frames plus dense horizontal text bands."""
    if not frames_rgb:
        return {"watermark_flag": False, "text_in_frame_flag": False, "watermark_confidence": 0.0, "text_likelihood": 0.0}

    lumas = np.stack([rgb_to_luma(f) for f in frames_rgb], axis=0)  # (N, H, W)
    n_frames, h, w = lumas.shape
    mean_luma = np.mean(lumas, axis=0)
    edges = _edge_magnitude_map(mean_luma, threshold=24.0)

    # Temporal standard deviation per pixel (only meaningful when moving video has >= 3 frames & overall motion)
    temporal_std = np.std(lumas, axis=0) if n_frames >= 3 else np.zeros((h, w), dtype=np.float32)
    global_motion_std = float(np.median(temporal_std)) if n_frames >= 3 else 0.0

    ch, cw = max(12, int(h * 0.20)), max(16, int(w * 0.26))
    regions: dict[str, tuple[slice, slice]] = {
        "top_left": (slice(0, ch), slice(0, cw)),
        "top_right": (slice(0, ch), slice(w - cw, w)),
        "bottom_left": (slice(h - ch, h), slice(0, cw)),
        "bottom_right": (slice(h - ch, h), slice(w - cw, w)),
        "center_band": (slice(int(h * 0.42), int(h * 0.58)), slice(int(w * 0.25), int(w * 0.75))),
    }

    best_wm_region = ""
    best_wm_conf = 0.0
    best_edge_density = 0.0

    bg_edge_density = float(np.mean(edges[ch : h - ch, cw : w - cw])) if (h > 2 * ch and w > 2 * cw) else float(np.mean(edges))

    for r_name, (ys, xs) in regions.items():
        reg_edges = edges[ys, xs]
        edge_dens = float(np.mean(reg_edges))
        if edge_dens < thresholds.watermark_edge_density_min:
            continue
        if n_frames >= 3 and global_motion_std >= 4.0:
            # Moving video: watermark pixels stay static while background moves!
            edge_temp_std = float(np.median(temporal_std[ys, xs][reg_edges])) if np.any(reg_edges) else 99.0
            if edge_temp_std <= thresholds.watermark_temporal_std_max:
                conf = min(0.95, 0.55 + (edge_dens - thresholds.watermark_edge_density_min) * 1.4)
                if conf > best_wm_conf:
                    best_wm_conf, best_wm_region, best_edge_density = conf, r_name, edge_dens
        else:
            # Still image or static clip: flag corner only when corner edge density sharply exceeds interior
            if r_name != "center_band" and edge_dens >= max(thresholds.watermark_edge_density_min + 0.06, bg_edge_density * 2.4):
                conf = min(0.85, 0.50 + (edge_dens - bg_edge_density) * 1.1)
                if conf > best_wm_conf:
                    best_wm_conf, best_wm_region, best_edge_density = conf, r_name, edge_dens

    # Horizontal text-band likelihood: split middle 70% height into 10 horizontal strips and check vertical-stroke density
    vert_edges = np.abs(mean_luma[:, 2:] - mean_luma[:, :-2]) >= 32.0
    band_scores: list[float] = []
    n_strips = 10
    strip_h = max(4, h // n_strips)
    for bi in range(1, n_strips - 1):
        y0, y1 = bi * strip_h, min(h, (bi + 1) * strip_h)
        strip = vert_edges[y0:y1, int(w * 0.1) : int(w * 0.9)]
        if strip.size > 0:
            band_scores.append(float(np.mean(strip)))
    max_band = max(band_scores) if band_scores else 0.0
    median_band = float(np.median(band_scores)) if band_scores else 0.0
    text_flag = max_band >= thresholds.text_band_edge_min and max_band >= median_band * 2.1
    text_likelihood = round(min(1.0, max_band / max(0.05, thresholds.text_band_edge_min)), 3) if text_flag else round(max_band, 3)

    return {
        "watermark_flag": best_wm_conf >= 0.55,
        "watermark_region": best_wm_region,
        "watermark_confidence": round(best_wm_conf, 3),
        "watermark_edge_density": round(best_edge_density, 3),
        "text_in_frame_flag": bool(text_flag),
        "text_likelihood": text_likelihood,
    }


def inspect_source_watermarks(
    plan: RenderPlan,
    thresholds: QAInspectThresholdsConfig,
    cache_dir: Path | None = None,
    thumbs_by_shot: dict[str, str] | None = None,
    only_shots: set[str] | None = None,
) -> tuple[list[Issue], dict[str, dict[str, Any]]]:
    """Sample ~5 frames from every non-generated source asset and flag likely watermarks or burned-in text."""
    issues: list[Issue] = []
    stats_by_shot: dict[str, dict[str, Any]] = {}
    thumbs = thumbs_by_shot or {}

    for seg in plan.segments:
        if only_shots is not None and seg.shot_id not in only_shots:
            continue
        if seg.source_kind == "generated" or not seg.asset_path:
            continue
        src_path = Path(seg.asset_path)
        if not src_path.is_file():
            continue

        frames = sample_media_frames(src_path, count=5, target_width=thresholds.frame_sample_width, cache_dir=cache_dir)
        res = analyze_source_watermark_and_text(frames, thresholds)
        stats_by_shot[seg.shot_id] = res

        if res["watermark_flag"]:
            issues.append(
                Issue(
                    scope="shot",
                    shot_id=seg.shot_id,
                    type="watermark_or_logo",
                    severity="major",
                    evidence=(
                        f"Likely static watermark/logo in '{res['watermark_region']}' of source asset "
                        f"(edge_density={res['watermark_edge_density']:.2f}, conf={res['watermark_confidence']:.2f})."
                    ),
                    measured_value=res["watermark_edge_density"],
                    confidence=float(res["watermark_confidence"]),
                    source="deterministic",
                    thumbnail_path=thumbs.get(seg.shot_id, ""),
                    suggested_fixes=["rehunt_shot", "swap_to_backup_asset"],
                )
            )
        elif res["text_in_frame_flag"]:
            issues.append(
                Issue(
                    scope="shot",
                    shot_id=seg.shot_id,
                    type="brand_or_text_in_frame",
                    severity="minor",
                    evidence=f"Dense horizontal text-like edge band in source asset (likelihood={res['text_likelihood']:.2f}).",
                    measured_value=res["text_likelihood"],
                    confidence=0.68,
                    source="deterministic",
                    thumbnail_path=thumbs.get(seg.shot_id, ""),
                    suggested_fixes=["swap_to_backup_asset", "rehunt_shot"],
                )
            )

    return issues, stats_by_shot
