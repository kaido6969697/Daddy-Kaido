"""Safe auto-discovery and dynamic loading of built-in and user plugins."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any, Callable

from daddykaido import __version__
from daddykaido.errors import PluginError
from daddykaido.plugins.events import EventBus
from daddykaido.plugins.manifest import check_version_compatible, load_plugin_manifest
from daddykaido.plugins.registry import PluginRegistry, RegisteredPlugin


def default_builtin_plugins_dir() -> Path:
    """Locate the repository/installed plugins_builtin directory."""
    repo_candidate = Path(__file__).resolve().parents[3] / "plugins_builtin"
    if repo_candidate.is_dir():
        return repo_candidate
    pkg_candidate = Path(__file__).resolve().parent / "builtin"
    return pkg_candidate


def _load_entry_callable(plugin_dir: Path, entry_spec: str, plugin_name: str) -> Callable[..., Any]:
    """Import '<file.py>:<callable>' from plugin_dir without polluting sys.modules collisions."""
    if ":" in entry_spec:
        rel_file, func_name = entry_spec.split(":", 1)
    else:
        rel_file, func_name = entry_spec, "build_filter"

    module_path = (plugin_dir / rel_file).resolve()
    if not module_path.is_file():
        raise PluginError(
            f"Entry file '{module_path}' declared by plugin '{plugin_name}' does not exist.",
            fix_hint="Ensure 'entry' in plugin.yaml points to an existing .py file.",
        )

    module_id = f"daddykaido_plugin_{plugin_name}"
    spec = importlib.util.spec_from_file_location(module_id, module_path)
    if spec is None or spec.loader is None:
        raise PluginError(f"Could not create module spec for '{module_path}'.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    target = getattr(module, func_name, None)
    if not callable(target):
        raise PluginError(
            f"Entry callable '{func_name}' not found or not callable in '{module_path}'.",
            fix_hint=f"Define a function 'def {func_name}(...):' inside {rel_file}.",
        )
    return target


def _load_single_plugin_dir(
    plugin_dir: Path,
    engine_version: str,
    logger: logging.Logger,
    event_bus: EventBus | None,
) -> RegisteredPlugin:
    """Load one plugin directory; catch ANY exception so broken plugins never crash the app."""
    manifest_file = plugin_dir / "plugin.yaml"
    fallback_name = plugin_dir.name
    manifest = None
    try:
        manifest = load_plugin_manifest(manifest_file)
        fallback_name = manifest.name
        if not check_version_compatible(manifest.requires, engine_version):
            msg = (
                f"Plugin '{manifest.name}' requires Daddy Kaido '{manifest.requires}', "
                f"current engine is '{engine_version}'."
            )
            logger.warning(msg)
            rec = RegisteredPlugin(
                name=manifest.name,
                manifest=manifest,
                directory=plugin_dir,
                enabled=False,
                error=msg,
            )
            if event_bus:
                event_bus.emit("plugin.disabled", {"name": rec.name, "reason": msg})
            return rec

        entry_fn = _load_entry_callable(plugin_dir, manifest.entry, manifest.name)
        rec = RegisteredPlugin(
            name=manifest.name,
            manifest=manifest,
            directory=plugin_dir,
            enabled=True,
            callable_entry=entry_fn,
        )
        if event_bus:
            event_bus.emit("plugin.loaded", {"name": rec.name, "type": manifest.type})
        return rec
    except Exception as exc:
        err_text = f"{type(exc).__name__}: {exc}"
        logger.warning("Disabling broken plugin in '%s': %s", plugin_dir, err_text)
        if event_bus:
            event_bus.emit("plugin.disabled", {"name": fallback_name, "reason": err_text})
        return RegisteredPlugin(
            name=fallback_name,
            manifest=manifest,
            directory=plugin_dir,
            enabled=False,
            error=err_text,
        )


def discover_plugins(
    search_dirs: list[Path] | None = None,
    user_plugins_dir: Path | None = None,
    engine_version: str = __version__,
    logger: logging.Logger | None = None,
    event_bus: EventBus | None = None,
) -> PluginRegistry:
    """Discover all plugins across built-in and user folders safely."""
    log = logger or logging.getLogger("daddykaido.plugins")
    registry = PluginRegistry()

    dirs_to_scan: list[Path] = []
    if search_dirs is not None:
        dirs_to_scan.extend(search_dirs)
    else:
        dirs_to_scan.append(default_builtin_plugins_dir())
    if user_plugins_dir is not None:
        dirs_to_scan.append(user_plugins_dir)

    for root in dirs_to_scan:
        expanded = Path(root).expanduser()
        if not expanded.is_dir():
            continue
        for child in sorted(expanded.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name.startswith(".") or child.name.startswith("__"):
                continue
            if not (child / "plugin.yaml").exists():
                continue
            record = _load_single_plugin_dir(child, engine_version=engine_version, logger=log, event_bus=event_bus)
            registry.register(record)

    return registry
