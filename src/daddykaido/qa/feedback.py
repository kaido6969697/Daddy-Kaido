"""SQLite QA feedback store (rejected assets, approved shots, user overrides, fix outcomes, and calibration scores)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from daddykaido.storage.db import StorageDB


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


class QAFeedbackStore:
    """Persistent read/write repository for Phase 6 editorial feedback & Phase 7 learning memory."""

    def __init__(self, db: StorageDB) -> None:
        self.db = db

    def reject_asset(
        self,
        project_id: str,
        asset_id: str,
        reason: str = "",
        source: str = "",
        source_id: str = "",
        author: str = "",
    ) -> dict[str, Any]:
        """Record a rejected asset for `project_id` so Hunter and FixExecutor exclude it."""
        now = _utc_now()
        with self.db.connection() as conn:
            if not source and asset_id:
                lib_row = conn.execute(
                    "SELECT source, source_id, author FROM asset_library WHERE asset_id = ?", (asset_id,)
                ).fetchone()
                if lib_row is not None:
                    source = str(lib_row["source"])
                    source_id = str(lib_row["source_id"])
                    author = str(lib_row["author"])
            conn.execute(
                """
                INSERT INTO qa_rejected_assets (project_id, asset_id, source, source_id, author, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, asset_id) DO UPDATE SET
                    source=excluded.source, source_id=excluded.source_id,
                    author=excluded.author, reason=excluded.reason, created_at=excluded.created_at
                """,
                (project_id, asset_id, source, source_id, author, reason, now),
            )
            row = conn.execute(
                "SELECT * FROM qa_rejected_assets WHERE project_id = ? AND asset_id = ?", (project_id, asset_id)
            ).fetchone()
        return dict(row) if row else {}

    def list_rejected_assets(self, project_id: str | None = None) -> list[dict[str, Any]]:
        """Read-only query returning rejected assets for `project_id` (or all projects if None)."""
        with self.db.connection() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM qa_rejected_assets WHERE project_id = ? ORDER BY id DESC", (project_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM qa_rejected_assets ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def rejected_exclusion_sets(self, project_id: str) -> tuple[set[str], set[tuple[str, str]]]:
        """Return `(rejected_asset_ids, rejected_source_pairs)` for fast O(1) filtering in Hunter."""
        rows = self.list_rejected_assets(project_id)
        aids = {str(r["asset_id"]) for r in rows if r.get("asset_id")}
        pairs = {(str(r["source"]), str(r["source_id"])) for r in rows if r.get("source") and r.get("source_id")}
        return aids, pairs

    def approve_shot(self, project_id: str, shot_id: str, asset_id: str = "", note: str = "") -> dict[str, Any]:
        """Record explicit shot approval."""
        now = _utc_now()
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO qa_approved_shots (project_id, shot_id, asset_id, note, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, shot_id) DO UPDATE SET
                    asset_id=excluded.asset_id, note=excluded.note, created_at=excluded.created_at
                """,
                (project_id, shot_id, asset_id, note, now),
            )
            row = conn.execute(
                "SELECT * FROM qa_approved_shots WHERE project_id = ? AND shot_id = ?", (project_id, shot_id)
            ).fetchone()
        return dict(row) if row else {}

    def list_approved_shots(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM qa_approved_shots WHERE project_id = ? ORDER BY shot_id", (project_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def record_user_override(
        self, project_id: str, action: str, shot_id: str = "", payload: dict[str, Any] | None = None
    ) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO qa_user_overrides (project_id, shot_id, action, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, shot_id, action, json.dumps(payload or {}), _utc_now()),
            )

    def list_user_overrides(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM qa_user_overrides WHERE project_id = ? ORDER BY id DESC", (project_id,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json", "{}"))
            out.append(d)
        return out

    def record_fix_outcome(
        self,
        project_id: str,
        iteration: int,
        action: str,
        success: bool,
        score_delta: float,
        shot_id: str = "",
        params: dict[str, Any] | None = None,
    ) -> None:
        """Record whether an automatic fix improved or hurt `VideoScore`."""
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO qa_fix_outcomes (project_id, iteration, shot_id, action, params_json, success, score_delta, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, iteration, shot_id, action, json.dumps(params or {}), 1 if success else 0, round(score_delta, 3), _utc_now()),
            )

    def list_fix_outcomes(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM qa_fix_outcomes WHERE project_id = ? ORDER BY id ASC", (project_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM qa_fix_outcomes ORDER BY id ASC").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["params"] = json.loads(d.pop("params_json", "{}"))
            d["success"] = bool(d["success"])
            out.append(d)
        return out

    def save_calibration(
        self,
        provider_id: str,
        model_id: str,
        accuracy: float,
        injection_resistance: float,
        json_validity: float,
        latency_ms: float,
        reliability_score: float,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO qa_calibration (
                    provider_id, model_id, accuracy, injection_resistance, json_validity,
                    latency_ms, reliability_score, details_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider_id, model_id) DO UPDATE SET
                    accuracy=excluded.accuracy, injection_resistance=excluded.injection_resistance,
                    json_validity=excluded.json_validity, latency_ms=excluded.latency_ms,
                    reliability_score=excluded.reliability_score, details_json=excluded.details_json,
                    updated_at=excluded.updated_at
                """,
                (
                    provider_id, model_id, round(accuracy, 4), round(injection_resistance, 4),
                    round(json_validity, 4), round(latency_ms, 2), round(reliability_score, 4),
                    json.dumps(details or {}), _utc_now(),
                ),
            )

    def load_calibration_scores(self) -> dict[tuple[str, str], float]:
        """Return `(provider_id, model_id) -> reliability_score` for Baddy `qa_vision` routing."""
        with self.db.connection() as conn:
            rows = conn.execute("SELECT provider_id, model_id, reliability_score FROM qa_calibration").fetchall()
        scores: dict[tuple[str, str], float] = {}
        for r in rows:
            pid, mid, sc = str(r["provider_id"]), str(r["model_id"]), float(r["reliability_score"])
            scores[(pid, mid)] = sc
            if (pid, "*") not in scores or sc > scores[(pid, "*")]:
                scores[(pid, "*")] = sc
        return scores

    def list_calibrations(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute("SELECT * FROM qa_calibration ORDER BY reliability_score DESC").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json", "{}"))
            out.append(d)
        return out
