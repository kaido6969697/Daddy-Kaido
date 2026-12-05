"""Deterministic caption inspector: safe-zone bounding boxes, generated-overlay & temporal card collisions, and WCAG contrast ratio."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from daddykaido.project.models import Project
from daddykaido.qa.config_models import QAInspectThresholdsConfig
from daddykaido.qa.inspect.frames import decode_rgb_frame, rgb_to_luma
from daddykaido.qa.models import Issue
from daddykaido.render.captions.layout import CaptionCard, compute_safe_margins_px, layout_project_captions
from daddykaido.render.captions.styles import CaptionStyleSpec, resolve_caption_style
from daddykaido.render.config_models import SafeZoneConfig
from daddykaido.render.plan import RenderPlan
from daddykaido.storage.cache import sha256_file


def _srgb_channel_to_linear(c_0_255: float) -> float:
    s = max(0.0, min(1.0, c_0_255 / 255.0))
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def _hex_relative_luminance(hex_rgb: str) -> float:
    clean = (hex_rgb or "#FFFFFF").strip().lstrip("#")
    if len(clean) != 6:
        clean = "FFFFFF"
    r, g, b = int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)
    return 0.2126 * _srgb_channel_to_linear(r) + 0.7152 * _srgb_channel_to_linear(g) + 0.0722 * _srgb_channel_to_linear(b)


def _luma_255_to_rel_luminance(luma_255: float) -> float:
    return _srgb_channel_to_linear(luma_255)


def wcag_contrast_ratio(lum_a: float, lum_b: float) -> float:
    """Compute WCAG 2.1 contrast ratio (`1.0..21.0`) between two relative luminances (`0..1`)."""
    hi, lo = max(lum_a, lum_b), min(lum_a, lum_b)
    return (hi + 0.05) / (lo + 0.05)


def compute_card_bbox_px(
    card: CaptionCard,
    style_spec: CaptionStyleSpec,
    width: int,
    height: int,
    safe_zones: SafeZoneConfig,
    margin_v_override: int | None = None,
) -> tuple[int, int, int, int]:
    """Compute `(x0, y0, x1, y1)` pixel bounding box on `(width, height)` canvas from Phase 5 ASS layout."""
    ml, mr, _mt, mb = compute_safe_margins_px(width, height, safe_zones)
    margin_v = mb if margin_v_override is None else int(margin_v_override)
    scale_factor = 1.35 if width > height else 1.0
    font_px = max(18, int(round(height * style_spec.font_size_ratio * scale_factor)))
    line_h = int(round(font_px * 1.24))
    max_chars = max((len(line) for line in card.lines), default=4)
    est_w = min(width, int(round(max_chars * font_px * 0.56)) + 24)
    est_h = max(line_h, len(card.lines) * line_h + 12)

    cx = width // 2
    x0 = cx - est_w // 2
    x1 = cx + est_w // 2
    if style_spec.alignment in (7, 8, 9):
        y0 = margin_v
        y1 = y0 + est_h
    elif style_spec.alignment in (4, 5, 6):
        y0 = (height - est_h) // 2
        y1 = y0 + est_h
    else:
        y1 = height - margin_v
        y0 = y1 - est_h
    return x0, y0, x1, y1


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def inspect_captions_and_legibility(
    project: Project,
    plan: RenderPlan,
    video_path: Path | None,
    safe_zones: SafeZoneConfig,
    thresholds: QAInspectThresholdsConfig,
    cache_dir: Path | None = None,
) -> tuple[list[Issue], dict[str, Any]]:
    """Verify safe-zone compliance, temporal & overlay collisions, and real-frame legibility contrast for all captions."""
    issues: list[Issue] = []
    w, h = plan.preset.width, plan.preset.height
    ml, mr, mt, mb = compute_safe_margins_px(w, h, safe_zones)

    style_id = str(project.export.get("caption_style") or project.style.caption_style or "bold_pop")
    custom_spec = project.export.get("custom_caption_style_spec")
    style_spec = CaptionStyleSpec.model_validate(custom_spec) if isinstance(custom_spec, dict) else resolve_caption_style(style_id)
    margin_v_override = project.export.get("caption_margin_v")

    cards = layout_project_captions(project, width=w, height=h, total_duration=plan.expected_final_duration)
    if not cards:
        return [], {"card_count": 0, "min_contrast": None, "style_id": style_spec.id}

    # Check raw CaptionBlocks for temporal overlaps if user/agent manually authored overlapping blocks
    raw_blocks = sorted([b for t in project.tracks if t.kind == "caption" and not t.muted for b in t.captions], key=lambda b: b.start)
    for idx in range(len(raw_blocks) - 1):
        b_cur, b_nxt = raw_blocks[idx], raw_blocks[idx + 1]
        if (b_cur.start + b_cur.duration) > b_nxt.start + 0.04:
            issues.append(
                Issue(
                    scope="caption",
                    type="caption_overlap",
                    severity="major",
                    evidence=f"Caption block '{b_cur.id}' ({b_cur.start:.2f}..{b_cur.start + b_cur.duration:.2f}s) overlaps '{b_nxt.id}' ({b_nxt.start:.2f}s).",
                    measured_value=round((b_cur.start + b_cur.duration) - b_nxt.start, 3),
                    confidence=0.98,
                    source="deterministic",
                    suggested_fixes=["move_caption", "change_caption_style"],
                )
            )
            break

    # Generated text card center boxes & lower-third overlay boxes
    gen_Windows: list[tuple[float, float, tuple[int, int, int, int], str]] = []
    for seg in plan.segments:
        if seg.source_kind == "generated":
            gx0, gy0, gx1, gy1 = int(w * 0.12), int(h * 0.34), int(w * 0.88), int(h * 0.66)
            gen_Windows.append((seg.timeline_start, seg.timeline_start + seg.timeline_duration, (gx0, gy0, gx1, gy1), seg.shot_id))
    for ov in plan.overlays:
        if ov.kind in ("lower_third", "icon_badge"):
            ox0, oy0, ox1, oy1 = int(w * 0.06), int(h * 0.72), int(w * 0.70), int(h * 0.86)
            gen_Windows.append((ov.start, ov.start + ov.duration, (ox0, oy0, ox1, oy1), f"overlay_{ov.kind}"))

    fh = sha256_file(video_path)[:16] if (video_path is not None and Path(video_path).is_file()) else ""
    scale_px_ratio = h / 1080.0
    effective_outline_px = style_spec.outline_px_1080 * scale_px_ratio

    fill_lum = _hex_relative_luminance(style_spec.primary_hex)
    outline_lum = _hex_relative_luminance(style_spec.outline_hex)
    box_lum = _hex_relative_luminance(style_spec.back_hex)

    min_contrast = 21.0
    unsafe_flagged = False
    collision_flagged = False
    low_contrast_flagged = False

    # Sample up to 12 evenly spaced cards for frame contrast so 60-card videos stay sub-second
    sample_indices = set(np.linspace(0, len(cards) - 1, min(len(cards), 12), dtype=int).tolist())

    for idx, card in enumerate(cards):
        bbox = compute_card_bbox_px(card, style_spec, w, h, safe_zones, margin_v_override=margin_v_override)
        x0, y0, x1, y1 = bbox

        # 1) Safe-zone verification
        if not unsafe_flagged and (x0 < ml - 4 or x1 > (w - mr + 4) or y0 < mt - 4 or y1 > (h - mb + 4)):
            unsafe_flagged = True
            issues.append(
                Issue(
                    scope="caption",
                    type="caption_unsafe_zone",
                    severity="major",
                    evidence=f"Caption card #{card.index} bbox {bbox} intrudes platform safe margins (L={ml}, R={w - mr}, T={mt}, B={h - mb}).",
                    measured_value={"bbox": list(bbox)},
                    confidence=0.95,
                    source="deterministic",
                    suggested_fixes=["move_caption", "change_caption_style"],
                )
            )

        # 2) Collision with generated center text cards or lower-third overlays
        if not collision_flagged:
            for gs, ge, gbox, glabel in gen_Windows:
                if card.end > gs + 0.05 and card.start < ge - 0.05 and _rects_overlap(bbox, gbox):
                    collision_flagged = True
                    issues.append(
                        Issue(
                            scope="caption",
                            type="caption_overlap",
                            severity="minor",
                            evidence=f"Caption card #{card.index} ({card.start:.2f}s) spatially overlaps '{glabel}' text region.",
                            measured_value=glabel,
                            confidence=0.86,
                            source="deterministic",
                            suggested_fixes=["move_caption", "change_caption_style"],
                        )
                    )
                    break

        # 3) Real-frame legibility contrast check
        if idx in sample_indices and video_path is not None and Path(video_path).is_file():
            mid_t = 0.5 * (card.start + card.end)
            frm = decode_rgb_frame(Path(video_path), mid_t, target_width=thresholds.frame_sample_width, cache_dir=cache_dir, file_hash=fh)
            fh_h, fh_w, _ = frm.shape
            rx0 = max(0, min(fh_w - 2, int(round(x0 * fh_w / float(w)))))
            rx1 = max(rx0 + 2, min(fh_w, int(round(x1 * fh_w / float(w)))))
            ry0 = max(0, min(fh_h - 2, int(round(y0 * fh_h / float(h)))))
            ry1 = max(ry0 + 2, min(fh_h, int(round(y1 * fh_h / float(h)))))
            patch_luma = float(np.mean(rgb_to_luma(frm[ry0:ry1, rx0:rx1])))
            bg_rel = _luma_255_to_rel_luminance(patch_luma)

            if style_spec.border_style == 3:
                eff_contrast = wcag_contrast_ratio(fill_lum, box_lum)
            elif effective_outline_px >= 2.2:
                eff_contrast = max(wcag_contrast_ratio(fill_lum, bg_rel), wcag_contrast_ratio(fill_lum, outline_lum) * 0.75)
            else:
                eff_contrast = wcag_contrast_ratio(fill_lum, bg_rel)

            min_contrast = min(min_contrast, eff_contrast)
            if not low_contrast_flagged and eff_contrast < thresholds.min_caption_contrast_ratio:
                low_contrast_flagged = True
                issues.append(
                    Issue(
                        scope="caption",
                        type="caption_low_contrast",
                        severity="major",
                        evidence=(
                            f"Caption card #{card.index} at {mid_t:.2f}s has low contrast ratio {eff_contrast:.2f} "
                            f"(< {thresholds.min_caption_contrast_ratio:.1f}) over bright/matching background (luma={patch_luma:.1f})."
                        ),
                        measured_value=round(eff_contrast, 2),
                        confidence=0.93,
                        source="deterministic",
                        suggested_fixes=["change_caption_style"],
                    )
                )

    return issues, {
        "card_count": len(cards),
        "style_id": style_spec.id,
        "min_contrast_ratio": round(min_contrast, 2),
    }
