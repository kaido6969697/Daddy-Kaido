"""Atomic save, timestamped backup rotation, and validated loading for Project JSON files."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError as PydanticValidationError

from daddykaido.errors import ProjectError, ValidationError
from daddykaido.project.models import Project

MAX_BACKUPS_DEFAULT = 10


def _backup_directory(project_path: Path) -> Path:
    return project_path.parent / ".backups"


def _create_timestamped_backup(project_path: Path, max_backups: int = MAX_BACKUPS_DEFAULT) -> Path | None:
    """Copy existing project file to .backups/<stem>.<timestamp>.bak.json and prune old ones."""
    if not project_path.is_file() or max_backups <= 0:
        return None
    backup_dir = _backup_directory(project_path)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    backup_name = f"{project_path.stem}.{stamp}.bak.json"
    backup_path = backup_dir / backup_name
    shutil.copy2(project_path, backup_path)

    pattern = f"{project_path.stem}.*.bak.json"
    existing = sorted(backup_dir.glob(pattern), key=lambda p: p.name)
    if len(existing) > max_backups:
        for stale in existing[: len(existing) - max_backups]:
            try:
                stale.unlink()
            except OSError:
                pass
    return backup_path


def list_backups(project_path: Path) -> list[Path]:
    """Return sorted list of backup files (oldest to newest) for a given project path."""
    target = Path(project_path).expanduser().resolve()
    backup_dir = _backup_directory(target)
    if not backup_dir.is_dir():
        return []
    return sorted(backup_dir.glob(f"{target.stem}.*.bak.json"), key=lambda p: p.name)


def save_project(
    project: Project,
    path: Path | str,
    max_backups: int = MAX_BACKUPS_DEFAULT,
) -> Path:
    """Atomically write a Project to JSON (temp file + fsync + replace) and keep last 10 backups."""
    target = Path(path).expanduser().resolve()
    project.recalculate_duration()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _create_timestamped_backup(target, max_backups=max_backups)

        payload = project.model_dump(mode="json")
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

        temp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        with temp_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    except OSError as exc:
        raise ProjectError(
            f"Failed to save project to '{target}': {exc}",
            fix_hint="Verify write permissions and available disk space for the project folder.",
        ) from exc
    return target


def load_project(path: Path | str) -> Project:
    """Load and validate a Project JSON file with clear, actionable error messages."""
    target = Path(path).expanduser().resolve()
    if not target.exists():
        raise ProjectError(
            f"Project file not found: '{target}'.",
            fix_hint="Create a project with 'daddykaido new-project' or check the file path.",
        )
    if not target.is_file():
        raise ProjectError(
            f"Project path is a directory, not a JSON file: '{target}'.",
            fix_hint="Pass the path to the '.json' project file.",
        )

    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProjectError(
            f"Could not read project file '{target}': {exc}",
            fix_hint="Check file read permissions.",
        ) from exc

    try:
        raw_data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValidationError(
            f"Invalid JSON in project file '{target}' at line {exc.lineno}, column {exc.colno}: {exc.msg}",
            fix_hint="Ensure the project file is valid UTF-8 JSON without trailing commas.",
            details={"line": exc.lineno, "column": exc.colno},
        ) from exc

    if not isinstance(raw_data, dict):
        raise ValidationError(
            f"Root JSON value in '{target}' must be an object, got {type(raw_data).__name__}.",
            fix_hint="Wrap project fields in a top-level JSON object.",
        )

    try:
        return Project.model_validate(raw_data)
    except PydanticValidationError as exc:
        formatted = "; ".join(
            f"{'.'.join(str(loc) for loc in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        )
        raise ValidationError(
            f"Project schema validation failed in '{target}': {formatted}",
            fix_hint="Fix the invalid fields reported in details or inspect with 'daddykaido validate'.",
            details={"errors": exc.errors()},
        ) from exc
