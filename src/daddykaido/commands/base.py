"""Command pattern base classes with undo/redo snapshot support."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from daddykaido.errors import CommandError
from daddykaido.project.models import Project


def make_result(
    ok: bool,
    message: str,
    data: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Build the standardized command return dictionary."""
    return {
        "ok": bool(ok),
        "message": message,
        "data": data if data is not None else {},
        "warnings": warnings if warnings is not None else [],
    }


def restore_project_in_place(project: Project, snapshot: dict[str, Any]) -> None:
    """Restore all fields of an existing Project instance from a serialized snapshot."""
    restored = Project.model_validate(snapshot)
    project.schema_version = restored.schema_version
    project.id = restored.id
    project.name = restored.name
    project.meta = restored.meta
    project.assets = restored.assets
    project.tracks = restored.tracks
    project.markers = restored.markers
    project.style = restored.style
    project.export = restored.export


class BaseCommand(ABC):
    """Abstract undoable command operating on a Project instance."""

    command_name: str = ""
    description: str = ""
    args_model: type[BaseModel]

    def __init__(self, project: Project, **kwargs: Any) -> None:
        self.project = project
        self._before_snapshot: dict[str, Any] | None = None
        self._after_snapshot: dict[str, Any] | None = None
        self._last_result: dict[str, Any] | None = None
        try:
            self.params: Any = self.args_model.model_validate(kwargs)
        except Exception as exc:
            raise CommandError(
                f"Invalid arguments for command '{self.command_name}': {exc}",
                fix_hint=f"Run 'daddykaido commands --describe {self.command_name}' to inspect valid parameters.",
            ) from exc

    @abstractmethod
    def _apply(self) -> dict[str, Any]:
        """Mutate self.project and return standardized result dict."""

    def execute(self) -> dict[str, Any]:
        """Snapshot project state, apply mutation, recalculate frame grid, and record after-state."""
        self._before_snapshot = self.project.model_dump(mode="json")
        try:
            result = self._apply()
            self.project.recalculate_duration()
            self._after_snapshot = self.project.model_dump(mode="json")
            self._last_result = result
            return result
        except Exception:
            restore_project_in_place(self.project, self._before_snapshot)
            raise

    def undo(self) -> dict[str, Any]:
        """Revert the project back to the state captured right before execute()."""
        if self._before_snapshot is None:
            raise CommandError(
                f"Cannot undo '{self.command_name}' before it has been executed.",
                fix_hint="Call execute() before calling undo().",
            )
        restore_project_in_place(self.project, self._before_snapshot)
        return make_result(True, f"Undid {self.command_name}", {"command": self.command_name})

    def redo(self) -> dict[str, Any]:
        """Re-apply the post-execute snapshot after an undo()."""
        if self._after_snapshot is None:
            raise CommandError(
                f"Cannot redo '{self.command_name}' before it has been executed.",
                fix_hint="Call execute() and undo() before calling redo().",
            )
        restore_project_in_place(self.project, self._after_snapshot)
        return self._last_result or make_result(True, f"Redid {self.command_name}", {"command": self.command_name})
