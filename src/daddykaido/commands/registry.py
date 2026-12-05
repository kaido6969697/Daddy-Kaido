"""Central command registry and machine-readable schema introspection for AI agents."""

from __future__ import annotations

from typing import Any

from daddykaido.brain.apply import ApplyShotPlanCommand
from daddykaido.commands.audio import SetAudioGainCommand
from daddykaido.commands.base import BaseCommand
from daddykaido.commands.captions import AddCaptionBlockCommand
from daddykaido.commands.clips import (
    AddClipCommand,
    DeleteClipCommand,
    MoveClipCommand,
    RippleDeleteCommand,
    SetKeyframeCommand,
    SplitClipCommand,
    TrimClipCommand,
)
from daddykaido.commands.effects import (
    AddTransitionCommand,
    ApplyEffectCommand,
    RemoveEffectCommand,
)
from daddykaido.commands.tracks import AddMarkerCommand, AddTrackCommand, SetStyleCommand
from daddykaido.errors import CommandError
from daddykaido.hear.importer import ImportVoiceoverCommand
from daddykaido.hunt.apply import ResolveAssetCommand, SwapAssetCommand
from daddykaido.project.models import Project
from daddykaido.render.commands import RenderProjectCommand, SetExportCommand

try:  # Phase 6 QA commands are optional at import time (no hard dependency cycle)
    from daddykaido.qa.commands import QA_COMMAND_CLASSES as _QA_COMMAND_CLASSES
except Exception:
    _QA_COMMAND_CLASSES: list[type[BaseCommand]] = []  # type: ignore[no-redef]

BUILTIN_COMMAND_CLASSES: list[type[BaseCommand]] = [
    AddTrackCommand,
    AddClipCommand,
    TrimClipCommand,
    SplitClipCommand,
    MoveClipCommand,
    DeleteClipCommand,
    RippleDeleteCommand,
    SetKeyframeCommand,
    ApplyEffectCommand,
    RemoveEffectCommand,
    AddTransitionCommand,
    AddCaptionBlockCommand,
    SetAudioGainCommand,
    AddMarkerCommand,
    SetStyleCommand,
    ImportVoiceoverCommand,
    ApplyShotPlanCommand,
    ResolveAssetCommand,
    SwapAssetCommand,
    SetExportCommand,
    RenderProjectCommand,
] + list(_QA_COMMAND_CLASSES)


class CommandRegistry:
    """Instance-scoped registry mapping command names to BaseCommand subclasses."""

    def __init__(self, include_builtins: bool = True) -> None:
        self._commands: dict[str, type[BaseCommand]] = {}
        if include_builtins:
            for cmd_cls in BUILTIN_COMMAND_CLASSES:
                self.register(cmd_cls)

    def register(self, command_cls: type[BaseCommand]) -> None:
        """Register a BaseCommand subclass under its command_name."""
        if not command_cls.command_name:
            raise CommandError("Command class must define a non-empty command_name.")
        self._commands[command_cls.command_name] = command_cls

    def get(self, name: str) -> type[BaseCommand]:
        """Look up a command class by name or raise CommandError."""
        if name not in self._commands:
            available = ", ".join(sorted(self._commands.keys()))
            raise CommandError(
                f"Unknown command '{name}'.",
                fix_hint=f"Available commands: {available}",
            )
        return self._commands[name]

    def create(self, command_name: str, project: Project, **kwargs: Any) -> BaseCommand:
        """Instantiate a bound command ready for execute()/undo()/redo()."""
        cmd_cls = self.get(command_name)
        return cmd_cls(project, **kwargs)

    def names(self) -> list[str]:
        """Return sorted list of registered command names."""
        return sorted(self._commands.keys())

    def describe_all(self, command_name: str | None = None) -> dict[str, Any]:
        """Return machine-readable JSON schemas for all commands (or a single command)."""
        targets = [self.get(command_name)] if command_name else [self._commands[k] for k in self.names()]
        commands_schema: dict[str, Any] = {}
        for cls in targets:
            json_schema = cls.args_model.model_json_schema()
            commands_schema[cls.command_name] = {
                "name": cls.command_name,
                "description": cls.description,
                "parameters": json_schema,
            }
        return {
            "schema_version": "1.0",
            "command_count": len(commands_schema),
            "invocation_format": {
                "command": "<command_name>",
                "args": {"<param>": "<value>"},
            },
            "commands": commands_schema,
        }


def describe_commands(command_name: str | None = None) -> dict[str, Any]:
    """Return full machine-readable schema of all built-in commands for AI discovery."""
    return CommandRegistry(include_builtins=True).describe_all(command_name=command_name)
