"""Commands for clip effects and transitions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.commands.clips import find_clip_anywhere
from daddykaido.errors import CommandError
from daddykaido.project.models import Effect, Transition, generate_short_id


class ApplyEffectArgs(BaseModel):
    """Arguments for apply_effect."""

    clip_id: str
    plugin: str
    params: dict[str, Any] = Field(default_factory=dict)
    effect_id: str | None = None


class ApplyEffectCommand(BaseCommand):
    """Attach a plugin effect to a visual or audio clip."""

    command_name = "apply_effect"
    description = "Apply a registered effect plugin (e.g. zoom_effect) with parameters to a clip."
    args_model = ApplyEffectArgs

    def _apply(self) -> dict[str, object]:
        _, clip, _ = find_clip_anywhere(self.project, self.params.clip_id)
        fx_id = self.params.effect_id or generate_short_id("fx")
        effect = Effect(id=fx_id, plugin=self.params.plugin, params=dict(self.params.params))
        clip.effects.append(effect)
        return make_result(
            True,
            f"Applied effect '{self.params.plugin}' ({fx_id}) to clip '{clip.id}'.",
            {"clip_id": clip.id, "effect_id": fx_id, "plugin": self.params.plugin},
        )


class RemoveEffectArgs(BaseModel):
    """Arguments for remove_effect."""

    clip_id: str
    effect_id: str | None = None
    plugin: str | None = None


class RemoveEffectCommand(BaseCommand):
    """Remove an effect from a clip by effect_id or plugin name."""

    command_name = "remove_effect"
    description = "Remove an effect from a clip by effect_id or plugin name."
    args_model = RemoveEffectArgs

    def _apply(self) -> dict[str, object]:
        if not self.params.effect_id and not self.params.plugin:
            raise CommandError(
                "Either effect_id or plugin must be provided to remove_effect.",
                fix_hint="Specify 'effect_id' or 'plugin' in remove_effect params.",
            )
        _, clip, _ = find_clip_anywhere(self.project, self.params.clip_id)
        before_count = len(clip.effects)
        if self.params.effect_id:
            clip.effects = [fx for fx in clip.effects if fx.id != self.params.effect_id]
        elif self.params.plugin:
            clip.effects = [fx for fx in clip.effects if fx.plugin != self.params.plugin]
        removed = before_count - len(clip.effects)
        if removed == 0:
            raise CommandError(
                f"No matching effect found on clip '{clip.id}'.",
                fix_hint="Check effect IDs on the clip with 'daddykaido summary'.",
            )
        return make_result(
            True,
            f"Removed {removed} effect(s) from clip '{clip.id}'.",
            {"clip_id": clip.id, "removed_count": removed},
        )


class AddTransitionArgs(BaseModel):
    """Arguments for add_transition."""

    clip_id: str
    plugin: str = "fade_transition"
    side: Literal["in", "out"] = "in"
    duration: float = Field(default=0.5, gt=0.0)
    params: dict[str, Any] = Field(default_factory=dict)


class AddTransitionCommand(BaseCommand):
    """Set transition_in or transition_out on a visual clip."""

    command_name = "add_transition"
    description = "Attach an incoming or outgoing transition plugin (e.g. fade_transition) to a visual clip."
    args_model = AddTransitionArgs

    def _apply(self) -> dict[str, object]:
        _, clip, is_audio = find_clip_anywhere(self.project, self.params.clip_id)
        if is_audio:
            raise CommandError(
                f"Clip '{clip.id}' is an audio clip; use fade_in/fade_out via set_audio_gain instead.",
                fix_hint="Target a video or overlay clip for visual transitions.",
            )
        if self.params.duration > clip.duration:
            raise CommandError(
                f"Transition duration ({self.params.duration}s) exceeds clip duration ({clip.duration}s).",
                fix_hint="Use a transition duration shorter than the clip duration.",
            )
        trans = Transition(plugin=self.params.plugin, duration=self.params.duration, params=dict(self.params.params))
        if self.params.side == "in":
            clip.transition_in = trans
        else:
            clip.transition_out = trans
        return make_result(
            True,
            f"Set transition_{self.params.side} '{self.params.plugin}' ({self.params.duration:.2f}s) on '{clip.id}'.",
            {"clip_id": clip.id, "side": self.params.side, "plugin": self.params.plugin},
        )
