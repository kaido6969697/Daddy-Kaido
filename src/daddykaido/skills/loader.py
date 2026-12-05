"""Markdown editorial skill loader with YAML front matter validation."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from daddykaido.errors import SkillError


class SkillDocument(BaseModel):
    """Parsed and validated editorial skill document."""

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    applies_to: list[str] = Field(default_factory=lambda: ["all"])
    priority: int = Field(default=50, ge=0, le=1000)
    body: str = Field(min_length=1)
    source_path: Path | None = None


def default_builtin_skills_dir() -> Path:
    """Locate the repository/installed skills_builtin directory."""
    repo_candidate = Path(__file__).resolve().parents[3] / "skills_builtin"
    if repo_candidate.is_dir():
        return repo_candidate
    return Path(__file__).resolve().parent / "builtin"


def _split_front_matter(raw_text: str, path: Path) -> tuple[dict[str, object], str]:
    """Extract YAML front matter delimited by leading '---' lines and Markdown body."""
    stripped = raw_text.lstrip("\ufeff")
    if not stripped.startswith("---"):
        raise SkillError(
            f"Skill file '{path}' must start with YAML front matter delimited by '---'.",
            fix_hint="Add YAML front matter (name, description, tags, applies_to, priority) between '---' lines.",
        )
    parts = stripped.split("---", 2)
    if len(parts) < 3:
        raise SkillError(
            f"Skill file '{path}' has unclosed YAML front matter.",
            fix_hint="Close the YAML front matter block with a second '---' line.",
        )
    yaml_block = parts[1]
    markdown_body = parts[2].strip()
    try:
        meta = yaml.safe_load(yaml_block)
    except yaml.YAMLError as exc:
        raise SkillError(
            f"Invalid YAML front matter in '{path}': {exc}",
            fix_hint="Fix YAML indentation or quoting inside the front matter block.",
        ) from exc
    if not isinstance(meta, dict):
        raise SkillError(
            f"YAML front matter in '{path}' must be a mapping.",
            fix_hint="Provide key-value fields: name, description, tags, applies_to, priority.",
        )
    if not markdown_body:
        raise SkillError(
            f"Skill file '{path}' has an empty Markdown body.",
            fix_hint="Write concrete editing guidelines below the YAML front matter.",
        )
    return meta, markdown_body


def load_skill_file(path: Path | str) -> SkillDocument:
    """Load and validate a single Markdown skill file."""
    target = Path(path).expanduser().resolve()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise SkillError(
            f"Could not read skill file '{target}': {exc}",
            fix_hint="Verify the skill file exists and is readable.",
        ) from exc

    meta, body = _split_front_matter(raw_text, target)
    payload = dict(meta)
    payload["body"] = body
    payload["source_path"] = target
    try:
        return SkillDocument.model_validate(payload)
    except PydanticValidationError as exc:
        raise SkillError(
            f"Skill validation failed for '{target}': {exc}",
            fix_hint="Ensure name, description, tags (list), applies_to (list), and priority (int) are valid.",
        ) from exc


def discover_skills(
    search_dirs: list[Path] | None = None,
    user_skills_dir: Path | None = None,
    logger: logging.Logger | None = None,
) -> list[SkillDocument]:
    """Load all valid Markdown skills from built-in and user folders sorted by priority desc."""
    log = logger or logging.getLogger("daddykaido.skills")
    dirs: list[Path] = []
    if search_dirs is not None:
        dirs.extend(search_dirs)
    else:
        dirs.append(default_builtin_skills_dir())
    if user_skills_dir is not None:
        dirs.append(user_skills_dir)

    by_name: dict[str, SkillDocument] = {}
    for folder in dirs:
        expanded = Path(folder).expanduser()
        if not expanded.is_dir():
            continue
        for md_path in sorted(expanded.glob("*.md"), key=lambda p: p.name):
            try:
                doc = load_skill_file(md_path)
                by_name[doc.name] = doc
            except SkillError as exc:
                log.warning("Skipping invalid skill '%s': %s", md_path, exc)

    return sorted(by_name.values(), key=lambda s: (-s.priority, s.name))
