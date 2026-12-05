"""Lock Registry (`locks.json`) preventing automatic QA fixes from mutating user-locked shots, assets, captions, or styles."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.config import AppConfig, load_config
from daddykaido.project.models import Project


class LockSet(BaseModel):
    """Serializable lock specification protecting shots, assets, caption style, or global style."""

    locked_shots: list[str] = Field(default_factory=list)
    locked_assets: list[str] = Field(default_factory=list)
    caption_style_locked: bool = False
    style_locked: bool = False

    def is_shot_locked(self, shot_id: str) -> bool:
        return shot_id in set(self.locked_shots)

    def is_asset_locked(self, asset_id: str) -> bool:
        return asset_id in set(self.locked_assets)

    def lock_shot(self, shot_id: str) -> None:
        if shot_id and shot_id not in self.locked_shots:
            self.locked_shots.append(shot_id)

    def unlock_shot(self, shot_id: str) -> None:
        self.locked_shots = [s for s in self.locked_shots if s != shot_id]

    def lock_asset(self, asset_id: str) -> None:
        if asset_id and asset_id not in self.locked_assets:
            self.locked_assets.append(asset_id)

    def unlock_asset(self, asset_id: str) -> None:
        self.locked_assets = [a for a in self.locked_assets if a != asset_id]


def default_locks_path(project: Project, config: AppConfig | None = None) -> Path:
    """Return path to `locks.json` inside the project's workspace QA directory."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    folder = ws.projects / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{project.id}_locks.json"


def load_locks(project: Project, locks_path: Path | None = None, config: AppConfig | None = None) -> LockSet:
    """Load `LockSet` from `locks.json` merged with any in-project `project.export['qa_locks']` state."""
    base = LockSet()
    inline_raw = project.export.get("qa_locks")
    if isinstance(inline_raw, dict):
        base = LockSet.model_validate(inline_raw)

    target = locks_path or default_locks_path(project, config)
    if target.is_file():
        try:
            disk = LockSet.model_validate(json.loads(target.read_text(encoding="utf-8")))
            for s in disk.locked_shots:
                base.lock_shot(s)
            for a in disk.locked_assets:
                base.lock_asset(a)
            base.caption_style_locked = base.caption_style_locked or disk.caption_style_locked
            base.style_locked = base.style_locked or disk.style_locked
        except Exception:
            pass
    return base


def save_locks(project: Project, locks: LockSet, locks_path: Path | None = None, config: AppConfig | None = None) -> Path:
    """Persist `LockSet` both into `project.export['qa_locks']` (for undoable commands) and `locks.json` on disk."""
    dumped: dict[str, Any] = locks.model_dump(mode="json")
    project.export["qa_locks"] = dumped
    target = locks_path or default_locks_path(project, config)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dumped, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return target
