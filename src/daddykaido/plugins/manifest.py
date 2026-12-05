"""Plugin manifest schema and engine version compatibility checks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from daddykaido.errors import PluginError

PluginType = Literal[
    "source",
    "effect",
    "transition",
    "caption_style",
    "audio",
    "llm",
    "export_preset",
    "stt",
    "analyzer",
]

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?")
_CONSTRAINT_RE = re.compile(r"^(>=|<=|==|>|<)\s*(\d+\.\d+(?:\.\d+)?)$")


def _parse_semver(ver: str) -> tuple[int, int, int]:
    match = _VERSION_RE.match(ver.strip())
    if not match:
        raise PluginError(
            f"Invalid semantic version string '{ver}'.",
            fix_hint="Use 'MAJOR.MINOR.PATCH' format such as '0.1.0'.",
        )
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


def check_version_compatible(requires_expr: str, engine_version: str) -> bool:
    """Evaluate comma-separated version specifiers (e.g. '>=0.1.0,<1.0.0') against engine_version."""
    if not requires_expr or requires_expr.strip() in ("*", "any"):
        return True
    current = _parse_semver(engine_version)
    for clause in requires_expr.split(","):
        token = clause.strip()
        if not token:
            continue
        match = _CONSTRAINT_RE.match(token)
        if not match:
            raise PluginError(
                f"Invalid version constraint '{token}' in plugin requires field.",
                fix_hint="Use operators >=, <=, ==, >, < with X.Y.Z versions.",
            )
        op, target_str = match.group(1), match.group(2)
        target = _parse_semver(target_str)
        if op == ">=" and not (current >= target):
            return False
        if op == "<=" and not (current <= target):
            return False
        if op == "==" and not (current == target):
            return False
        if op == ">" and not (current > target):
            return False
        if op == "<" and not (current < target):
            return False
    return True


class PluginParamSpec(BaseModel):
    """Schema of a single configurable parameter declared in plugin.yaml."""

    type: Literal["float", "int", "str", "bool"] = "str"
    default: Any = None
    min: float | None = None
    max: float | None = None
    description: str = ""


class PluginManifest(BaseModel):
    """Validated representation of a plugin.yaml manifest."""

    name: str = Field(min_length=1)
    version: str = "0.1.0"
    type: PluginType
    entry: str = "plugin.py:build_filter"
    requires: str = ">=0.1.0"
    description: str = ""
    params_schema: dict[str, PluginParamSpec] = Field(default_factory=dict)


def load_plugin_manifest(manifest_path: Path) -> PluginManifest:
    """Parse and validate a plugin.yaml file."""
    try:
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PluginError(
            f"Failed to parse plugin manifest '{manifest_path}': {exc}",
            fix_hint="Verify YAML syntax in plugin.yaml.",
        ) from exc
    if not isinstance(raw, dict):
        raise PluginError(
            f"Plugin manifest '{manifest_path}' must be a YAML mapping.",
            fix_hint="Define name, version, type, and entry keys in plugin.yaml.",
        )
    if "params" in raw and "params_schema" not in raw and isinstance(raw["params"], dict):
        raw = dict(raw)
        raw["params_schema"] = raw.pop("params")
    try:
        return PluginManifest.model_validate(raw)
    except PydanticValidationError as exc:
        raise PluginError(
            f"Invalid plugin manifest '{manifest_path}': {exc}",
            fix_hint="Ensure name, version, type, and entry match the PluginManifest schema.",
        ) from exc
