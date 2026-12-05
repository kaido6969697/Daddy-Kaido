"""Shared runtime context and JSON/Rich output helpers for CLI commands."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import typer
from rich.console import Console

from daddykaido import __version__, ensure_utf8_console, format_baddy_label
from daddykaido.config import AppConfig, load_config, resolve_default_config_path
from daddykaido.errors import DaddyKaidoError
from daddykaido.llm.hub import count_configured_providers
from daddykaido.llm.registry import ProviderRegistry, load_provider_registry
from daddykaido.llm.vault import KeyVault
from daddykaido.logging_setup import setup_logging
from daddykaido.media.ffmpeg import detect_ffmpeg, ffmpeg_install_hint
from daddykaido.plugins.loader import discover_plugins

JsonOpt = typer.Option(False, "--json", help="Emit machine-readable JSON output.")


class RuntimeBundle:
    """Initialized per-invocation services with zero global mutable state."""

    def __init__(self, config_path: Path | None = None) -> None:
        ensure_utf8_console()
        self.config_path = resolve_default_config_path(config_path)
        self.config: AppConfig = load_config(self.config_path)
        self.workspace = self.config.ensure_workspace()
        self.registry: ProviderRegistry = load_provider_registry(
            providers_path=self.config.providers_file,
            custom_providers=self.config.custom_providers,
        )
        self.vault = KeyVault(secrets_path=self.config.secrets_file)
        env_var_names = [p.key_env_var for p in self.registry.list_all() if p.key_env_var]
        raw_secrets = self.vault.all_raw_secrets(env_vars=env_var_names)
        self.logger, self.redactor = setup_logging(
            log_dir=self.workspace.logs,
            level=self.config.log_level,
            known_secrets=raw_secrets,
            console_output=False,
        )
        self.console = Console(legacy_windows=False)


def emit_output(payload: dict[str, Any], as_json: bool, human_text: str | None = None) -> None:
    """Print deterministic JSON when --json is set, otherwise human-readable output."""
    ensure_utf8_console()
    if as_json:
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    elif human_text is not None:
        Console(legacy_windows=False).print(human_text)
    else:
        Console(legacy_windows=False).print_json(data=payload)


def handle_cli_error(exc: Exception, as_json: bool) -> None:
    """Format DaddyKaidoError (or unexpected error) cleanly with fix_hint and exit 1."""
    if isinstance(exc, DaddyKaidoError):
        err_dict = exc.to_dict()
    else:
        err_dict = {
            "error_type": type(exc).__name__,
            "error_code": "UNEXPECTED_ERROR",
            "message": str(exc),
            "fix_hint": "Run 'daddykaido doctor' or inspect workspace logs.",
            "details": {},
        }
    if as_json:
        typer.echo(json.dumps({"ok": False, "error": err_dict}, indent=2, ensure_ascii=False))
    else:
        Console(stderr=True, legacy_windows=False).print(
            f"[bold red]Error ({err_dict['error_code']}):[/bold red] {err_dict['message']}\n"
            f"[yellow]Fix hint:[/yellow] {err_dict['fix_hint']}"
        )
    raise typer.Exit(code=1)


def collect_doctor_report(rt: RuntimeBundle) -> dict[str, Any]:
    """Gather environment health checks: Python, FFmpeg, disk space, writable folders, keys, plugins."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 10)

    ffmpeg_ok = False
    ffmpeg_ver = "missing"
    ffmpeg_hint = ""
    try:
        ff_info = detect_ffmpeg()
        ffmpeg_ok = True
        ffmpeg_ver = ff_info.version_line
    except DaddyKaidoError:
        ffmpeg_hint = ffmpeg_install_hint()

    usage = shutil.disk_usage(rt.workspace.root)
    free_gb = round(usage.free / (1024**3), 2)

    writable_folders: dict[str, bool] = {}
    for label, folder in (
        ("projects", rt.workspace.projects),
        ("cache", rt.workspace.cache),
        ("assets", rt.workspace.assets),
        ("output", rt.workspace.output),
        ("logs", rt.workspace.logs),
    ):
        writable_folders[label] = os.access(folder, os.W_OK)

    key_count = count_configured_providers(rt.registry, rt.vault, rt.config)
    plugins = discover_plugins(user_plugins_dir=rt.config.user_plugins_dir, logger=rt.logger)
    enabled_plugins = len([p for p in plugins.list_all() if p.enabled])

    return {
        "ok": py_ok and all(writable_folders.values()),
        "version": __version__,
        "python": {"version": py_ver, "ok": py_ok},
        "ffmpeg": {"installed": ffmpeg_ok, "version": ffmpeg_ver, "fix_hint": ffmpeg_hint},
        "disk_free_gb": free_gb,
        "writable_folders": writable_folders,
        "providers_with_keys": key_count,
        "baddy": {"label": format_baddy_label(), "enabled": rt.config.baddy.enabled, "mode": rt.config.baddy.mode},
        "plugins_enabled": enabled_plugins,
        "workspace_dir": str(rt.workspace.root),
    }
