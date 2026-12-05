"""Plugin registry storing enabled and gracefully-disabled plugins."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from daddykaido.errors import PluginError
from daddykaido.plugins.manifest import PluginManifest, PluginType


@dataclass
class RegisteredPlugin:
    """Runtime record for a discovered plugin (either active or safely disabled)."""

    name: str
    manifest: PluginManifest | None
    directory: Path
    enabled: bool = True
    callable_entry: Callable[..., Any] | None = None
    error: str | None = None

    @property
    def plugin_type(self) -> PluginType | str:
        return self.manifest.type if self.manifest else "unknown"

    def invoke(self, **kwargs: Any) -> Any:
        """Execute the plugin entry callable with defaults merged from params_schema."""
        if not self.enabled or self.callable_entry is None or self.manifest is None:
            raise PluginError(
                f"Plugin '{self.name}' is disabled or unavailable ({self.error or 'not loaded'}).",
                fix_hint="Check 'daddykaido plugins list' to inspect plugin errors.",
            )
        merged_params: dict[str, Any] = {}
        for param_name, spec in self.manifest.params_schema.items():
            if spec.default is not None:
                merged_params[param_name] = spec.default
        merged_params.update(kwargs)
        return self.callable_entry(**merged_params)


class PluginRegistry:
    """Instance-scoped collection of discovered plugins."""

    def __init__(self) -> None:
        self._plugins: dict[str, RegisteredPlugin] = {}

    def register(self, record: RegisteredPlugin) -> None:
        """Store a loaded or disabled plugin record."""
        self._plugins[record.name] = record

    def get(self, name: str) -> RegisteredPlugin | None:
        """Retrieve a plugin record by name (including disabled ones)."""
        return self._plugins.get(name)

    def require_enabled(self, name: str) -> RegisteredPlugin:
        """Return an enabled plugin by name or raise PluginError."""
        rec = self._plugins.get(name)
        if rec is None:
            raise PluginError(
                f"Plugin '{name}' is not installed.",
                fix_hint="Run 'daddykaido plugins list' to view installed plugins.",
            )
        if not rec.enabled:
            raise PluginError(
                f"Plugin '{name}' is disabled due to load error: {rec.error}",
                fix_hint="Fix the plugin code/manifest and re-run.",
            )
        return rec

    def list_all(self, include_disabled: bool = True) -> list[RegisteredPlugin]:
        """List discovered plugins sorted by name."""
        items = list(self._plugins.values())
        if not include_disabled:
            items = [p for p in items if p.enabled]
        return sorted(items, key=lambda p: p.name)

    def enabled_names(self) -> set[str]:
        """Return set of enabled plugin names for project validation."""
        return {name for name, rec in self._plugins.items() if rec.enabled}
