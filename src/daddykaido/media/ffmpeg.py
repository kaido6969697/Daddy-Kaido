"""FFmpeg and ffprobe binary detection, version checks, progress parsing, and subprocess execution."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from daddykaido.errors import MediaError

_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_OUT_TIME_US_RE = re.compile(r"out_time_us=(\d+)")


def ffmpeg_install_hint() -> str:
    """Return a clear, OS-specific installation command hint for FFmpeg + ffprobe."""
    sys_name = platform.system().lower()
    if "windows" in sys_name:
        return "Install FFmpeg on Windows via 'winget install Gyan.FFmpeg' or 'scoop install ffmpeg', then reopen your terminal."
    if "darwin" in sys_name:
        return "Install FFmpeg on macOS via 'brew install ffmpeg'."
    if os.environ.get("TERMUX_VERSION") or Path("/data/data/com.termux").exists():
        return "Install FFmpeg on Android Termux via 'pkg install ffmpeg'."
    return "Install FFmpeg on Linux via 'sudo apt install ffmpeg' (Debian/Ubuntu) or 'sudo dnf install ffmpeg' (Fedora)."


@dataclass(frozen=True)
class FFmpegInfo:
    """Detected paths and version banner for ffmpeg and ffprobe."""

    ffmpeg_path: Path
    ffprobe_path: Path
    version_line: str


def find_binary(name: str, env_override: str | None = None) -> Path:
    """Locate ffmpeg or ffprobe binary on PATH or via explicit environment variable."""
    override_val = os.environ.get(env_override or f"DK_{name.upper()}_BIN", "").strip()
    if override_val:
        candidate = Path(override_val).expanduser()
        if candidate.is_file():
            return candidate.resolve()
    found = shutil.which(name)
    if not found:
        raise MediaError(
            f"Required media binary '{name}' was not found on PATH.",
            fix_hint=ffmpeg_install_hint(),
        )
    return Path(found).resolve()


def detect_ffmpeg() -> FFmpegInfo:
    """Verify both ffmpeg and ffprobe are installed and return their paths and version string."""
    ffmpeg_bin = find_binary("ffmpeg")
    ffprobe_bin = find_binary("ffprobe")
    try:
        proc = subprocess.run(
            [str(ffmpeg_bin), "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MediaError(f"Failed to execute '{ffmpeg_bin} -version': {exc}", fix_hint=ffmpeg_install_hint()) from exc
    if proc.returncode != 0:
        raise MediaError(
            f"'{ffmpeg_bin} -version' exited with code {proc.returncode}: {proc.stderr.strip()}",
            fix_hint=ffmpeg_install_hint(),
        )
    first_line = (proc.stdout.splitlines() or ["ffmpeg unknown"])[0].strip()
    return FFmpegInfo(ffmpeg_path=ffmpeg_bin, ffprobe_path=ffprobe_bin, version_line=first_line)


def parse_progress_seconds(text: str) -> float | None:
    """Parse latest encoded timestamp in seconds from FFmpeg stderr or -progress output."""
    us_matches = _OUT_TIME_US_RE.findall(text)
    if us_matches:
        return round(int(us_matches[-1]) / 1_000_000.0, 3)
    matches = _TIME_RE.findall(text)
    if not matches:
        return None
    hours, minutes, seconds = matches[-1]
    return round(int(hours) * 3600 + int(minutes) * 60 + float(seconds), 3)


@dataclass
class FFmpegResult:
    """Completed FFmpeg command result."""

    returncode: int
    stdout: str
    stderr: str
    last_progress_seconds: float | None = None


def run_ffmpeg(
    args: list[str],
    timeout_seconds: float = 300.0,
    on_progress: Callable[[float], None] | None = None,
) -> FFmpegResult:
    """Execute ffmpeg with timeout, capture stderr, parse progress, and raise MediaError on failure."""
    ffmpeg_bin = find_binary("ffmpeg")
    cmd = [str(ffmpeg_bin), "-hide_banner", "-nostdin", *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError(
            f"FFmpeg timed out after {timeout_seconds}s while running: {' '.join(args[:8])}",
            fix_hint="Increase render timeout or test with shorter clips.",
        ) from exc
    except OSError as exc:
        raise MediaError(f"OS error launching FFmpeg: {exc}", fix_hint=ffmpeg_install_hint()) from exc

    combined = f"{proc.stdout}\n{proc.stderr}"
    progress_s = parse_progress_seconds(combined)
    if progress_s is not None and on_progress is not None:
        on_progress(progress_s)

    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
        raise MediaError(
            f"FFmpeg failed with exit code {proc.returncode}: {tail}",
            fix_hint="Verify input media codecs/paths or inspect full stderr in details.",
            details={"returncode": proc.returncode, "stderr_tail": tail, "command": cmd},
        )

    return FFmpegResult(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        last_progress_seconds=progress_s,
    )
