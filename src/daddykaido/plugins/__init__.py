"""Plugin architecture: manifest validation, fault-tolerant loader, registry, and event bus."""

from daddykaido.plugins.events import EventBus
from daddykaido.plugins.loader import default_builtin_plugins_dir, discover_plugins
from daddykaido.plugins.manifest import (
    PluginManifest,
    PluginParamSpec,
    PluginType,
    check_version_compatible,
    load_plugin_manifest,
)
from daddykaido.plugins.registry import PluginRegistry, RegisteredPlugin

__all__ = [
    "EventBus",
    "PluginManifest",
    "PluginParamSpec",
    "PluginRegistry",
    "PluginType",
    "RegisteredPlugin",
    "check_version_compatible",
    "default_builtin_plugins_dir",
    "discover_plugins",
    "load_plugin_manifest",
]
