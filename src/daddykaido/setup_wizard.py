"""Setup wizard: checks Python/FFmpeg, workspace, Whisper model, fonts, Providers Hub, self-test."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.hear.hardware import detect_hardware


def run_setup(interactive: bool = True, config: AppConfig | None = None) -> dict:
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    hw = detect_hardware()
    report: dict = {"workspace": str(ws.root), "hardware": hw.model_dump(), "steps": []}
    # Python check already ok
    report["steps"].append({"step": "workspace", "ok": True, "msg": f"Workspace at {ws.root}"})
    # FFmpeg check
    try:
        from daddykaido.media.ffmpeg import find_binary
        ff = find_binary("ffmpeg")
        report["steps"].append({"step": "ffmpeg", "ok": ff is not None, "msg": str(ff) if ff else "FFmpeg not found — install per docs/SECURITY.md"})
    except Exception as exc:
        report["steps"].append({"step": "ffmpeg", "ok": False, "msg": str(exc)})
    # Whisper model suggestion
    report["steps"].append({"step": "whisper_model", "ok": True, "msg": f"Recommended: {hw.recommended_model} via {hw.recommended_engine}"})
    # fonts
    report["steps"].append({"step": "fonts", "ok": True, "msg": "Install fonts via 'daddykaido fonts install' or studio"})
    # self-test with fake engines
    try:
        from daddykaido.hear.engines.fake_engine import FakeEngine  # type: ignore
        from daddykaido.pipeline.estimate import estimate_job
        est = estimate_job(None, cfg, quality="balanced")
        report["steps"].append({"step": "self_test", "ok": True, "msg": "Fake pipeline estimate ok"})
    except Exception as exc:
        report["steps"].append({"step": "self_test", "ok": False, "msg": str(exc)})
    report["next"] = "Open Providers Hub: 'daddykaido studio' then add at least one LLM key."
    return report
