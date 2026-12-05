"""Persistent job queue backed by SQLite."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from daddykaido.config import AppConfig, load_config
from daddykaido.storage.db import StorageDB

JOB_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS pipeline_jobs (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  params_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'queued',
  stage TEXT NOT NULL DEFAULT '',
  progress REAL NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  created_ts REAL NOT NULL,
  updated_ts REAL NOT NULL
);
"""


class JobManager:
    """Create/list/update jobs. Persists to SQLite so crashes are resumable."""

    def __init__(self, config: AppConfig | None = None, db: StorageDB | None = None) -> None:
        self.config = config or load_config()
        self.db = db or StorageDB(self.config.resolved_sqlite_path())
        with self.db.connection() as conn:
            conn.execute(JOB_TABLE_SQL)

    def create(self, job_type: str, params: dict[str, Any]) -> dict[str, Any]:
        jid = f"job_{uuid.uuid4().hex[:8]}"
        now = time.time()
        row = {"id": jid, "type": job_type, "params_json": json.dumps(params), "status": "queued", "stage": "", "progress": 0.0, "error": "", "created_ts": now, "updated_ts": now}
        with self.db.connection() as conn:
            conn.execute("INSERT INTO pipeline_jobs (id,type,params_json,status,stage,progress,error,created_ts,updated_ts) VALUES (?,?,?,?,?,?,?,?,?)",
                         (jid, job_type, row["params_json"], "queued", "", 0.0, "", now, now))
        return self.get(jid)  # type: ignore[return-value]

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM pipeline_jobs WHERE id=?", (job_id,)).fetchone()
            if not r:
                return None
            return self._row_to_dict(r)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute("SELECT * FROM pipeline_jobs ORDER BY created_ts DESC LIMIT ?", (limit,)).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def update(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "stage", "progress", "error", "params_json"}
        sets = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                vals.append(json.dumps(v) if k == "params_json" and isinstance(v, dict) else v)
        if not sets:
            return
        sets.append("updated_ts=?")
        vals.append(time.time())
        vals.append(job_id)
        with self.db.connection() as conn:
            conn.execute(f"UPDATE pipeline_jobs SET {', '.join(sets)} WHERE id=?", vals)

    def pause(self, job_id: str) -> None:
        j = self.get(job_id)
        if j and j["status"] == "running":
            self.update(job_id, status="paused")

    def cancel(self, job_id: str) -> None:
        j = self.get(job_id)
        if j and j["status"] in ("queued", "running", "paused"):
            self.update(job_id, status="cancelled")

    def resume_params(self, job_id: str) -> dict[str, Any] | None:
        j = self.get(job_id)
        if not j:
            return None
        try:
            return json.loads(j.get("params_json") or "{}")
        except Exception:
            return {}

    def _row_to_dict(self, r: Any) -> dict[str, Any]:
        d = dict(r)
        try:
            d["params"] = json.loads(d.get("params_json") or "{}")
        except Exception:
            d["params"] = {}
        return d
