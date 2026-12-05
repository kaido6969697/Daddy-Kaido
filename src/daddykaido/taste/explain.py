"""Explain taste decisions and export/import."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from daddykaido.config import AppConfig, load_config
from daddykaido.storage.db import StorageDB
from daddykaido.taste.profile import compute_taste_profile, is_frozen, set_frozen, reset_taste


def explain_key(key: str, config: AppConfig | None = None, db: StorageDB | None = None) -> str:
    items = compute_taste_profile(config=config, db=db)
    for it in items:
        if it.key == key or key in it.key:
            return f"{it.key} = {it.value} (evidence {it.evidence_count}, conf {it.confidence}, adjust {it.weight_adjust:+.1f}%): {it.explanation}"
    return f"No taste entry for '{key}'. Need at least 3 signals for this key. Try 'taste show'."


def export_taste(path: Path, config: AppConfig | None = None, db: StorageDB | None = None) -> Path:
    cfg = config or load_config()
    items = compute_taste_profile(config=cfg, db=db)
    payload = [{"key": it.key, "value": it.value, "evidence_count": it.evidence_count, "confidence": it.confidence, "updated_at": it.updated_at, "explanation": it.explanation, "weight_adjust": it.weight_adjust} for it in items]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"exported_at": time.time(), "frozen": is_frozen(config=cfg, db=db), "items": payload}, indent=2), encoding="utf-8")
    return path


def import_taste(path: Path, config: AppConfig | None = None, db: StorageDB | None = None) -> int:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    data = json.loads(path.read_text(encoding="utf-8"))
    from daddykaido.taste.events import record_event
    n = 0
    for it in data.get("items", []):
        record_event(kind="imported", key=str(it.get("key", "")), value=str(it.get("value", "")), weight=1.0, config=cfg, db=store)
        n += 1
    return n
