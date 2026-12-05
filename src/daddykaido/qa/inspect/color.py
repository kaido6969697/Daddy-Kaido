"""Deterministic color consistency & perceptual near-duplicate shot inspector (StyleBible palette + Phase 4 dHash)."""

from __future__ import annotations

from typing import Any

import numpy as np

from daddykaido.hunt.rank.phash import compute_dhash_from_gray, hamming_distance_hex
from daddykaido.project.models import StyleBible
from daddykaido.qa.config_models import QAInspectThresholdsConfig
from daddykaido.qa.inspect.frames import ExtractedShotFrames, rgb_to_luma
from daddykaido.qa.models import Issue


def _parse_hex_rgb(hex_str: str) -> np.ndarray | None:
    clean = hex_str.strip().lstrip("#")
    if len(clean) == 6:
        try:
            return np.array([int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)], dtype=np.float32)
        except ValueError:
            return None
    return None


def _downsample_gray_9x8(luma: np.ndarray) -> np.ndarray:
    """Bilinear-style block downsample of `(H, W)` float32 luma into `(8, 9)` uint8 for Phase 4 64-bit dHash."""
    h, w = luma.shape
    ys = np.linspace(0, h, 9, dtype=int)
    xs = np.linspace(0, w, 10, dtype=int)
    out = np.zeros((8, 9), dtype=np.uint8)
    for r in range(8):
        y0, y1 = ys[r], max(ys[r] + 1, ys[r + 1])
        for c in range(9):
            x0, x1 = xs[c], max(xs[c] + 1, xs[c + 1])
            out[r, c] = int(np.clip(round(float(np.mean(luma[y0:y1, x0:x1]))), 0, 255))
    return out


def inspect_color_and_duplicates(
    shot_frames: list[ExtractedShotFrames],
    style: StyleBible,
    thresholds: QAInspectThresholdsConfig,
) -> tuple[list[Issue], dict[str, dict[str, Any]]]:
    """Check per-shot RGB stats vs `StyleBible` palette, neighbor color jumps, and 64-bit dHash near-duplicates."""
    issues: list[Issue] = []
    stats_by_shot: dict[str, dict[str, Any]] = {}
    palette_vecs = [v for v in (_parse_hex_rgb(hx) for hx in style.palette) if v is not None]

    mean_rgbs: list[tuple[str, np.ndarray, str]] = []
    dhashes: list[tuple[str, str, str]] = []

    for sf in shot_frames:
        mean_rgb = np.mean(sf.mid_rgb.astype(np.float32), axis=(0, 1))
        luma = rgb_to_luma(sf.mid_rgb)
        dh = compute_dhash_from_gray(_downsample_gray_9x8(luma))
        pal_dist = (
            float(min(np.linalg.norm(mean_rgb - pv) for pv in palette_vecs))
            if palette_vecs
            else 0.0
        )

        stats_by_shot[sf.shot_id] = {
            "mean_rgb": [round(float(x), 1) for x in mean_rgb],
            "palette_min_distance": round(pal_dist, 1),
            "dhash": dh,
        }
        mean_rgbs.append((sf.shot_id, mean_rgb, sf.mid_jpg_path))
        dhashes.append((sf.shot_id, dh, sf.mid_jpg_path))

    # 1) Neighbor jarring color jumps
    for i in range(1, len(mean_rgbs)):
        prev_sid, prev_rgb, _ = mean_rgbs[i - 1]
        cur_sid, cur_rgb, cur_thumb = mean_rgbs[i]
        delta = float(np.linalg.norm(cur_rgb - prev_rgb))
        stats_by_shot[cur_sid]["prev_rgb_delta"] = round(delta, 1)
        if delta > thresholds.color_jump_rgb_delta_max:
            issues.append(
                Issue(
                    scope="shot",
                    shot_id=cur_sid,
                    type="color_jump",
                    severity="minor",
                    evidence=f"Jarring RGB color jump from '{prev_sid}' to '{cur_sid}' (delta={delta:.1f} > {thresholds.color_jump_rgb_delta_max:.1f}).",
                    measured_value=round(delta, 1),
                    confidence=0.82,
                    source="deterministic",
                    thumbnail_path=cur_thumb,
                    suggested_fixes=["adjust_grade", "change_transition"],
                )
            )

    # 2) Near-duplicate shots via 64-bit dHash (ignore uniform flat cards whose dHash is all-zeros)
    seen_duplicates: set[str] = set()
    for i in range(len(dhashes)):
        sid_a, dh_a, _ = dhashes[i]
        if dh_a == "0000000000000000":
            continue
        for j in range(i + 1, len(dhashes)):
            sid_b, dh_b, thumb_b = dhashes[j]
            if dh_b == "0000000000000000" or sid_b in seen_duplicates:
                continue
            dist = hamming_distance_hex(dh_a, dh_b)
            if dist <= thresholds.near_duplicate_hamming_max:
                seen_duplicates.add(sid_b)
                issues.append(
                    Issue(
                        scope="shot",
                        shot_id=sid_b,
                        type="near_duplicate",
                        severity="major",
                        evidence=f"Shot '{sid_b}' is visually near-identical to earlier shot '{sid_a}' (dHash Hamming={dist} <= {thresholds.near_duplicate_hamming_max}).",
                        measured_value=dist,
                        confidence=0.92,
                        source="deterministic",
                        thumbnail_path=thumb_b,
                        suggested_fixes=["rehunt_shot", "swap_to_backup_asset"],
                    )
                )

    return issues, stats_by_shot
