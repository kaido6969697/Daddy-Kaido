"""Timeline command system, registry, and transactional batch runner."""

from __future__ import annotations

from typing import Any

from daddykaido.commands.audio import SetAudioGainCommand
from daddykaido.commands.base import BaseCommand, make_result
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


def __getattr__(name: str) -> Any:
    """Lazily resolve cross-phase commands & registry helpers to prevent package import cycles."""
    if name == "ImportVoiceoverCommand":
        from daddykaido.hear.importer import ImportVoiceoverCommand

        return ImportVoiceoverCommand
    if name == "ApplyShotPlanCommand":
        from daddykaido.brain.apply import ApplyShotPlanCommand

        return ApplyShotPlanCommand
    if name in ("ResolveAssetCommand", "SwapAssetCommand"):
        from daddykaido.hunt import apply as hunt_apply

        return getattr(hunt_apply, name)
    if name in ("SetExportCommand", "RenderProjectCommand"):
        from daddykaido.render import commands as render_commands

        return getattr(render_commands, name)
    if name == "CommandRegistry":
        from daddykaido.commands.registry import CommandRegistry

        return CommandRegistry
    if name in ("describe_commands", "execute_batch"):
        from daddykaido.commands import batch

        return getattr(batch, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AddCaptionBlockCommand",
    "AddClipCommand",
    "AddMarkerCommand",
    "AddTrackCommand",
    "AddTransitionCommand",
    "ApplyEffectCommand",
    "ApplyShotPlanCommand",
    "BaseCommand",
    "CommandRegistry",
    "DeleteClipCommand",
    "ImportVoiceoverCommand",
    "MoveClipCommand",
    "RemoveEffectCommand",
    "ResolveAssetCommand",
    "RippleDeleteCommand",
    "SetAudioGainCommand",
    "SetKeyframeCommand",
    "SetStyleCommand",
    "SplitClipCommand",
    "SwapAssetCommand",
    "TrimClipCommand",
    "describe_commands",
    "execute_batch",
    "make_result",
]
