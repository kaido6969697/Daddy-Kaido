"""Clip manipulation commands: add, trim, split, move, delete, ripple_delete, set_keyframe."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.errors import CommandError
from daddykaido.project.models import Asset, AudioClip, Clip, Keyframe, Project, Track, generate_short_id, snap_to_frame


def find_track(project: Project, track_id: str) -> Track:
    """Locate an unlocked track by ID or raise CommandError."""
    for track in project.tracks:
        if track.id == track_id:
            if track.locked:
                raise CommandError(f"Track '{track_id}' is locked.", fix_hint="Unlock the track before editing.")
            return track
    raise CommandError(
        f"Track '{track_id}' not found.",
        fix_hint="Add the track first with 'add_track' or check 'daddykaido summary'.",
    )


def find_clip_anywhere(project: Project, clip_id: str) -> tuple[Track, Clip | AudioClip, bool]:
    """Return (track, clip, is_audio) for a visual Clip or AudioClip ID."""
    for track in project.tracks:
        for clip in track.clips:
            if clip.id == clip_id:
                if track.locked:
                    raise CommandError(f"Track '{track.id}' is locked.", fix_hint="Unlock track before editing.")
                return track, clip, False
        for aclip in track.audio_clips:
            if aclip.id == clip_id:
                if track.locked:
                    raise CommandError(f"Track '{track.id}' is locked.", fix_hint="Unlock track before editing.")
                return track, aclip, True
    raise CommandError(
        f"Clip '{clip_id}' not found on any track.",
        fix_hint="Inspect clip IDs with 'daddykaido summary'.",
    )


class AddClipArgs(BaseModel):
    """Arguments for add_clip."""

    track_id: str
    asset_id: str
    start: float = Field(default=0.0, ge=0.0)
    duration: float = Field(gt=0.0)
    in_point: float = Field(default=0.0, ge=0.0)
    out_point: float | None = None
    speed: float = Field(default=1.0, gt=0.0)
    clip_id: str | None = None
    asset_path: str | None = None
    asset_type: Literal["video", "audio", "image"] | None = None
    asset_duration: float | None = None
    volume: float = Field(default=1.0, ge=0.0)


class AddClipCommand(BaseCommand):
    """Add a visual Clip or AudioClip to a track (optionally registering its asset inline)."""

    command_name = "add_clip"
    description = "Add a video/image/overlay clip or audio clip onto a target track."
    args_model = AddClipArgs

    def _apply(self) -> dict[str, object]:
        track = find_track(self.project, self.params.track_id)
        warnings: list[str] = []
        if self.params.asset_id not in self.project.assets:
            if self.params.asset_path:
                inferred = self.params.asset_type or ("audio" if track.kind == "audio" else "video")
                self.project.assets[self.params.asset_id] = Asset(
                    id=self.params.asset_id,
                    path=self.params.asset_path,
                    type=inferred,
                    duration=self.params.asset_duration,
                )
            else:
                warnings.append(f"Asset '{self.params.asset_id}' is not registered in project.assets yet.")

        cid = self.params.clip_id or generate_short_id("aclip" if track.kind == "audio" else "clip")
        common = {"id": cid, "asset_id": self.params.asset_id, "start": self.params.start, "duration": self.params.duration, "in_point": self.params.in_point, "out_point": self.params.out_point, "speed": self.params.speed}
        if track.kind == "audio":
            track.audio_clips.append(AudioClip(**common, volume=self.params.volume))
        elif track.kind in ("video", "overlay"):
            track.clips.append(Clip(**common))
        else:
            raise CommandError(f"Cannot add media clip to caption track '{track.id}'.", fix_hint="Use 'add_caption_block' for caption tracks.")
        return make_result(True, f"Added clip '{cid}' to track '{track.id}'.", {"clip_id": cid}, warnings)


class TrimClipArgs(BaseModel):
    """Arguments for trim_clip."""

    clip_id: str
    in_point: float | None = Field(default=None, ge=0.0)
    out_point: float | None = Field(default=None, gt=0.0)
    duration: float | None = Field(default=None, gt=0.0)


class TrimClipCommand(BaseCommand):
    """Adjust in_point, out_point, and/or duration of a clip."""

    command_name = "trim_clip"
    description = "Trim a clip's in_point, out_point, or timeline duration."
    args_model = TrimClipArgs

    def _apply(self) -> dict[str, object]:
        _, clip, _ = find_clip_anywhere(self.project, self.params.clip_id)
        if self.params.in_point is not None:
            clip.in_point = self.params.in_point
        if self.params.duration is not None:
            clip.duration = self.params.duration
            clip.out_point = clip.in_point + clip.duration * clip.speed
        elif self.params.out_point is not None:
            if self.params.out_point <= clip.in_point:
                raise CommandError("out_point must be greater than in_point.", fix_hint="Set out_point > in_point.")
            clip.out_point = self.params.out_point
            clip.duration = (clip.out_point - clip.in_point) / clip.speed
        return make_result(
            True,
            f"Trimmed clip '{clip.id}' to duration {clip.duration:.2f}s.",
            {"clip_id": clip.id, "in_point": clip.in_point, "out_point": clip.out_point, "duration": clip.duration},
        )


class SplitClipArgs(BaseModel):
    """Arguments for split_clip."""

    clip_id: str
    split_time: float = Field(gt=0.0)
    new_clip_id: str | None = None


class SplitClipCommand(BaseCommand):
    """Split a clip into two contiguous clips at timeline timestamp split_time."""

    command_name = "split_clip"
    description = "Split a clip at a timeline timestamp (seconds) into left and right clips."
    args_model = SplitClipArgs

    def _apply(self) -> dict[str, object]:
        track, clip, is_audio = find_clip_anywhere(self.project, self.params.clip_id)
        t_split = snap_to_frame(self.params.split_time, self.project.meta.fps)
        clip_end = clip.start + clip.duration
        if not (clip.start + 1e-4 < t_split < clip_end - 1e-4):
            raise CommandError(
                f"split_time ({t_split:.3f}s) must lie strictly inside clip '{clip.id}' ({clip.start:.3f}s..{clip_end:.3f}s).",
                fix_hint="Pass a timestamp between clip.start and clip.start + clip.duration.",
            )
        left_dur = t_split - clip.start
        right_dur = clip_end - t_split
        right_in = clip.in_point + left_dur * clip.speed
        new_id = self.params.new_clip_id or generate_short_id("aclip" if is_audio else "clip")

        right_copy = clip.model_copy(deep=True)
        right_copy.id = new_id
        right_copy.start = t_split
        right_copy.duration = right_dur
        right_copy.in_point = right_in
        right_copy.out_point = right_in + right_dur * clip.speed

        clip.duration = left_dur
        clip.out_point = clip.in_point + left_dur * clip.speed
        target_list = track.audio_clips if is_audio else track.clips
        target_list.append(right_copy)  # type: ignore[arg-type]
        return make_result(
            True,
            f"Split clip '{clip.id}' at {t_split:.2f}s into '{clip.id}' and '{new_id}'.",
            {"left_clip_id": clip.id, "right_clip_id": new_id},
        )


class MoveClipArgs(BaseModel):
    """Arguments for move_clip."""

    clip_id: str
    new_start: float = Field(ge=0.0)
    target_track_id: str | None = None


class MoveClipCommand(BaseCommand):
    """Move a clip to a new start time and optionally to another compatible track."""

    command_name = "move_clip"
    description = "Move a clip to a new timeline start time (and optionally another track)."
    args_model = MoveClipArgs

    def _apply(self) -> dict[str, object]:
        src_track, clip, is_audio = find_clip_anywhere(self.project, self.params.clip_id)
        clip.start = self.params.new_start
        if self.params.target_track_id and self.params.target_track_id != src_track.id:
            dst_track = find_track(self.project, self.params.target_track_id)
            if is_audio and dst_track.kind != "audio":
                raise CommandError("Audio clips can only move to audio tracks.", fix_hint="Select an audio track.")
            if not is_audio and dst_track.kind not in ("video", "overlay"):
                raise CommandError("Visual clips can only move to video/overlay tracks.", fix_hint="Select a video track.")
            if is_audio:
                src_track.audio_clips = [c for c in src_track.audio_clips if c.id != clip.id]
                dst_track.audio_clips.append(clip)  # type: ignore[arg-type]
            else:
                src_track.clips = [c for c in src_track.clips if c.id != clip.id]
                dst_track.clips.append(clip)  # type: ignore[arg-type]
        return make_result(True, f"Moved clip '{clip.id}' to {clip.start:.2f}s.", {"clip_id": clip.id, "start": clip.start})


class DeleteClipArgs(BaseModel):
    """Arguments for delete_clip and ripple_delete."""

    clip_id: str


class DeleteClipCommand(BaseCommand):
    """Delete a clip leaving subsequent clips at their existing timestamps."""

    command_name = "delete_clip"
    description = "Remove a clip from its track without shifting later clips."
    args_model = DeleteClipArgs

    def _apply(self) -> dict[str, object]:
        track, clip, is_audio = find_clip_anywhere(self.project, self.params.clip_id)
        if is_audio:
            track.audio_clips = [c for c in track.audio_clips if c.id != clip.id]
        else:
            track.clips = [c for c in track.clips if c.id != clip.id]
        return make_result(True, f"Deleted clip '{clip.id}'.", {"deleted_clip_id": clip.id})


class RippleDeleteCommand(BaseCommand):
    """Delete a clip and shift all subsequent clips on the same track earlier by its duration."""

    command_name = "ripple_delete"
    description = "Delete a clip and close the resulting gap by shifting later clips on that track left."
    args_model = DeleteClipArgs

    def _apply(self) -> dict[str, object]:
        track, clip, is_audio = find_clip_anywhere(self.project, self.params.clip_id)
        removed_start, shift = clip.start, clip.duration
        items = track.audio_clips if is_audio else track.clips
        remaining = [c for c in items if c.id != clip.id]
        shifted_ids: list[str] = []
        for other in remaining:
            if other.start >= removed_start - 1e-5:
                other.start = max(0.0, other.start - shift)
                shifted_ids.append(other.id)
        if is_audio:
            track.audio_clips = remaining  # type: ignore[assignment]
        else:
            track.clips = remaining  # type: ignore[assignment]
        return make_result(
            True,
            f"Ripple-deleted clip '{clip.id}' and shifted {len(shifted_ids)} clip(s) left by {shift:.2f}s.",
            {"deleted_clip_id": clip.id, "shifted_clips": shifted_ids, "shift_seconds": shift},
        )


class SetKeyframeArgs(BaseModel):
    """Arguments for set_keyframe."""

    clip_id: str
    property: str
    time: float = Field(ge=0.0)
    value: float | int | str
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out", "hold"] = "linear"


class SetKeyframeCommand(BaseCommand):
    """Insert or update an animated property keyframe on a clip."""

    command_name = "set_keyframe"
    description = "Add or update an animation keyframe (e.g. scale, x, y, opacity, volume) on a clip."
    args_model = SetKeyframeArgs

    def _apply(self) -> dict[str, object]:
        _, clip, _ = find_clip_anywhere(self.project, self.params.clip_id)
        snapped_t = snap_to_frame(self.params.time, self.project.meta.fps)
        clip.keyframes = [
            kf for kf in clip.keyframes if not (kf.property == self.params.property and abs(kf.time - snapped_t) < 1e-4)
        ]
        clip.keyframes.append(
            Keyframe(property=self.params.property, time=snapped_t, value=self.params.value, easing=self.params.easing)
        )
        clip.keyframes.sort(key=lambda k: (k.property, k.time))
        return make_result(
            True,
            f"Set keyframe {self.params.property}={self.params.value} at {snapped_t:.2f}s on '{clip.id}'.",
            {"clip_id": clip.id, "property": self.params.property, "time": snapped_t},
        )
