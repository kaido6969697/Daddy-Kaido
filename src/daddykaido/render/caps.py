"""Runtime FFmpeg capability inspection, transition discovery, and graceful fallback guidance."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, Field

from daddykaido.errors import MediaError
from daddykaido.media.ffmpeg import ffmpeg_install_hint, find_binary

TRACKED_FILTERS: tuple[str, ...] = (
    "xfade",
    "zoompan",
    "ass",
    "subtitles",
    "drawtext",
    "drawbox",
    "sidechaincompress",
    "loudnorm",
    "ebur128",
    "lut3d",
    "tile",
    "blackdetect",
    "freezedetect",
    "silencedetect",
    "signalstats",
    "eq",
    "curves",
    "colorbalance",
    "vignette",
    "noise",
    "gblur",
    "boxblur",
    "overlay",
    "acrossfade",
    "adelay",
    "amix",
    "alimiter",
    "acompressor",
    "highpass",
    "equalizer",
    "tpad",
    "crop",
    "scale",
    "fps",
    "setpts",
    "atempo",
)

TRACKED_ENCODERS: tuple[str, ...] = (
    "libx264",
    "libx265",
    "aac",
    "h264_nvenc",
    "h264_qsv",
    "h264_videotoolbox",
    "h264_vaapi",
    "hevc_nvenc",
    "hevc_videotoolbox",
)

_VER_NUM_RE = re.compile(r"version\s+[nN]?(\d+)\.(\d+)")
_XFADE_ITEM_RE = re.compile(r"^\s+([a-z][a-z0-9_]+)\s+(-?\d+)\s+\.\.FV")


class FFmpegCapabilities(BaseModel):
    """Runtime snapshot of FFmpeg version, filters, encoders, xfade transitions, and fix_hints."""

    available: bool = False
    ffmpeg_path: str = ""
    ffprobe_available: bool = False
    version_banner: str = ""
    major_version: int = 0
    minor_version: int = 0
    meets_recommended_5_1: bool = False
    is_termux: bool = False
    filters: dict[str, bool] = Field(default_factory=dict)
    encoders: dict[str, bool] = Field(default_factory=dict)
    xfade_transitions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    fix_hints: dict[str, str] = Field(default_factory=dict)

    def has_filter(self, name: str) -> bool:
        return bool(self.filters.get(name, False))

    def has_encoder(self, name: str) -> bool:
        return bool(self.encoders.get(name, False))

    def has_xfade_transition(self, name: str) -> bool:
        return self.has_filter("xfade") and (name in self.xfade_transitions)

    def without_features(
        self,
        missing_filters: Iterable[str] = (),
        missing_encoders: Iterable[str] = (),
        missing_transitions: Iterable[str] = (),
    ) -> FFmpegCapabilities:
        """Return a copy with simulated missing filters/encoders/transitions (used for fallback testing)."""
        f_map = dict(self.filters)
        for mf in missing_filters:
            f_map[mf] = False
        e_map = dict(self.encoders)
        for me in missing_encoders:
            e_map[me] = False
        xf = [t for t in self.xfade_transitions if t not in set(missing_transitions)]
        copy_caps = self.model_copy(update={"filters": f_map, "encoders": e_map, "xfade_transitions": xf})
        copy_caps.warnings, copy_caps.fix_hints = _build_warnings_and_hints(copy_caps)
        return copy_caps


def _run_text(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, check=False)
        return (proc.stdout or "") + "\n" + (proc.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _parse_version_numbers(banner: str) -> tuple[int, int]:
    m = _VER_NUM_RE.search(banner)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 0, 0


def _build_warnings_and_hints(caps: FFmpegCapabilities) -> tuple[list[str], dict[str, str]]:
    warnings: list[str] = []
    hints: dict[str, str] = {}
    if not caps.available:
        warnings.append("FFmpeg binary is not installed or not on PATH.")
        hints["ffmpeg"] = ffmpeg_install_hint()
        return warnings, hints

    if (caps.major_version, caps.minor_version) != (0, 0) and (caps.major_version, caps.minor_version) < (5, 1):
        warnings.append(f"FFmpeg {caps.major_version}.{caps.minor_version} is older than recommended FFmpeg >= 5.1.")
        hints["version"] = "Upgrade to FFmpeg 5.1+ for full xfade transitions, tpad, and linear loudnorm support."

    if not caps.has_filter("ass"):
        warnings.append("Filter 'ass' (libass) is missing; styled captions will fall back to 'drawtext' or burn-free subtitle track.")
        hints["ass"] = "Install an FFmpeg build compiled with --enable-libass (e.g. 'brew install ffmpeg' or full gyan.dev build)."
    if not caps.has_filter("drawtext"):
        warnings.append("Filter 'drawtext' (libfreetype) is missing; generated text cards require libass or pre-rendered ASS.")
        hints["drawtext"] = "Install an FFmpeg build compiled with --enable-libfreetype and --enable-libharfbuzz."
    if not caps.has_filter("xfade"):
        warnings.append("Filter 'xfade' is missing; transitions will degrade cleanly to frame-accurate hard cuts / fades.")
        hints["xfade"] = "Upgrade to FFmpeg 4.3+ (5.1+ recommended) for xfade transitions."
    if not caps.has_filter("sidechaincompress"):
        warnings.append("Filter 'sidechaincompress' is missing; music ducking will fall back to keyframed volume envelopes.")
        hints["sidechaincompress"] = "Use a standard FFmpeg 5.1+ build with lavfi audio dynamics filters enabled."
    if not caps.has_filter("loudnorm"):
        warnings.append("Filter 'loudnorm' is missing; mastering will fall back to static gain + alimiter.")
        hints["loudnorm"] = "Use FFmpeg compiled with EBU R128 loudnorm filter."
    if not caps.has_encoder("libx264"):
        warnings.append("Software encoder 'libx264' is missing; falling back to available H.264/MPEG-4 encoder.")
        hints["libx264"] = "Install FFmpeg with --enable-gpl --enable-libx264."
    return warnings, hints


def detect_render_capabilities(ffmpeg_bin: str | Path | None = None) -> FFmpegCapabilities:
    """Inspect the active FFmpeg binary (`-version`, `-filters`, `-encoders`, `-h filter=xfade`) without global state."""
    is_termux = bool(os.environ.get("TERMUX_VERSION") or Path("/data/data/com.termux").exists())
    try:
        ff_path = Path(ffmpeg_bin).expanduser().resolve() if ffmpeg_bin else find_binary("ffmpeg")
    except MediaError:
        caps = FFmpegCapabilities(available=False, is_termux=is_termux)
        caps.warnings, caps.fix_hints = _build_warnings_and_hints(caps)
        return caps

    ffprobe_ok = True
    try:
        find_binary("ffprobe")
    except MediaError:
        ffprobe_ok = False

    ver_out = _run_text([str(ff_path), "-version"])
    banner = (ver_out.strip().splitlines() or [""])[0].strip()
    maj, min_v = _parse_version_numbers(banner)
    meets_51 = (maj > 5) or (maj == 5 and min_v >= 1) or (maj == 0 and "--enable-libx264" in ver_out)

    filters_out = _run_text([str(ff_path), "-hide_banner", "-filters"])
    filter_map: dict[str, bool] = {}
    for fname in TRACKED_FILTERS:
        filter_map[fname] = bool(re.search(rf"\s{re.escape(fname)}\s", filters_out))

    enc_out = _run_text([str(ff_path), "-hide_banner", "-encoders"])
    enc_map: dict[str, bool] = {}
    for ename in TRACKED_ENCODERS:
        enc_map[ename] = bool(re.search(rf"\s{re.escape(ename)}\s", enc_out))

    xfade_names: list[str] = []
    if filter_map.get("xfade"):
        xf_out = _run_text([str(ff_path), "-hide_banner", "-h", "filter=xfade"])
        for line in xf_out.splitlines():
            m = _XFADE_ITEM_RE.match(line)
            if m and m.group(1) != "custom":
                xfade_names.append(m.group(1))

    caps = FFmpegCapabilities(
        available=True,
        ffmpeg_path=str(ff_path),
        ffprobe_available=ffprobe_ok,
        version_banner=banner,
        major_version=maj,
        minor_version=min_v,
        meets_recommended_5_1=meets_51,
        is_termux=is_termux,
        filters=filter_map,
        encoders=enc_map,
        xfade_transitions=sorted(set(xfade_names)),
    )
    caps.warnings, caps.fix_hints = _build_warnings_and_hints(caps)
    return caps
