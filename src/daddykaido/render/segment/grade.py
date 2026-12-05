"""Per-shot exposure normalization (`signalstats` YAVG) and unified `StyleBible` color grading + `.cube` LUT + vignette + grain."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from daddykaido.media.ffmpeg import find_binary
from daddykaido.project.models import StyleBible
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.filtergraph import FilterGraph, PathVal, StreamRef

_YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)")


@dataclass(frozen=True)
class GradePreset:
    """Parametric FFmpeg `eq` + `colorbalance` + `vignette` + `noise` preset mapped from `StyleBible.color_grade`."""

    contrast: float = 1.0
    brightness: float = 0.0
    saturation: float = 1.0
    gamma: float = 1.0
    rs: float = 0.0  # shadows R
    bs: float = 0.0  # shadows B
    rh: float = 0.0  # highlights R
    bh: float = 0.0  # highlights B
    vignette_angle: float = 0.0
    grain_strength: int = 0


BUILTIN_GRADE_PRESETS: dict[str, GradePreset] = {
    "neutral": GradePreset(),
    "cinematic_warm": GradePreset(
        contrast=1.07, saturation=1.08, gamma=0.97, rs=-0.03, bs=0.04, rh=0.06, bh=-0.05, vignette_angle=0.34
    ),
    "cinematic_teal_orange": GradePreset(
        contrast=1.10, saturation=1.12, gamma=0.96, rs=-0.07, bs=0.08, rh=0.09, bh=-0.07, vignette_angle=0.38
    ),
    "cool_tech": GradePreset(
        contrast=1.08, saturation=0.95, gamma=1.02, rs=-0.04, bs=0.07, rh=-0.02, bh=0.06, vignette_angle=0.28
    ),
    "moody_dark": GradePreset(
        contrast=1.14, brightness=-0.03, saturation=0.86, gamma=0.92, rs=-0.02, bs=0.04, vignette_angle=0.45, grain_strength=5
    ),
    "vintage_film": GradePreset(
        contrast=1.04, brightness=0.01, saturation=0.88, gamma=1.03, rs=0.03, bs=-0.03, rh=0.05, bh=-0.05, vignette_angle=0.42, grain_strength=8
    ),
    "high_contrast_punch": GradePreset(contrast=1.16, saturation=1.18, gamma=0.98, vignette_angle=0.30),
}


def measure_clip_luma(
    media_path: Path | str,
    in_point: float = 0.0,
    caps: FFmpegCapabilities | None = None,
) -> float | None:
    """Sample up to 5 frames via `signalstats,metadata=print` and return mean luma `YAVG` (`0..255`)."""
    if caps is not None and not caps.has_filter("signalstats"):
        return None
    p = Path(media_path)
    if not p.is_file():
        return None
    try:
        ff = (caps.ffmpeg_path if caps and caps.ffmpeg_path else None) or str(find_binary("ffmpeg"))
        cmd = [
            ff,
            "-hide_banner",
            "-ss",
            f"{max(0.0, in_point):.3f}",
            "-i",
            str(p),
            "-vf",
            "scale=160:90,signalstats,metadata=mode=print",
            "-frames:v",
            "5",
            "-an",
            "-f",
            "null",
            "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, check=False)
        vals = [float(m.group(1)) for m in _YAVG_RE.finditer((proc.stdout or "") + "\n" + (proc.stderr or ""))]
        return (sum(vals) / len(vals)) if vals else None
    except (OSError, subprocess.SubprocessError):
        return None


def compute_exposure_brightness_delta(measured_luma: float | None, target_luma: float = 118.0) -> float:
    """Compute gentle bounded `eq=brightness=...` offset (`-0.12 .. +0.12`) so stock clips match exposure."""
    if measured_luma is None or measured_luma <= 1.0:
        return 0.0
    raw_delta = (target_luma - measured_luma) / 255.0 * 0.55
    return round(max(-0.12, min(0.12, raw_delta)), 4)


def resolve_lut_path(grade_name: str, extra_dirs: list[Path] | None = None) -> Path | None:
    """Resolve an optional `.cube` 3D LUT file if `grade_name` points to a `.cube` file or named style LUT."""
    cand = Path(grade_name).expanduser()
    if cand.suffix.lower() == ".cube" and cand.is_file():
        return cand.resolve()
    for folder in extra_dirs or []:
        f = folder.expanduser() / f"{grade_name}.cube"
        if f.is_file():
            return f.resolve()
    return None


def append_color_grade(
    graph: FilterGraph,
    stream: StreamRef,
    style: StyleBible,
    *,
    exposure_delta: float = 0.0,
    extra_vignette: bool = False,
    flash_start_frames: int = 0,
    fps: float = 30.0,
    lut_dirs: list[Path] | None = None,
    caps: FFmpegCapabilities | None = None,
) -> StreamRef:
    """Append exposure normalization + unified `StyleBible` grade + optional `.cube` LUT + topic-shift flash."""
    cur = stream
    grade_id = (style.grade or "neutral").strip()
    preset = BUILTIN_GRADE_PRESETS.get(grade_id, BUILTIN_GRADE_PRESETS["cinematic_warm"] if "warm" in grade_id else GradePreset())

    tot_bright = round(max(-0.35, min(0.35, preset.brightness + exposure_delta)), 4)
    if (caps is None or caps.has_filter("eq")) and (
        abs(preset.contrast - 1.0) > 1e-3
        or abs(tot_bright) > 1e-3
        or abs(preset.saturation - 1.0) > 1e-3
        or abs(preset.gamma - 1.0) > 1e-3
    ):
        cur = graph.add(
            "eq",
            cur,
            contrast=preset.contrast,
            brightness=tot_bright,
            saturation=preset.saturation,
            gamma=preset.gamma,
        )

    if (caps is None or caps.has_filter("colorbalance")) and any(
        abs(v) > 1e-3 for v in (preset.rs, preset.bs, preset.rh, preset.bh)
    ):
        cur = graph.add("colorbalance", cur, rs=preset.rs, bs=preset.bs, rh=preset.rh, bh=preset.bh)

    lut_file = resolve_lut_path(grade_id, lut_dirs)
    if lut_file is not None and (caps is None or caps.has_filter("lut3d")):
        cur = graph.add("lut3d", cur, file=PathVal(lut_file))

    vig = preset.vignette_angle if preset.vignette_angle > 0 else (0.28 if extra_vignette else 0.0)
    if vig > 0 and (caps is None or caps.has_filter("vignette")):
        cur = graph.add("vignette", cur, angle=round(vig, 4))

    if preset.grain_strength > 0 and (caps is None or caps.has_filter("noise")):
        cur = graph.add("noise", cur, alls=preset.grain_strength, allf="t")

    if flash_start_frames > 0 and (caps is None or caps.has_filter("eq")):
        flash_dur = max(1.0 / fps, flash_start_frames / fps)
        cur = graph.add(
            "eq",
            cur,
            brightness=f"if(lt(t,{flash_dur:.4f}),0.28*(1-t/{flash_dur:.4f}),0)",
            eval="frame",
        )
    return cur
