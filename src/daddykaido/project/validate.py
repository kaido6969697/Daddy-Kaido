"""Logical timeline validation beyond Pydantic schema checks."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from daddykaido.project.models import AudioClip, Clip, Project

EPSILON = 1e-5


class ValidationIssue(BaseModel):
    """Single validation diagnostic with severity, location, message, and fix_hint."""

    code: str
    severity: Literal["error", "warning"]
    location: str
    message: str
    fix_hint: str


def _validate_clip_timing_and_asset(
    clip: Clip | AudioClip,
    track_id: str,
    project: Project,
    check_files_exist: bool,
    for_render: bool,
    issues: list[ValidationIssue],
) -> None:
    loc = f"track:{track_id}/clip:{clip.id}"
    if clip.start < -EPSILON:
        issues.append(
            ValidationIssue(
                code="NEGATIVE_TIME",
                severity="error",
                location=loc,
                message=f"Clip '{clip.id}' has negative start time ({clip.start}s).",
                fix_hint="Move clip so start >= 0 using 'move_clip'.",
            )
        )
    if clip.duration <= EPSILON:
        issues.append(
            ValidationIssue(
                code="NON_POSITIVE_DURATION",
                severity="error",
                location=loc,
                message=f"Clip '{clip.id}' must have duration > 0 (got {clip.duration}s).",
                fix_hint="Trim or delete zero/negative duration clip.",
            )
        )
    if clip.in_point < -EPSILON:
        issues.append(
            ValidationIssue(
                code="NEGATIVE_IN_POINT",
                severity="error",
                location=loc,
                message=f"Clip '{clip.id}' has negative in_point ({clip.in_point}s).",
                fix_hint="Set clip in_point >= 0.",
            )
        )
    if clip.out_point is not None and clip.out_point + EPSILON < clip.in_point:
        issues.append(
            ValidationIssue(
                code="OUT_BEFORE_IN",
                severity="error",
                location=loc,
                message=f"Clip '{clip.id}' out_point ({clip.out_point}s) is before in_point ({clip.in_point}s).",
                fix_hint="Ensure out_point > in_point when trimming.",
            )
        )

    asset = project.assets.get(clip.asset_id)
    if asset is None:
        issues.append(
            ValidationIssue(
                code="MISSING_ASSET",
                severity="error",
                location=loc,
                message=f"Clip '{clip.id}' references unregistered asset_id '{clip.asset_id}'.",
                fix_hint="Register the asset in project.assets before adding clips referencing it.",
            )
        )
        return

    if asset.status == "unresolved":
        issues.append(
            ValidationIssue(
                code="UNRESOLVED_SHOT_ASSET",
                severity="error" if for_render else "warning",
                location=loc,
                message=f"Clip '{clip.id}' references unresolved asset '{asset.id}' (shot '{asset.shot_id}').",
                fix_hint="Run 'daddykaido hunt swap <SHOT_ID>' or resolve with a fallback asset before rendering.",
            )
        )
        return

    if asset.status == "pending":
        if for_render:
            issues.append(
                ValidationIssue(
                    code="PENDING_ASSET_AT_RENDER",
                    severity="error",
                    location=loc,
                    message=f"Clip '{clip.id}' still references pending placeholder asset '{asset.id}'.",
                    fix_hint="Run 'daddykaido hunt <shot_plan.json> --project <project.json>' before rendering.",
                )
            )
        return

    if check_files_exist and not Path(asset.path).expanduser().exists():
        issues.append(
            ValidationIssue(
                code="MISSING_ASSET_FILE",
                severity="warning",
                location=f"asset:{asset.id}",
                message=f"Asset '{asset.id}' file does not exist on disk: '{asset.path}'.",
                fix_hint="Verify the media path in project.assets.",
            )
        )

    if asset.duration is not None and asset.type in ("video", "audio"):
        consumed_end = clip.in_point + (clip.duration * clip.speed)
        effective_out = max(consumed_end, clip.out_point or consumed_end)
        if effective_out > asset.duration + 1e-3:
            issues.append(
                ValidationIssue(
                    code="CLIP_PAST_ASSET_DURATION",
                    severity="error",
                    location=loc,
                    message=(
                        f"Clip '{clip.id}' reads up to {effective_out:.3f}s, exceeding "
                        f"asset '{asset.id}' duration ({asset.duration:.3f}s)."
                    ),
                    fix_hint="Shorten clip duration or reduce in_point via 'trim_clip'.",
                )
            )


def _check_overlaps(
    items: list[tuple[str, float, float]],
    track_id: str,
    issues: list[ValidationIssue],
) -> None:
    ordered = sorted(items, key=lambda item: (item[1], item[2]))
    for idx in range(len(ordered) - 1):
        curr_id, curr_start, curr_end = ordered[idx]
        next_id, next_start, _ = ordered[idx + 1]
        if curr_end > next_start + 1e-4:
            overlap = curr_end - next_start
            issues.append(
                ValidationIssue(
                    code="CLIP_OVERLAP",
                    severity="error",
                    location=f"track:{track_id}",
                    message=(
                        f"Clips '{curr_id}' (ends {curr_end:.3f}s) and '{next_id}' "
                        f"(starts {next_start:.3f}s) overlap by {overlap:.3f}s on track '{track_id}'."
                    ),
                    fix_hint="Move one clip later, trim its duration, or place overlapping clips on separate tracks.",
                )
            )


def _check_plugin_name(
    plugin_name: str,
    location: str,
    known_plugins: set[str] | None,
    issues: list[ValidationIssue],
) -> None:
    if known_plugins is not None and plugin_name not in known_plugins:
        issues.append(
            ValidationIssue(
                code="UNKNOWN_PLUGIN",
                severity="error",
                location=location,
                message=f"Unknown or disabled plugin '{plugin_name}'.",
                fix_hint="Run 'daddykaido plugins list' to see available plugin names.",
            )
        )


def validate_project(
    project: Project,
    known_plugins: set[str] | None = None,
    check_files_exist: bool = False,
    for_render: bool = False,
) -> list[ValidationIssue]:
    """Validate logical consistency of a Project timeline and return all detected issues."""
    issues: list[ValidationIssue] = []

    seen_track_ids: set[str] = set()
    for track in project.tracks:
        if track.id in seen_track_ids:
            issues.append(
                ValidationIssue(
                    code="DUPLICATE_TRACK_ID",
                    severity="error",
                    location=f"track:{track.id}",
                    message=f"Duplicate track ID '{track.id}'.",
                    fix_hint="Assign each track a unique id.",
                )
            )
        seen_track_ids.add(track.id)

        visual_spans: list[tuple[str, float, float]] = []
        for clip in track.clips:
            _validate_clip_timing_and_asset(clip, track.id, project, check_files_exist, for_render, issues)
            visual_spans.append((clip.id, clip.start, clip.start + clip.duration))
            for fx in clip.effects:
                _check_plugin_name(fx.plugin, f"track:{track.id}/clip:{clip.id}/effect:{fx.id}", known_plugins, issues)
            if clip.transition_in:
                _check_plugin_name(
                    clip.transition_in.plugin,
                    f"track:{track.id}/clip:{clip.id}/transition_in",
                    known_plugins,
                    issues,
                )
            if clip.transition_out:
                _check_plugin_name(
                    clip.transition_out.plugin,
                    f"track:{track.id}/clip:{clip.id}/transition_out",
                    known_plugins,
                    issues,
                )
        _check_overlaps(visual_spans, track.id, issues)

        audio_spans: list[tuple[str, float, float]] = []
        for aclip in track.audio_clips:
            _validate_clip_timing_and_asset(aclip, track.id, project, check_files_exist, for_render, issues)
            audio_spans.append((aclip.id, aclip.start, aclip.start + aclip.duration))
            for fx in aclip.effects:
                _check_plugin_name(
                    fx.plugin, f"track:{track.id}/aclip:{aclip.id}/effect:{fx.id}", known_plugins, issues
                )
        _check_overlaps(audio_spans, track.id, issues)

        caption_spans: list[tuple[str, float, float]] = []
        for cap in track.captions:
            loc = f"track:{track.id}/caption:{cap.id}"
            if cap.start < -EPSILON:
                issues.append(
                    ValidationIssue(
                        code="NEGATIVE_TIME",
                        severity="error",
                        location=loc,
                        message=f"Caption '{cap.id}' has negative start time ({cap.start}s).",
                        fix_hint="Set caption start >= 0.",
                    )
                )
            if cap.duration <= EPSILON:
                issues.append(
                    ValidationIssue(
                        code="NON_POSITIVE_DURATION",
                        severity="error",
                        location=loc,
                        message=f"Caption '{cap.id}' must have duration > 0 (got {cap.duration}s).",
                        fix_hint="Set caption duration > 0.",
                    )
                )
            _check_plugin_name(cap.style, loc, known_plugins, issues)
            caption_spans.append((cap.id, cap.start, cap.start + cap.duration))
        _check_overlaps(caption_spans, track.id, issues)

    for marker in project.markers:
        if marker.time < -EPSILON:
            issues.append(
                ValidationIssue(
                    code="NEGATIVE_TIME",
                    severity="error",
                    location=f"marker:{marker.id}",
                    message=f"Marker '{marker.id}' has negative time ({marker.time}s).",
                    fix_hint="Set marker time >= 0.",
                )
            )

    return issues
