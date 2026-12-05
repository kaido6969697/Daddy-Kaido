"""Undoable QA Phase 6 commands (rollback snapshot, lock/unlock shot) registered in the global CommandRegistry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result, restore_project_in_place
from daddykaido.config import load_config
from daddykaido.errors import CommandError
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Project
from daddykaido.qa.locks import LockSet
from daddykaido.qa.versions import SnapshotStore
from daddykaido.storage.db import StorageDB


class QARollbackArgs(BaseModel):
    """Arguments for `qa_rollback`."""

    version: str = Field(description="Snapshot tag to restore (e.g. 'v1').")


class QALockShotArgs(BaseModel):
    """Arguments for `qa_lock_shot`."""

    shot_id: str = Field(description="Shot ID to lock from QA auto-edits.")
    reason: str = Field(default="", description="Optional human-readable lock reason.")


class QAUnlockShotArgs(BaseModel):
    """Arguments for `qa_unlock_shot`."""

    shot_id: str = Field(description="Shot ID to unlock.")


class QARollbackCommand(BaseCommand):
    """Restore the project to a stored QA snapshot version (undoable)."""

    command_name = "qa_rollback"
    description = "Restore the project and hunt_state to a stored QA snapshot version."
    args_model = QARollbackArgs

    def _apply(self) -> dict[str, Any]:
        cfg = load_config()
        snap_dir = self.project.export.get("qa_snapshots_dir", "")
        root = Path(snap_dir) if snap_dir else cfg.ensure_workspace() / "qa" / self.project.id / "snapshots"
        try:
            store = SnapshotStore(root, db=StorageDB(cfg.resolved_sqlite_path()), config=cfg)
            meta = store.restore(self.project, self.params.version)
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        try:
            save_project(self.project)
        except Exception:
            pass
        return make_result(True, f"Restored to snapshot {meta.version} ({meta.label}).", {"version": meta.version, "label": meta.label})


class QALockShotCommand(BaseCommand):
    """Lock a shot so QA fixes never mutate it (undoable)."""

    command_name = "qa_lock_shot"
    description = "Lock a shot ID so the QA loop and fix planner will never modify it."
    args_model = QALockShotArgs

    def _apply(self) -> dict[str, Any]:
        locks = LockSet.model_validate(self.project.export.get("qa_locks", {}) or {})
        locks.locked_shots.add(self.params.shot_id)
        self.project.export["qa_locks"] = locks.model_dump(mode="json")
        try:
            save_project(self.project)
        except Exception:
            pass
        return make_result(True, f"Locked shot '{self.params.shot_id}'.", {"locked_shots": sorted(locks.locked_shots)})


class QAUnlockShotCommand(BaseCommand):
    """Unlock a previously locked shot (undoable)."""

    command_name = "qa_unlock_shot"
    description = "Unlock a shot ID so QA fixes may touch it again."
    args_model = QAUnlockShotArgs

    def _apply(self) -> dict[str, Any]:
        locks = LockSet.model_validate(self.project.export.get("qa_locks", {}) or {})
        locks.locked_shots.discard(self.params.shot_id)
        self.project.export["qa_locks"] = locks.model_dump(mode="json")
        try:
            save_project(self.project)
        except Exception:
            pass
        return make_result(True, f"Unlocked shot '{self.params.shot_id}'.", {"locked_shots": sorted(locks.locked_shots)})


QA_COMMAND_CLASSES: list[type[BaseCommand]] = [QARollbackCommand, QALockShotCommand, QAUnlockShotCommand]


def register_qa_commands(registry: Any) -> None:
    """Register Phase 6 QA commands onto an existing :class:`CommandRegistry`."""
    for cls in QA_COMMAND_CLASSES:
        try:
            registry.register(cls)
        except Exception:
            pass
