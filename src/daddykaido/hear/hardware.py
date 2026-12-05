"""Hardware detection (CPU cores, RAM, CUDA via ctranslate2, OS/Termux) and STT model recommendations."""

from __future__ import annotations

import os
import platform
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

WhisperModelName = Literal["tiny", "base", "small", "medium", "large-v3"]


class HardwareProfile(BaseModel):
    """Detected host capabilities and recommended speech recognition configuration."""

    os_name: str
    machine: str
    is_termux: bool
    cpu_cores: int
    ram_gb: float
    cuda_available: bool
    cuda_device_count: int = 0
    faster_whisper_installed: bool = False
    whisper_cpp_found: bool = False
    recommended_engine: str = "faster_whisper"
    recommended_model: WhisperModelName = "small"
    recommended_compute_type: str = "int8"
    estimated_realtime_factor: float = 2.0
    summary_note: str = ""


def _detect_ram_gb() -> float:
    """Cross-platform total physical RAM detection using stdlib only."""
    try:
        if hasattr(os, "sysconf") and "SC_PAGE_SIZE" in os.sysconf_names and "SC_PHYS_PAGES" in os.sysconf_names:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                return round((pages * page_size) / (1024**3), 2)
    except (ValueError, OSError):
        pass

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return round(int(parts[1]) / (1024**2), 2)

    if platform.system().lower().startswith("win"):
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))  # type: ignore[attr-defined]
            return round(stat.ullTotalPhys / (1024**3), 2)
        except Exception:
            pass
    return 4.0


def _detect_cuda_and_faster_whisper() -> tuple[bool, int, bool]:
    cuda_ok = False
    cuda_count = 0
    fw_installed = False
    try:
        import ctranslate2  # type: ignore[import-not-found]

        get_cnt = getattr(ctranslate2, "get_cuda_device_count", None)
        if callable(get_cnt):
            cuda_count = int(get_cnt())
            cuda_ok = cuda_count > 0
    except Exception:
        pass
    try:
        import faster_whisper  # type: ignore[import-not-found]  # noqa: F401

        fw_installed = True
    except Exception:
        fw_installed = False
    return cuda_ok, cuda_count, fw_installed


def detect_hardware(whisper_cpp_bin: str = "whisper-cli") -> HardwareProfile:
    """Inspect CPU, RAM, CUDA, Termux, and installed STT backends to recommend optimal Whisper settings."""
    import shutil

    sys_name = platform.system()
    machine = platform.machine()
    is_termux = bool(os.environ.get("TERMUX_VERSION") or Path("/data/data/com.termux").exists())
    cores = max(1, os.cpu_count() or 2)
    ram_gb = _detect_ram_gb()
    cuda_ok, cuda_count, fw_installed = _detect_cuda_and_faster_whisper()
    wcpp_found = bool(shutil.which(whisper_cpp_bin) or shutil.which("whisper-cpp") or shutil.which("main"))

    if cuda_ok:
        rec_model: WhisperModelName = "large-v3" if ram_gb >= 12.0 else "medium"
        compute_type = "float16"
        speed_x = 12.0
        rec_engine = "faster_whisper"
    elif is_termux or ram_gb < 3.5 or cores <= 2:
        rec_model = "tiny" if ram_gb < 2.5 else "base"
        compute_type = "int8"
        speed_x = 1.2
        rec_engine = "whisper_cpp" if wcpp_found and not fw_installed else "faster_whisper"
    elif ram_gb < 7.5:
        rec_model = "base" if cores < 4 else "small"
        compute_type = "int8"
        speed_x = 2.2
        rec_engine = "faster_whisper"
    else:
        rec_model = "small" if cores < 8 else "medium"
        compute_type = "int8"
        speed_x = round(min(6.0, 0.55 * cores), 1)
        rec_engine = "faster_whisper"

    note = (
        f"{cores} CPU core(s), {ram_gb} GB RAM, CUDA={'yes' if cuda_ok else 'no'}"
        f"{' (Termux)' if is_termux else ''} -> use '{rec_model}' ({compute_type}, ~{speed_x}x realtime)."
    )
    return HardwareProfile(
        os_name=sys_name,
        machine=machine,
        is_termux=is_termux,
        cpu_cores=cores,
        ram_gb=ram_gb,
        cuda_available=cuda_ok,
        cuda_device_count=cuda_count,
        faster_whisper_installed=fw_installed,
        whisper_cpp_found=wcpp_found,
        recommended_engine=rec_engine,
        recommended_model=rec_model,
        recommended_compute_type=compute_type,
        estimated_realtime_factor=speed_x,
        summary_note=note,
    )
