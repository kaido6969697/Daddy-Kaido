"""Audio clip mixing and gain commands."""

from __future__ import annotations

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.commands.clips import find_clip_anywhere
from daddykaido.errors import CommandError
from daddykaido.project.models import AudioClip


class SetAudioGainArgs(BaseModel):
    """Arguments for set_audio_gain."""

    clip_id: str
    volume: float = Field(ge=0.0)
    fade_in: float | None = Field(default=None, ge=0.0)
    fade_out: float | None = Field(default=None, ge=0.0)
    ducking: bool | None = None


class SetAudioGainCommand(BaseCommand):
    """Adjust volume multiplier, fade_in, fade_out, and ducking flag on an AudioClip."""

    command_name = "set_audio_gain"
    description = "Set linear volume gain (1.0 = unity), audio fades, and ducking flag on an audio clip."
    args_model = SetAudioGainArgs

    def _apply(self) -> dict[str, object]:
        _, clip, is_audio = find_clip_anywhere(self.project, self.params.clip_id)
        if not is_audio or not isinstance(clip, AudioClip):
            raise CommandError(
                f"Clip '{clip.id}' is not an audio clip.",
                fix_hint="Pass an AudioClip ID from an audio track.",
            )
        clip.volume = self.params.volume
        if self.params.fade_in is not None:
            clip.fade_in = self.params.fade_in
        if self.params.fade_out is not None:
            clip.fade_out = self.params.fade_out
        if self.params.ducking is not None:
            clip.ducking = self.params.ducking
        return make_result(
            True,
            f"Set audio gain on '{clip.id}' to volume={clip.volume:.2f}.",
            {
                "clip_id": clip.id,
                "volume": clip.volume,
                "fade_in": clip.fade_in,
                "fade_out": clip.fade_out,
                "ducking": clip.ducking,
            },
        )
