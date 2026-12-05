"""Technical fitness scorer & rendition picker (resolution, orientation, fps, duration, Ken Burns overscan, file size, MP4 preference)."""

from __future__ import annotations

from daddykaido.hunt.models import Candidate, OrientationKind, RankingWeights, Rendition


def pick_best_rendition(
    candidate: Candidate,
    target_width: int = 1080,
    target_height: int = 1920,
    max_file_size_mb: float = 180.0,
) -> Rendition | None:
    """Choose the rendition that meets target resolution with minimal file size and H.264 MP4 / JPEG preference."""
    if not candidate.renditions:
        return None
    max_bytes = int(max_file_size_mb * 1024 * 1024)
    valid = [r for r in candidate.renditions if r.size == 0 or r.size <= max_bytes]
    pool = valid if valid else list(candidate.renditions)

    def _rend_sort_key(r: Rendition) -> tuple[int, int, int, int]:
        w = r.width or candidate.width
        h = r.height or candidate.height
        meets_res = 1 if (w >= target_width and h >= target_height) else 0
        # Prefer standard video/mp4 or image/jpeg over exotic containers
        good_mime = 1 if ("mp4" in r.mime.lower() or "jpeg" in r.mime.lower() or "png" in r.mime.lower()) else 0
        if meets_res:
            # Among renditions that meet target resolution, prefer smallest size / pixel count to save bandwidth!
            eff_size = r.size if r.size > 0 else (w * h)
            return (1, good_mime, -eff_size, -(w * h))
        # Otherwise pick highest available resolution
        return (0, good_mime, w * h, -r.size)

    return sorted(pool, key=_rend_sort_key, reverse=True)[0]


def score_technical_fit(
    candidate: Candidate,
    shot_duration: float,
    target_orientation: OrientationKind = "portrait",
    weights: RankingWeights | None = None,
) -> tuple[float, str, str, list[str]]:
    """Return `(tech_score_0_to_1, chosen_rendition_url, reason_str, warnings)`."""
    w_cfg = weights or RankingWeights()
    warnings: list[str] = []

    if target_orientation == "portrait":
        tw, th = 1080, 1920
    elif target_orientation == "square":
        tw, th = 1080, 1080
    else:
        tw, th = 1920, 1080

    chosen = pick_best_rendition(candidate, target_width=tw, target_height=th, max_file_size_mb=w_cfg.max_file_size_mb)
    chosen_url = chosen.url if chosen else ""
    cw = (chosen.width if chosen and chosen.width > 0 else candidate.width) or 0
    ch = (chosen.height if chosen and chosen.height > 0 else candidate.height) or 0
    cfps = (chosen.fps if chosen and chosen.fps > 0 else candidate.fps) or 0.0
    cmime = (chosen.mime if chosen else "video/mp4").lower()
    csize = chosen.size if chosen else 0

    # 1. File size hard cap check
    if csize > int(w_cfg.max_file_size_mb * 1024 * 1024):
        warnings.append(f"Rendition exceeds max_file_size_mb ({csize / (1024*1024):.1f} MB).")
        return (0.05, chosen_url, "tech=0.05 (oversized file)", warnings)

    # 2. Resolution & aspect / Ken Burns overscan score (0..0.45)
    if candidate.kind == "image":
        req_w = tw * w_cfg.ken_burns_overscan
        req_h = th * w_cfg.ken_burns_overscan
        if cw >= req_w and ch >= req_h:
            res_score = 0.45
        elif cw >= tw and ch >= th:
            res_score = 0.34
            warnings.append("Image has <1.3x Ken Burns overscan headroom.")
        elif cw > 0 and ch > 0:
            ratio = min(cw / max(1.0, req_w), ch / max(1.0, req_h))
            res_score = max(0.08, 0.34 * ratio)
        else:
            res_score = 0.22
    else:
        same_orient = candidate.orientation == target_orientation
        if same_orient and cw >= tw and ch >= th:
            res_score = 0.45
        elif same_orient and cw >= int(tw * 0.65) and ch >= int(th * 0.65):
            # e.g. 720x1280 vertical HD
            res_score = 0.38
        elif target_orientation == "portrait" and cw >= 1920 and ch >= 1080:
            # High-res landscape wide enough to center-crop cleanly for 9:16
            res_score = 0.31
        elif cw > 0 and ch > 0:
            ratio = min(1.0, (cw * ch) / float(tw * th))
            res_score = max(0.08, 0.30 * ratio)
        else:
            res_score = 0.20

    # 3. Duration vs shot_duration (0..0.35)
    if candidate.kind == "image":
        dur_score = 0.35
    else:
        dur = candidate.duration
        ideal_min = shot_duration + 0.5
        min_allowed_src = shot_duration * w_cfg.min_slowdown_factor
        if dur >= ideal_min:
            # Slight preference for reasonably concise clips (<= 45s) over huge 10-minute files
            dur_score = 0.35 if dur <= 60.0 else 0.31
        elif dur >= shot_duration:
            dur_score = 0.30
        elif dur >= min_allowed_src and dur > 0:
            dur_score = 0.20
            warnings.append(f"Clip ({dur:.2f}s) shorter than shot ({shot_duration:.2f}s); requires slow-down >= {w_cfg.min_slowdown_factor}x.")
        else:
            warnings.append(f"Clip duration ({dur:.2f}s) is too short for {shot_duration:.2f}s shot (min {min_allowed_src:.2f}s).")
            return (
                0.0,
                chosen_url,
                f"tech=0.00 (duration {dur:.2f}s too short for {shot_duration:.2f}s shot at {w_cfg.min_slowdown_factor}x limit)",
                warnings,
            )

    # 4. Frame rate & codec preference (0..0.20)
    if candidate.kind == "image":
        codec_fps_score = 0.20 if ("jpeg" in cmime or "jpg" in cmime or "png" in cmime) else 0.14
    else:
        fps_ok = 23.9 <= cfps <= 60.5
        fps_part = 0.10 if fps_ok else (0.06 if cfps == 0 else 0.03)
        codec_part = 0.10 if "mp4" in cmime else 0.05
        codec_fps_score = fps_part + codec_part

    total = round(min(1.0, max(0.0, res_score + dur_score + codec_fps_score)), 4)
    reason = f"tech={total:.2f} ({cw}x{ch}, dur={candidate.duration:.1f}s)"
    return (total, chosen_url, reason, warnings)
