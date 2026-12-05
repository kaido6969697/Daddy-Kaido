"""Deterministic 'style learn REFERENCE.mp4' visual DNA extractor using FFmpeg + NumPy."""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import numpy as np
from pydantic import BaseModel, Field

from daddykaido.brain.llm_call import BrainLLMCaller
from daddykaido.brain.prompts import PromptTemplate
from daddykaido.brain.style.bible import ColorGradeParams, ExtendedStyleBible, build_style_bible
from daddykaido.brain.style.presets import discover_style_presets, save_user_style_preset
from daddykaido.brain.models import StoryBlueprint
from daddykaido.errors import MediaError
from daddykaido.media.ffmpeg import find_binary

_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_DIM_RE = re.compile(r"Stream #.*Video:.*?,\s*(\d{2,5})x(\d{2,5})\b")


class ReferenceDNA(BaseModel):
    """Measurable visual editing & color DNA extracted deterministically from a reference video."""

    source_path: str
    duration_s: float = 0.0
    width: int = 1920
    height: int = 1080
    aspect_ratio: str = "16:9"
    scene_cut_times: list[float] = Field(default_factory=list)
    shot_count: int = 1
    avg_shot_length_s: float = 0.0
    min_shot_length_s: float = 0.0
    median_shot_length_s: float = 0.0
    p90_shot_length_s: float = 0.0
    cuts_per_minute: float = 0.0
    dominant_palette_hex: list[str] = Field(default_factory=list)
    mean_brightness: float = 0.5
    std_contrast: float = 0.2
    mean_saturation: float = 0.4
    has_black_bars: bool = False


def _simplify_aspect(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "16:9"
    ratio = width / float(height)
    if abs(ratio - 9 / 16) < 0.06:
        return "9:16"
    if abs(ratio - 16 / 9) < 0.08:
        return "16:9"
    if abs(ratio - 1.0) < 0.06:
        return "1:1"
    if abs(ratio - 4 / 5) < 0.06:
        return "4:5"
    g = math.gcd(width, height)
    return f"{width // g}:{height // g}"


def _probe_dimensions_and_duration(ffmpeg_bin: str, video_path: Path) -> tuple[int, int, float]:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(video_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    stderr = proc.stderr or ""
    width, height = 1280, 720
    dim_m = _VIDEO_DIM_RE.search(stderr)
    if dim_m:
        width, height = int(dim_m.group(1)), int(dim_m.group(2))

    duration = 0.0
    dur_m = _DURATION_RE.search(stderr)
    if dur_m:
        h, m, s = int(dur_m.group(1)), int(dur_m.group(2)), float(dur_m.group(3))
        duration = round(h * 3600 + m * 60 + s, 4)
    return width, height, duration


def _detect_scene_cuts(ffmpeg_bin: str, video_path: Path, threshold: float = 0.3) -> list[float]:
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-i",
            str(video_path),
            "-vf",
            f"select='gt(scene,{threshold})',showinfo",
            "-an",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    cuts: list[float] = []
    for m in _PTS_TIME_RE.finditer(proc.stderr or ""):
        t = round(float(m.group(1)), 3)
        if t > 0.08 and (not cuts or (t - cuts[-1]) >= 0.15):
            cuts.append(t)
    return cuts


def _sample_rgb_frames(ffmpeg_bin: str, video_path: Path, sample_w: int = 64, sample_h: int = 64) -> np.ndarray:
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-vf",
            f"fps=2,scale={sample_w}:{sample_h}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    frame_bytes = sample_w * sample_h * 3
    n_frames = len(proc.stdout) // frame_bytes
    if n_frames <= 0:
        return np.zeros((1, sample_h, sample_w, 3), dtype=np.uint8)
    arr = np.frombuffer(proc.stdout[: n_frames * frame_bytes], dtype=np.uint8)
    return arr.reshape((n_frames, sample_h, sample_w, 3))


def _extract_dominant_palette(frames: np.ndarray, top_k: int = 4) -> list[str]:
    flat = frames.reshape(-1, 3).astype(np.int32)
    # Quantize RGB into 32-step buckets (8x8x8 = 512 bins) and compute mean RGB of top populated bins
    bins = ((flat[:, 0] // 32) << 6) | ((flat[:, 1] // 32) << 3) | (flat[:, 2] // 32)
    uniq, counts = np.unique(bins, return_counts=True)
    order = np.argsort(-counts)
    hex_colors: list[str] = []
    for idx in order[: max(top_k * 2, 4)]:
        mask = bins == uniq[idx]
        mean_rgb = np.clip(np.round(flat[mask].mean(axis=0)), 0, 255).astype(int)
        hex_code = f"#{mean_rgb[0]:02X}{mean_rgb[1]:02X}{mean_rgb[2]:02X}"
        if hex_code not in hex_colors:
            hex_colors.append(hex_code)
        if len(hex_colors) >= top_k:
            break
    return hex_colors or ["#111111", "#FFFFFF", "#FFD600"]


def extract_reference_dna(video_path: Path | str, scene_threshold: float = 0.3) -> ReferenceDNA:
    """Measure scene cuts, shot-length distribution, RGB palette, luminance/contrast, aspect ratio, and black bars."""
    src = Path(video_path).expanduser().resolve()
    if not src.is_file():
        raise MediaError(f"Reference video not found: '{src}'.", fix_hint="Provide an existing MP4/MOV video path.")

    ffmpeg_bin = str(find_binary("ffmpeg"))
    width, height, duration = _probe_dimensions_and_duration(ffmpeg_bin, src)
    cuts = _detect_scene_cuts(ffmpeg_bin, src, threshold=scene_threshold)
    frames = _sample_rgb_frames(ffmpeg_bin, src)

    if duration <= 0.0:
        duration = round(max(1.0, frames.shape[0] / 2.0), 3)

    boundaries = [0.0, *[c for c in cuts if c < duration - 0.05], duration]
    lengths = np.array([max(0.05, boundaries[i + 1] - boundaries[i]) for i in range(len(boundaries) - 1)], dtype=np.float64)

    norm_rgb = frames.astype(np.float32) / 255.0
    luma = 0.2126 * norm_rgb[..., 0] + 0.7152 * norm_rgb[..., 1] + 0.0722 * norm_rgb[..., 2]
    mean_bri = float(np.mean(luma))
    std_con = float(np.std(luma))

    c_max = np.max(norm_rgb, axis=-1)
    c_min = np.min(norm_rgb, axis=-1)
    sat = np.where(c_max > 1e-4, (c_max - c_min) / np.maximum(c_max, 1e-4), 0.0)
    mean_sat = float(np.mean(sat))

    # Detect top/bottom letterbox or left/right pillarbox bars (outer 10% dark while center is brighter)
    h_band = max(2, frames.shape[1] // 10)
    w_band = max(2, frames.shape[2] // 10)
    center_luma = float(np.mean(luma[:, h_band:-h_band, w_band:-w_band]))
    top_bot_dark = float(np.mean(luma[:, :h_band, :])) < 0.04 and float(np.mean(luma[:, -h_band:, :])) < 0.04
    left_right_dark = float(np.mean(luma[:, :, :w_band])) < 0.04 and float(np.mean(luma[:, :, -w_band:])) < 0.04
    has_bars = bool(center_luma > 0.12 and (top_bot_dark or left_right_dark))

    cpm = round((len(cuts) / max(duration, 0.1)) * 60.0, 2)
    return ReferenceDNA(
        source_path=str(src),
        duration_s=round(duration, 3),
        width=width,
        height=height,
        aspect_ratio=_simplify_aspect(width, height),
        scene_cut_times=cuts,
        shot_count=int(len(lengths)),
        avg_shot_length_s=round(float(np.mean(lengths)), 3),
        min_shot_length_s=round(float(np.min(lengths)), 3),
        median_shot_length_s=round(float(np.median(lengths)), 3),
        p90_shot_length_s=round(float(np.percentile(lengths, 90)), 3),
        cuts_per_minute=cpm,
        dominant_palette_hex=_extract_dominant_palette(frames),
        mean_brightness=round(mean_bri, 4),
        std_contrast=round(std_con, 4),
        mean_saturation=round(mean_sat, 4),
        has_black_bars=has_bars,
    )


def dna_to_style_bible(
    dna: ReferenceDNA,
    preset_name: str = "learned-reference",
    description_hint: str = "",
    llm_caller: BrainLLMCaller | None = None,
    style_template: PromptTemplate | None = None,
) -> ExtendedStyleBible:
    """Convert extracted ReferenceDNA into a bounded ExtendedStyleBible (with optional LLM refinement)."""
    bri_offset = max(-0.25, min(0.25, round((dna.mean_brightness - 0.50) * 0.5, 3)))
    contrast_val = max(0.80, min(1.40, round(0.85 + dna.std_contrast * 1.4, 3)))
    sat_val = max(0.40, min(1.45, round(0.65 + dna.mean_saturation * 1.1, 3)))
    motion_int = max(0.20, min(0.95, round(min(1.0, dna.cuts_per_minute / 35.0), 2)))

    proposal = ExtendedStyleBible(
        preset_name=preset_name,
        description=description_hint or f"Learned from {Path(dna.source_path).name} ({dna.cuts_per_minute} cuts/min, {dna.aspect_ratio}).",
        palette=dna.dominant_palette_hex,
        fonts=["Inter-Bold", "DejaVuSans-Bold"],
        grade="reference_learned",
        color_grade=ColorGradeParams(brightness=bri_offset, contrast=contrast_val, saturation=sat_val, temperature=0.0),
        motion_style="dynamic" if motion_int >= 0.6 else "deliberate",
        motion_intensity=motion_int,
        caption_style="basic_captions",
        caption_position="center" if dna.aspect_ratio == "9:16" else "bottom",
        transition_set=["cut"] if dna.cuts_per_minute >= 20 else ["cut", "fade_transition"],
        music_mood="focused_driving_beat" if motion_int >= 0.6 else "investigative_pulse",
        sfx_density=round(min(0.85, max(0.2, motion_int * 0.8)), 2),
        visual_keywords=["cinematic b-roll", "clean composition"],
    )

    if description_hint and llm_caller is not None and not llm_caller.offline and style_template is not None:
        presets = discover_style_presets()
        presets[preset_name] = proposal
        bp = StoryBlueprint(logline=description_hint, niche="reference", tone="matched")
        proposal = build_style_bible(presets, bp, user_brief=description_hint, llm_caller=llm_caller, style_template=style_template)
        proposal.palette = dna.dominant_palette_hex
        proposal.preset_name = preset_name
    return proposal


def learn_style_from_reference(
    video_path: Path | str,
    save_as: str,
    user_styles_dir: Path | str,
    description_hint: str = "",
    scene_threshold: float = 0.3,
    llm_caller: BrainLLMCaller | None = None,
    style_template: PromptTemplate | None = None,
) -> tuple[ReferenceDNA, ExtendedStyleBible, Path]:
    """Extract ReferenceDNA, build a StyleBible, and save it as a reusable YAML preset."""
    dna = extract_reference_dna(video_path, scene_threshold=scene_threshold)
    bible = dna_to_style_bible(dna, preset_name=save_as, description_hint=description_hint, llm_caller=llm_caller, style_template=style_template)
    saved_path = save_user_style_preset(bible, save_as, user_styles_dir)
    return dna, bible, saved_path
