"""Commands for adding tracks, markers, and creative style settings."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.errors import CommandError
from daddykaido.project.models import Marker, Track, generate_short_id


class AddTrackArgs(BaseModel):
    """Arguments for add_track."""

    kind: Literal["video", "audio", "caption", "overlay"] = "video"
    name: str = "Track"
    track_id: str | None = None
    muted: bool = False
    locked: bool = False


class AddTrackCommand(BaseCommand):
    """Append a new video, audio, caption, or overlay track to the timeline."""

    command_name = "add_track"
    description = "Add a new track (video, audio, caption, or overlay) to the project."
    args_model = AddTrackArgs

    def _apply(self) -> dict[str, object]:
        tid = self.params.track_id or generate_short_id("trk")
        if any(t.id == tid for t in self.project.tracks):
            raise CommandError(
                f"Track ID '{tid}' already exists.",
                fix_hint="Choose a unique track_id or omit track_id to auto-generate one.",
            )
        track = Track(
            id=tid,
            name=self.params.name,
            kind=self.params.kind,
            muted=self.params.muted,
            locked=self.params.locked,
        )
        self.project.tracks.append(track)
        return make_result(True, f"Added {track.kind} track '{track.id}'.", {"track_id": track.id})


class AddMarkerArgs(BaseModel):
    """Arguments for add_marker."""

    time: float = Field(ge=0.0)
    label: str
    type: str = "note"
    marker_id: str | None = None


class AddMarkerCommand(BaseCommand):
    """Place a named editorial marker on the timeline."""

    command_name = "add_marker"
    description = "Add a named timeline marker (hook, beat, chapter, note) at a timestamp."
    args_model = AddMarkerArgs

    def _apply(self) -> dict[str, object]:
        mid = self.params.marker_id or generate_short_id("mkr")
        marker = Marker(id=mid, time=self.params.time, label=self.params.label, type=self.params.type)
        self.project.markers.append(marker)
        return make_result(True, f"Added marker '{mid}' at {marker.time:.2f}s.", {"marker_id": mid})


class SetStyleArgs(BaseModel):
    """Arguments for set_style."""

    palette: list[str] | None = None
    fonts: list[str] | None = None
    grade: str | None = None
    motion_style: str | None = None
    caption_style: str | None = None
    music_mood: str | None = None


class SetStyleCommand(BaseCommand):
    """Update one or more fields of the project's StyleBible."""

    command_name = "set_style"
    description = "Update the project StyleBible (palette, fonts, grade, motion_style, caption_style, music_mood)."
    args_model = SetStyleArgs

    def _apply(self) -> dict[str, object]:
        updated: list[str] = []
        for field_name in ("palette", "fonts", "grade", "motion_style", "caption_style", "music_mood"):
            val = getattr(self.params, field_name)
            if val is not None:
                setattr(self.project.style, field_name, val)
                updated.append(field_name)
        return make_result(
            True,
            f"Updated style fields: {', '.join(updated) or 'none'}.",
            {"updated_fields": updated, "style": self.project.style.model_dump()},
        )
