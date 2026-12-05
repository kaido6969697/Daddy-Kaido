"""Closed 16-action fix vocabulary with strict Pydantic parameter schemas (any unknown action or out-of-bounds param is rejected)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError as PydanticValidationError, field_validator

from daddykaido.errors import ValidationError
from daddykaido.qa.models import CLOSED_ACTION_VOCABULARY, FixAction, sanitize_untrusted_text


class _StrictParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RehuntShotParams(_StrictParams):
    queries: list[str] = Field(default_factory=list, max_length=6)
    exclude_asset_ids: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("queries")
    @classmethod
    def _clean_queries(cls, vals: list[str]) -> list[str]:
        out = [sanitize_untrusted_text(q, max_chars=80) for q in vals if q and q.strip()]
        return [q for q in out if q]


class SwapToBackupParams(_StrictParams):
    backup_index: int = Field(default=0, ge=0, le=3)


class TrimAssetSegmentParams(_StrictParams):
    shift_seconds: float = Field(default=0.5, ge=-10.0, le=10.0)


class ChangeShotTypeParams(_StrictParams):
    shot_type: Literal[
        "stock_video", "stock_image", "archive_photo", "text_card",
        "number_counter", "quote_card", "simple_diagram", "location_card", "abstract_loop",
    ] = "stock_image"


class AdjustShotDurationParams(_StrictParams):
    delta_seconds: float = Field(ge=-3.0, le=3.0)


class MergeShotsParams(_StrictParams):
    with_shot_id: str = Field(min_length=1, max_length=64)


class SplitShotParams(_StrictParams):
    ratio: float = Field(default=0.5, ge=0.25, le=0.75)


class ChangeCameraMotionParams(_StrictParams):
    motion: Literal["push_in", "pull_out", "pan_left", "pan_right", "drift", "static", "shake"] = "push_in"


class ChangeTransitionParams(_StrictParams):
    transition: Literal["cut", "fade", "fadeblack", "fadewhite", "dissolve", "slideleft", "slideright"] = "cut"
    duration: float = Field(default=0.25, ge=0.10, le=0.80)


class AdjustGradeParams(_StrictParams):
    grade: str | None = None
    brightness_delta: float = Field(default=0.0, ge=-0.18, le=0.18)
    contrast_delta: float = Field(default=0.0, ge=-0.25, le=0.25)
    saturation_delta: float = Field(default=0.0, ge=-0.30, le=0.30)


class ChangeCaptionStyleParams(_StrictParams):
    style_id: Literal["bold_pop", "minimal_lower", "highlight_box", "karaoke_sweep"] = "highlight_box"


class MoveCaptionParams(_StrictParams):
    margin_v: int = Field(ge=32, le=900)


class AdjustMusicGainParams(_StrictParams):
    delta_db: float = Field(ge=-18.0, le=6.0)


class AdjustSfxDensityParams(_StrictParams):
    density_scale: float = Field(ge=0.0, le=1.0)


class ReplaceWithGeneratedParams(_StrictParams):
    shot_type: Literal["text_card", "number_counter", "quote_card", "simple_diagram", "location_card", "abstract_loop"] = "text_card"
    headline: str = Field(default="", max_length=120)

    @field_validator("headline")
    @classmethod
    def _clean_headline(cls, v: str) -> str:
        return sanitize_untrusted_text(v, max_chars=110)


class ReorderMotionDirectionsParams(_StrictParams):
    pattern: list[Literal["push_in", "pull_out", "pan_left", "pan_right", "drift"]] = Field(
        default_factory=lambda: ["push_in", "pull_out", "pan_right", "drift", "pan_left"]
    )


ACTION_PARAM_SCHEMAS: dict[str, type[BaseModel]] = {
    "rehunt_shot": RehuntShotParams,
    "swap_to_backup_asset": SwapToBackupParams,
    "trim_asset_segment": TrimAssetSegmentParams,
    "change_shot_type": ChangeShotTypeParams,
    "adjust_shot_duration": AdjustShotDurationParams,
    "merge_shots": MergeShotsParams,
    "split_shot": SplitShotParams,
    "change_camera_motion": ChangeCameraMotionParams,
    "change_transition": ChangeTransitionParams,
    "adjust_grade": AdjustGradeParams,
    "change_caption_style": ChangeCaptionStyleParams,
    "move_caption": MoveCaptionParams,
    "adjust_music_gain": AdjustMusicGainParams,
    "adjust_sfx_density": AdjustSfxDensityParams,
    "replace_with_generated": ReplaceWithGeneratedParams,
    "reorder_motion_directions": ReorderMotionDirectionsParams,
}

SHOT_SCOPED_ACTIONS: frozenset[str] = frozenset(
    {
        "rehunt_shot", "swap_to_backup_asset", "trim_asset_segment", "change_shot_type",
        "adjust_shot_duration", "merge_shots", "split_shot", "change_camera_motion",
        "change_transition", "replace_with_generated",
    }
)


def validate_fix_action(raw: FixAction | dict[str, Any]) -> FixAction:
    """Validate an action & its `params` strictly against the 16-member closed vocabulary or raise `ValidationError`."""
    try:
        action_obj = raw if isinstance(raw, FixAction) else FixAction.model_validate(raw)
    except PydanticValidationError as exc:
        raise ValidationError(f"Action rejected (outside closed vocabulary or malformed FixAction): {exc}") from exc

    if action_obj.action not in CLOSED_ACTION_VOCABULARY or action_obj.action not in ACTION_PARAM_SCHEMAS:
        raise ValidationError(f"Action '{action_obj.action}' is not in CLOSED_ACTION_VOCABULARY.")

    schema_cls = ACTION_PARAM_SCHEMAS[action_obj.action]
    try:
        validated_params = schema_cls.model_validate(action_obj.params or {})
    except PydanticValidationError as exc:
        raise ValidationError(f"Invalid parameters for '{action_obj.action}': {exc}") from exc

    if action_obj.action in SHOT_SCOPED_ACTIONS and (not action_obj.target or action_obj.target == "global"):
        raise ValidationError(f"Shot-scoped action '{action_obj.action}' requires a specific shot `target`.")

    action_obj.params = validated_params.model_dump(mode="json")
    action_obj.rationale = sanitize_untrusted_text(action_obj.rationale, max_chars=240)
    return action_obj
