"""Event collection for taste learning from feedback tables and manual signals."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from daddykaido.config import AppConfig, load_config
from daddykaido.storage.db import StorageDB


@dataclass
class TasteEvent:
    kind: str
    key: str
    value: str
    weight: float
    ts: float
    meta: dict[str, Any]


def collect_events(project_id: str | None = None, config: AppConfig | None = None, db: StorageDB | None = None) -> list[TasteEvent]:
    """Gather signals from Phase 6 tables and custom taste_events."""
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    out: list[TasteEvent] = []
    with store.connection() as conn:
        # ensure taste_events table exists
        conn.execute("""CREATE TABLE IF NOT EXISTS taste_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, weight REAL NOT NULL DEFAULT 1.0, ts REAL NOT NULL, meta_json TEXT NOT NULL DEFAULT '{}'
        )""")
        rows = conn.execute("SELECT * FROM taste_events" + (" WHERE project_id=?" if project_id else "") + " ORDER BY ts DESC LIMIT 500", (project_id,) if project_id else ()).fetchall()
        for r in rows:
            out.append(TasteEvent(kind=str(r["kind"]), key=str(r["key"]), value=str(r["value"]), weight=float(r["weight"]), ts=float(r["ts"]), meta={}))
        # rejected assets
        try:
            rej = conn.execute("SELECT source, author, reason FROM qa_rejected_assets" + (" WHERE project_id=?" if project_id else ""), (project_id,) if project_id else ()).fetchall()
            for rr in rej:
                out.append(TasteEvent(kind="rejected_asset", key=f"author:{rr['author']}" if rr["author"] else f"source:{rr['source']}", value=str(rr["reason"] or "rejected"), weight=1.0, ts=time.time(), meta={}))
        except Exception:
            pass
        # fix outcomes
        try:
            fixs = conn.execute("SELECT action, success, score_delta FROM qa_fix_outcomes" + (" WHERE project_id=?" if project_id else "" ), (project_id,) if project_id else ()).fetchall()
            for fr in fixs:
                out.append(TasteEvent(kind="fix_outcome", key=str(fr["action"]), value="success" if fr["success"] else "fail", weight=1.0, ts=time.time(), meta={"delta": fr["score_delta"]}))
        except Exception:
            pass
        # approved shots
        try:
            appr = conn.execute("SELECT shot_id, asset_id FROM qa_approved_shots" + (" WHERE project_id=?" if project_id else ""), (project_id,) if project_id else ()).fetchall()
            for ar in appr:
                out.append(TasteEvent(kind="approved", key=str(ar["shot_id"]), value=str(ar["asset_id"]), weight=0.8, ts=time.time(), meta={}))
        except Exception:
            pass
    return out


def record_event(kind: str, key: str, value: str, project_id: str = "_global", weight: float = 1.0, meta: dict[str, Any] | None = None, config: AppConfig | None = None, db: StorageDB | None = None) -> None:
    """Persist a taste signal (manual swap, style choice, variant pick, etc.)."""
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    import json
    with store.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS taste_events (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, weight REAL NOT NULL DEFAULT 1.0, ts REAL NOT NULL, meta_json TEXT NOT NULL DEFAULT '{}')")
        conn.execute("INSERT INTO taste_events (project_id,kind,key,value,weight,ts,meta_json) VALUES (?,?,?,?,?,?,?)", (project_id, kind, key, value, weight, time.time(), json.dumps(meta or {})))
