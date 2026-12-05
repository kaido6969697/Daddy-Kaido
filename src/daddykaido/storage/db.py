"""SQLite persistence layer for registered assets (with licensing), runs, and cache index."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    type TEXT NOT NULL,
    duration REAL,
    license TEXT NOT NULL DEFAULT 'unknown',
    source_url TEXT NOT NULL DEFAULT '',
    attribution TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    run_type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS cache_entries (
    cache_key TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    payload_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS http_cache (
    cache_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    headers_json TEXT NOT NULL DEFAULT '{}',
    body_json TEXT NOT NULL,
    fetched_ts REAL NOT NULL,
    expires_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS source_quotas (
    source TEXT PRIMARY KEY,
    month_key TEXT NOT NULL,
    monthly_limit INTEGER,
    monthly_remaining INTEGER,
    window_remaining INTEGER,
    window_reset_ts REAL NOT NULL DEFAULT 0.0,
    updated_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_library (
    asset_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    local_path TEXT NOT NULL,
    proxy_path TEXT NOT NULL DEFAULT '',
    thumbnail_path TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0.0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    fps REAL NOT NULL DEFAULT 0.0,
    phash TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    tags_text TEXT NOT NULL DEFAULT '',
    queries_text TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    author_url TEXT NOT NULL DEFAULT '',
    page_url TEXT NOT NULL DEFAULT '',
    license_id TEXT NOT NULL,
    license_name TEXT NOT NULL,
    license_url TEXT NOT NULL DEFAULT '',
    attribution_required INTEGER NOT NULL DEFAULT 0,
    requires_credit_text INTEGER NOT NULL DEFAULT 0,
    retrieved_at TEXT NOT NULL,
    raw_metadata_json TEXT NOT NULL DEFAULT '{}',
    last_used_ts REAL NOT NULL DEFAULT 0.0,
    UNIQUE(source, source_id)
);

CREATE TABLE IF NOT EXISTS library_usage (
    asset_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    shot_id TEXT NOT NULL,
    used_ts REAL NOT NULL,
    PRIMARY KEY (asset_id, project_id, shot_id)
);

CREATE TABLE IF NOT EXISTS hunt_state (
    project_id TEXT NOT NULL,
    shot_id TEXT NOT NULL,
    plan_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    result_json TEXT NOT NULL,
    updated_ts REAL NOT NULL,
    PRIMARY KEY (project_id, shot_id)
);

CREATE TABLE IF NOT EXISTS qa_rejected_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL, asset_id TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
    source_id TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    UNIQUE(project_id, asset_id)
);
CREATE TABLE IF NOT EXISTS qa_approved_shots (
    project_id TEXT NOT NULL, shot_id TEXT NOT NULL, asset_id TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    PRIMARY KEY (project_id, shot_id)
);
CREATE TABLE IF NOT EXISTS qa_user_overrides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL, shot_id TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL, payload_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qa_fix_outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL, iteration INTEGER NOT NULL, shot_id TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL, params_json TEXT NOT NULL DEFAULT '{}',
    success INTEGER NOT NULL DEFAULT 0, score_delta REAL NOT NULL DEFAULT 0.0, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qa_calibration (
    provider_id TEXT NOT NULL, model_id TEXT NOT NULL,
    accuracy REAL NOT NULL DEFAULT 0.0, injection_resistance REAL NOT NULL DEFAULT 0.0,
    json_validity REAL NOT NULL DEFAULT 0.0, latency_ms REAL NOT NULL DEFAULT 0.0,
    reliability_score REAL NOT NULL DEFAULT 0.0, details_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider_id, model_id)
);
"""


class StorageDB:
    """Lightweight SQLite store tracking media assets (including license provenance), runs, and cache metadata."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS asset_library_fts USING fts5(asset_id UNINDEXED, search_blob)"
                )
            except sqlite3.OperationalError:
                pass

    def connection(self) -> sqlite3.Connection:
        """Open a row-mapped SQLite connection for storage submodules."""
        return self._connect()

    def upsert_asset(
        self,
        asset_id: str,
        path: str,
        asset_type: str = "video",
        duration: float | None = None,
        license_name: str = "unknown",
        source_url: str = "",
        attribution: str = "",
        sha256: str = "",
    ) -> dict[str, Any]:
        """Insert or update an asset record with full license provenance."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO assets (id, path, type, duration, license, source_url, attribution, sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    path=excluded.path,
                    type=excluded.type,
                    duration=excluded.duration,
                    license=excluded.license,
                    source_url=excluded.source_url,
                    attribution=excluded.attribution,
                    sha256=excluded.sha256
                """,
                (asset_id, path, asset_type, duration, license_name, source_url, attribution, sha256, now),
            )
        return self.get_asset(asset_id) or {}

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        return dict(row) if row else None

    def list_assets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM assets ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def record_run(
        self,
        run_id: str,
        project_id: str,
        run_type: str,
        status: str,
        details: dict[str, Any] | None = None,
        finished: bool = False,
    ) -> dict[str, Any]:
        """Insert or update a pipeline/render execution run."""
        now = _utc_now()
        finished_at = now if finished else None
        payload = json.dumps(details or {}, default=str)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (id, project_id, run_type, status, started_at, finished_at, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status,
                    finished_at=COALESCE(excluded.finished_at, runs.finished_at),
                    details_json=excluded.details_json
                """,
                (run_id, project_id, run_type, status, now, finished_at, payload),
            )
        return self.get_run(run_id) or {}

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["details"] = json.loads(d.pop("details_json", "{}"))
        return d

    def upsert_cache_entry(
        self,
        cache_key: str,
        namespace: str,
        content_hash: str,
        payload_path: str,
        size_bytes: int,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cache_entries (cache_key, namespace, content_hash, payload_path, size_bytes, created_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    content_hash=excluded.content_hash,
                    payload_path=excluded.payload_path,
                    size_bytes=excluded.size_bytes,
                    metadata_json=excluded.metadata_json
                """,
                (cache_key, namespace, content_hash, payload_path, size_bytes, _utc_now(), json.dumps(metadata or {})),
            )

    def get_cache_entry(self, cache_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cache_entries WHERE cache_key = ?", (cache_key,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
        return d
