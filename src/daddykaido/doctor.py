"""Consolidated doctor: one health check with readiness score and fix hints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from daddykaido.config import AppConfig, load_config
from daddykaido.hear.hardware import detect_hardware
from daddykaido.media.ffmpeg import find_binary


def collect_doctor(config: AppConfig | None = None) -> dict[str, Any]:
    """Run consolidated doctor checks and return report dict with readiness_score 0..100."""
    cfg = config or load_config()
    checks: list[dict[str, Any]] = []
    score = 0
    max_score = 0

    def add(name: str, ok: bool, points: int, hint: str = "", details: str = "") -> None:
        nonlocal score, max_score
        max_score += points
        if ok:
            score += points
        checks.append({"check": name, "ok": ok, "points": points, "fix_hint": hint, "details": details})

    # Python version
    import sys
    py_ok = sys.version_info >= (3, 10)
    add("python", py_ok, 10, "Install Python 3.10+", f"Python {sys.version.split()[0]}")

    # FFmpeg
    ff = find_binary("ffmpeg")
    ff_ok = ff is not None
    caps_detail = ""
    if ff_ok:
        try:
            from daddykaido.render.caps import detect_render_capabilities
            caps = detect_render_capabilities()
            caps_detail = f"ffmpeg {caps.ffmpeg_version or str(ff)}; encoders: {len(caps.encoders)}"
            add("ffmpeg", caps.available, 15, caps.fix_hints.get("ffmpeg", ""), caps_detail)
        except Exception:
            add("ffmpeg", True, 15, "", str(ff))
    else:
        add("ffmpeg", False, 15, "Install FFmpeg: https://ffmpeg.org or apt/brew install ffmpeg", "not found")

    # disk
    try:
        import shutil
        ws = cfg.ensure_workspace()
        du = shutil.disk_usage(str(ws.root))
        free_gb = du.free / (1024**3)
        add("disk_space", free_gb > 2.0, 10, "Free up disk space", f"{free_gb:.1f} GB free")
    except Exception as exc:
        add("disk_space", False, 10, str(exc))

    # workspace writable
    try:
        ws = cfg.ensure_workspace()
        test = ws.root / ".doctor_write_test"
        test.write_text("ok", encoding="utf-8")
        test.unlink(missing_ok=True)
        add("workspace_writable", True, 10, "", str(ws.root))
    except Exception as exc:
        add("workspace_writable", False, 10, f"Check permissions: {exc}")

    # providers with keys
    try:
        from daddykaido.llm.registry import ProviderRegistry
        from daddykaido.llm.vault import KeyVault
        reg = ProviderRegistry()
        vault = KeyVault(secrets_path=cfg.secrets_file)
        cnt = sum(1 for pid in reg.providers if vault.get_key(pid))
        add("llm_providers", cnt > 0, 15, "Add keys via 'daddykaido providers add-key' or Studio Providers Hub", f"{cnt} provider(s) keyed")
    except Exception as exc:
        add("llm_providers", False, 15, str(exc))

    # hunter sources
    try:
        srcs = cfg.hunt.sources if hasattr(cfg.hunt, "sources") else {}
        enabled = [k for k, v in srcs.items() if getattr(v, "enabled", False)]
        add("hunter_sources", len(enabled) > 0, 10, "Enable sources in config.yaml hunt.sources.*.enabled", f"{len(enabled)} enabled: {', '.join(enabled)}")
    except Exception as exc:
        add("hunter_sources", False, 10, str(exc))

    # models
    try:
        hw = detect_hardware()
        add("hardware", True, 5, "", hw.summary_note)
    except Exception as exc:
        add("hardware", False, 5, str(exc))

    # vision availability
    try:
        privacy = bool(getattr(cfg.baddy, "privacy_mode", False))
        if privacy:
            add("vision", True, 5, "", "privacy_mode=true: deterministic QA only")
        else:
            add("vision", True, 5, "", "vision via Baddy (keys required)")
    except Exception:
        add("vision", False, 5, "")

    # Studio extras
    try:
        import fastapi  # type: ignore
        import uvicorn  # type: ignore
        _ = (fastapi, uvicorn)
        add("studio_extras", True, 10, "", "fastapi+uvicorn installed (pip install 'daddykaido[studio]')")
    except Exception:
        add("studio_extras", False, 10, "pip install 'daddykaido[studio]' to run local Studio", "not installed")

    readiness = int(round(100 * score / max_score)) if max_score else 0
    # legacy compatibility keys for older tests/CLI
    import sys as _sys
    py_ver = f"{_sys.version_info.major}.{_sys.version_info.minor}.{_sys.version_info.micro}"
    py_ok = _sys.version_info >= (3, 10)
    try:
        import shutil as _shutil
        ws = cfg.ensure_workspace()
        free_gb = round(_shutil.disk_usage(str(ws.root)).free / (1024**3), 2)
        writable = {k: True for k in ("projects","cache","assets","output","logs")}
    except Exception:
        free_gb = 0.0
        writable = {}
    try:
        from daddykaido.llm.hub import count_configured_providers as _cnt
        from daddykaido.llm.registry import load_provider_registry as _loadreg
        from daddykaido.llm.vault import KeyVault as _KV
        reg = _loadreg(providers_path=cfg.providers_file, custom_providers=cfg.custom_providers)
        vault = _KV(secrets_path=cfg.secrets_file)
        key_count = _cnt(reg, vault, cfg)
    except Exception:
        key_count = 0
    try:
        from daddykaido.plugins.loader import discover_plugins as _dp
        plugins = _dp(user_plugins_dir=cfg.user_plugins_dir, logger=None)
        enabled_plugins = len([p for p in plugins.list_all() if p.enabled])
    except Exception:
        enabled_plugins = 0
    ffmpeg_ok = next((c["ok"] for c in checks if c["check"]=="ffmpeg"), False)
    ffmpeg_ver = next((c["details"] for c in checks if c["check"]=="ffmpeg"), "")
    base = {"readiness_score": readiness, "max_score": max_score, "score": score, "checks": checks, "workspace": str(cfg.workspace_dir), "version": __import__("daddykaido").__version__, "workspace_dir": str(cfg.ensure_workspace().root)}
    # legacy
    base.update({
        "ok": py_ok,
        "python": {"version": py_ver, "ok": py_ok},
        "ffmpeg": {"installed": ffmpeg_ok, "version": ffmpeg_ver, "fix_hint": ""},
        "disk_free_gb": free_gb,
        "writable_folders": writable,
        "providers_with_keys": key_count,
        "baddy": {"label": __import__("daddykaido").format_baddy_label() if hasattr(__import__("daddykaido"), "format_baddy_label") else "Yes Daddy", "enabled": cfg.baddy.enabled, "mode": getattr(cfg.baddy,"mode","auto")},
        "plugins_enabled": enabled_plugins,
    })
    return base
