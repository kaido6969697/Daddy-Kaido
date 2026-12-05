"""Persistent per-project hunt state in SQLite so interrupted runs resume cleanly without repeating API calls or downloads."""

from __future__ import annotations

import json
import time
from pathlib import Path

from daddykaido.hunt.models import HuntResult
from daddykaido.storage.db import StorageDB


class HuntStateStore:
    """Reads and writes per-(project_id, shot_id) `HuntResult` checkpoints in SQLite (`hunt_state` table)."""

    def __init__(self, db: StorageDB, project_id: str, plan_hash: str = "") -> None:
        self.db = db
        self.project_id = project_id
        self.plan_hash = plan_hash

    def save_shot_result(self, result: HuntResult) -> None:
        """Persist `HuntResult` atomically right after a shot resolves, substitutes, or fails."""
        payload = json.dumps(result.model_dump(mode="json"), ensure_ascii=False)
        now = time.time()
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO hunt_state (project_id, shot_id, plan_hash, status, result_json, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, shot_id) DO UPDATE SET
                    plan_hash=excluded.plan_hash,
                    status=excluded.status,
                    result_json=excluded.result_json,
                    updated_ts=excluded.updated_ts
                """,
                (self.project_id, result.shot_id, self.plan_hash, result.status, payload, now),
            )

    def get_shot_result(self, shot_id: str) -> HuntResult | None:
        """Load previously saved `HuntResult` for `shot_id` if present."""
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT result_json FROM hunt_state WHERE project_id = ? AND shot_id = ?",
                (self.project_id, shot_id),
            ).fetchone()
        if row is None:
            return None
        try:
            return HuntResult.model_validate_json(str(row["result_json"]))
        except Exception:
            return None

    def load_all_results(self) -> dict[str, HuntResult]:
        """Return `{shot_id: HuntResult}` for all saved shots in `self.project_id`."""
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT shot_id, result_json FROM hunt_state WHERE project_id = ? ORDER BY shot_id",
                (self.project_id,),
            ).fetchall()
        out: dict[str, HuntResult] = {}
        for r in rows:
            try:
                res = HuntResult.model_validate_json(str(r["result_json"]))
                out[str(r["shot_id"])] = res
            except Exception:
                continue
        return out

    def is_resumable_resolved(self, shot_id: str, library: object | None = None) -> HuntResult | None:
        """Return saved `HuntResult` if the shot already succeeded and its local asset file still exists on disk."""
        existing = self.get_shot_result(shot_id)
        if existing is None:
            return None
        if existing.status == "skipped_render_engine":
            return existing
        if existing.status in ("resolved", "substituted"):
            if existing.substituted_produced_by == "render_engine":
                return existing
            if existing.chosen_asset_id and library is not None and hasattr(library, "get"):
                row = library.get(existing.chosen_asset_id)
                if row and Path(str(row.get("local_path") or "")).is_file():
                    return existing
        return None

    def clear_project_state(self) -> int:
        """Clear saved hunt state for `self.project_id` (used when forcing a clean re-hunt)."""
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM hunt_state WHERE project_id = ?", (self.project_id,))
            return int(cur.rowcount or 0)
