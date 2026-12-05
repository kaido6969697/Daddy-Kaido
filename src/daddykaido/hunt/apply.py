"""Undoable Phase-1 commands `resolve_asset` and `swap_asset` binding downloaded media & license provenance onto project clips."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.errors import CommandError
from daddykaido.project.models import Asset, Clip, Keyframe, Project, snap_to_frame


def pick_best_video_segment(
    source_duration: float,
    shot_duration: float,
    fps: float = 30.0,
    min_slowdown: float = 0.75,
) -> tuple[float, float, float]:
    """Select `(in_point, out_point, speed)` preferring the middle of `source_duration` and avoiding first/last `0.5s`."""
    if source_duration <= 0.05 or shot_duration <= 0.05:
        return (0.0, snap_to_frame(max(0.1, shot_duration), fps), 1.0)

    if source_duration >= shot_duration + 1.0:
        # Plenty of room: center the cut inside [0.5, source_duration - 0.5]
        usable_start = 0.5
        usable_end = source_duration - 0.5
        slack = max(0.0, (usable_end - usable_start) - shot_duration)
        in_pt = snap_to_frame(usable_start + slack * 0.5, fps)
        out_pt = snap_to_frame(in_pt + shot_duration, fps)
        if out_pt > source_duration:
            out_pt = snap_to_frame(source_duration, fps)
            in_pt = snap_to_frame(max(0.0, out_pt - shot_duration), fps)
        return (in_pt, out_pt, 1.0)

    if source_duration >= shot_duration:
        slack = source_duration - shot_duration
        in_pt = snap_to_frame(slack * 0.5, fps)
        out_pt = snap_to_frame(min(source_duration, in_pt + shot_duration), fps)
        return (in_pt, out_pt, 1.0)

    # Clip slightly shorter than shot_duration: apply bounded slow-motion (>= min_slowdown, e.g. 0.75x)
    raw_speed = source_duration / shot_duration
    clamped_speed = max(min_slowdown, round(raw_speed, 4))
    consumed = min(source_duration, shot_duration * clamped_speed)
    out_pt = snap_to_frame(consumed, fps)
    return (0.0, out_pt, clamped_speed)


class ResolveAssetArgs(BaseModel):
    """Arguments for the undoable `resolve_asset` command."""

    shot_id: str = Field(..., description="Target Shot ID from ShotPlan (matches clip_<shot_id> or pending_<shot_id>).")
    asset_id: str = Field(..., description="Registered library/project asset ID.")
    file_path: str = Field(..., description="Local downloaded media file path (or 'pending://render_engine/...' when substituted).")
    proxy_path: str = ""
    thumbnail_path: str = ""
    asset_type: Literal["video", "image"] = "video"
    duration: float | None = None
    width: int = 0
    height: int = 0
    fps: float = 0.0
    sha256: str = ""
    license_id: str = "cc0"
    license_url: str = ""
    author: str = ""
    source_name: str = ""
    source_url: str = ""
    attribution_required: bool = False
    requires_credit_text: bool = False
    retrieved_at: str = ""
    status: Literal["ready", "pending", "unresolved"] = "ready"
    min_slowdown: float = Field(default=0.75, ge=0.5, le=1.0)


def _find_clip_for_shot(project: Project, shot_id: str) -> Clip | None:
    expected_clip_id = f"clip_{shot_id}"
    pending_aid = f"pending_{shot_id}"
    for track in project.tracks:
        if track.kind != "video":
            continue
        for clip in track.clips:
            if clip.id == expected_clip_id or clip.asset_id == pending_aid:
                return clip
            linked = project.assets.get(clip.asset_id)
            if linked is not None and linked.shot_id == shot_id:
                return clip
    return None


class ResolveAssetCommand(BaseCommand):
    """Register a resolved local asset + license metadata in `project.assets` and bind it onto the shot's timeline clip."""

    command_name = "resolve_asset"
    description = (
        "Register a downloaded asset with full license/attribution metadata, replace the pending placeholder on the shot's "
        "clip, and set middle-trimmed in_point/out_point (avoiding first/last 0.5s)."
    )
    args_model = ResolveAssetArgs

    def _apply(self) -> dict[str, Any]:
        p: ResolveAssetArgs = self.params
        clip = _find_clip_for_shot(self.project, p.shot_id)
        if clip is None:
            raise CommandError(
                f"No timeline clip found for shot '{p.shot_id}'.",
                fix_hint="Run 'apply_shot_plan' on the project before resolving shot assets.",
            )

        if p.status == "ready" and not p.file_path.startswith("pending://"):
            resolved_disk = Path(p.file_path).expanduser().resolve()
            if not resolved_disk.is_file():
                raise CommandError(
                    f"Resolved media file does not exist on disk: '{resolved_disk}'.",
                    fix_hint="Verify download succeeded before invoking resolve_asset.",
                )
            final_path_str = str(resolved_disk)
        else:
            final_path_str = p.file_path

        attr_text = f"{p.author} ({p.source_name})".strip() if p.author else p.source_name
        new_asset = Asset(
            id=p.asset_id,
            path=final_path_str,
            proxy_path=p.proxy_path,
            thumbnail_path=p.thumbnail_path,
            type=p.asset_type,
            duration=p.duration if p.asset_type == "video" else None,
            width=p.width,
            height=p.height,
            fps=p.fps,
            sha256=p.sha256,
            license=p.license_id,
            license_url=p.license_url,
            author=p.author,
            source_name=p.source_name,
            source_url=p.source_url,
            attribution=attr_text,
            attribution_required=p.attribution_required,
            requires_credit_text=p.requires_credit_text,
            retrieved_at=p.retrieved_at,
            status=p.status,
            shot_id=p.shot_id,
        )

        old_aid = clip.asset_id
        self.project.assets[p.asset_id] = new_asset
        if old_aid != p.asset_id and old_aid.startswith("pending_"):
            # Remove superseded placeholder if no other clip references it
            still_used = any(
                c.asset_id == old_aid
                for t in self.project.tracks
                for c in t.clips
                if c.id != clip.id
            )
            if not still_used:
                self.project.assets.pop(old_aid, None)

        clip.asset_id = p.asset_id
        fps = self.project.meta.fps
        if p.asset_type == "video" and p.status == "ready" and (p.duration or 0.0) > 0:
            in_pt, out_pt, spd = pick_best_video_segment(
                source_duration=float(p.duration or clip.duration),
                shot_duration=clip.duration,
                fps=fps,
                min_slowdown=p.min_slowdown,
            )
            clip.in_point = in_pt
            clip.out_point = out_pt
            clip.speed = spd
        elif p.asset_type == "image" and p.status == "ready":
            clip.in_point = 0.0
            clip.out_point = snap_to_frame(clip.duration, fps)
            clip.speed = 1.0
            if not clip.keyframes:
                # Ensure still images substituted for video shots receive smooth Ken Burns motion
                clip.keyframes = [
                    Keyframe(property="scale", time=0.0, value=1.0, easing="ease_in_out"),
                    Keyframe(property="scale", time=snap_to_frame(clip.duration, fps), value=1.12, easing="ease_in_out"),
                ]

        return make_result(
            True,
            f"Resolved shot '{p.shot_id}' -> asset '{p.asset_id}' ({p.status}).",
            data={
                "shot_id": p.shot_id,
                "clip_id": clip.id,
                "asset_id": p.asset_id,
                "in_point": clip.in_point,
                "out_point": clip.out_point,
                "speed": clip.speed,
                "status": p.status,
            },
        )


class SwapAssetArgs(BaseModel):
    """Arguments for the undoable `swap_asset` command."""

    shot_id: str = Field(..., description="Shot ID whose clip should be swapped to another registered asset.")
    new_asset_id: str = Field(..., description="Target Asset ID already present in project.assets (or registered immediately prior).")
    min_slowdown: float = Field(default=0.75, ge=0.5, le=1.0)


class SwapAssetCommand(BaseCommand):
    """Swap a shot's clip to a different registered `Asset` while recalculating optimal `in_point`/`out_point`."""

    command_name = "swap_asset"
    description = "Replace the asset assigned to a shot's timeline clip with another registered asset and re-trim cleanly."
    args_model = SwapAssetArgs

    def _apply(self) -> dict[str, Any]:
        p: SwapAssetArgs = self.params
        clip = _find_clip_for_shot(self.project, p.shot_id)
        if clip is None:
            raise CommandError(f"No timeline clip found for shot '{p.shot_id}'.")
        target_asset = self.project.assets.get(p.new_asset_id)
        if target_asset is None:
            raise CommandError(
                f"Asset '{p.new_asset_id}' is not registered in project.assets.",
                fix_hint="Register the asset via 'resolve_asset' or pass a valid project asset ID.",
            )

        previous_aid = clip.asset_id
        clip.asset_id = p.new_asset_id
        target_asset.shot_id = p.shot_id
        fps = self.project.meta.fps
        if target_asset.type == "video" and (target_asset.duration or 0.0) > 0:
            in_pt, out_pt, spd = pick_best_video_segment(
                source_duration=float(target_asset.duration or clip.duration),
                shot_duration=clip.duration,
                fps=fps,
                min_slowdown=p.min_slowdown,
            )
            clip.in_point, clip.out_point, clip.speed = in_pt, out_pt, spd
        else:
            clip.in_point = 0.0
            clip.out_point = snap_to_frame(clip.duration, fps)
            clip.speed = 1.0

        return make_result(
            True,
            f"Swapped shot '{p.shot_id}' from '{previous_aid}' to '{p.new_asset_id}'.",
            data={"shot_id": p.shot_id, "previous_asset_id": previous_aid, "new_asset_id": p.new_asset_id},
        )
