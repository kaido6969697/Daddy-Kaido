"""Loader and saver for built-in and user YAML style presets."""

from __future__ import annotations

from pathlib import Path

import yaml

from daddykaido.brain.style.bible import ExtendedStyleBible
from daddykaido.errors import ConfigError, ValidationError


def default_builtin_styles_dir() -> Path:
    """Locate repository/package styles_builtin directory."""
    here = Path(__file__).resolve()
    for parent in [here.parent.parent.parent.parent.parent, Path.cwd()]:
        cand = parent / "styles_builtin"
        if cand.is_dir():
            return cand
    return Path.cwd() / "styles_builtin"


def load_style_preset_file(path: Path | str) -> ExtendedStyleBible:
    """Load and validate one YAML style preset file into an ExtendedStyleBible."""
    file_path = Path(path).expanduser().resolve()
    try:
        raw = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"Failed to read style preset '{file_path}': {exc}", fix_hint="Check YAML syntax.") from exc

    if not isinstance(raw, dict):
        raise ValidationError(f"Style preset '{file_path}' must be a YAML mapping.", fix_hint="Check preset structure.")

    preset_name = str(raw.get("name") or file_path.stem)
    payload = dict(raw)
    payload["preset_name"] = preset_name
    payload.pop("name", None)
    return ExtendedStyleBible.model_validate(payload)


def discover_style_presets(
    builtin_dir: Path | None = None,
    user_dir: Path | None = None,
) -> dict[str, ExtendedStyleBible]:
    """Discover all built-in and user style presets (user presets override same-named built-ins)."""
    b_dir = builtin_dir or default_builtin_styles_dir()
    presets: dict[str, ExtendedStyleBible] = {}
    for folder in [b_dir, user_dir]:
        if folder is None or not Path(folder).expanduser().is_dir():
            continue
        for yml in sorted(Path(folder).expanduser().glob("*.yaml")):
            bible = load_style_preset_file(yml)
            presets[bible.preset_name] = bible
    return presets


def save_user_style_preset(
    style: ExtendedStyleBible,
    name: str,
    user_styles_dir: Path | str,
) -> Path:
    """Save an ExtendedStyleBible as a reusable named YAML preset in the user styles folder."""
    slug = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in name.strip().lower()).strip("-") or "custom-style"
    out_dir = Path(user_styles_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{slug}.yaml"

    dumped = style.model_dump(mode="json")
    dumped["name"] = slug
    dumped.pop("preset_name", None)
    dumped.pop("schema_version", None)
    target.write_text(yaml.safe_dump(dumped, sort_keys=False), encoding="utf-8")
    return target
