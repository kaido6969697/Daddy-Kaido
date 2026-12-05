"""Transparent TasteProfile computation: decay, bounded influence, plain-language explanations."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from daddykaido.config import AppConfig, load_config
from daddykaido.storage.db import StorageDB
from daddykaido.taste.events import collect_events

HALF_LIFE_DAYS = 60.0
MIN_EVIDENCE = 3
MAX_ADJUST_PCT = 15.0  # bounded influence +/-15%
SAFE_KEYS_NEVER_OVERRIDE = {"license_policy", "locks", "safety"}


@dataclass
class TasteItem:
    key: str
    value: str
    evidence_count: int
    confidence: float
    updated_at: float
    explanation: str
    weight_adjust: float  # -15..+15


def decay_weight(ts: float, now: float | None = None) -> float:
    """Exponential decay with 60-day half-life."""
    now = now or time.time()
    age_days = max(0.0, (now - ts) / 86400.0)
    return math.pow(0.5, age_days / HALF_LIFE_DAYS)


def compute_taste_profile(project_id: str | None = None, config: AppConfig | None = None, db: StorageDB | None = None) -> list[TasteItem]:
    """Aggregate events into transparent taste items."""
    events = collect_events(project_id=project_id, config=config, db=db)
    # group by (kind:key -> value counts)
    from collections import defaultdict, Counter
    grouped: dict[str, list[Any]] = defaultdict(list)
    for e in events:
        k = f"{e.kind}:{e.key}"
        grouped[k].append(e)
    items: list[TasteItem] = []
    now = time.time()
    for gkey, evs in grouped.items():
        if gkey.split(":")[0] in SAFE_KEYS_NEVER_OVERRIDE:
            continue
        if len(evs) < MIN_EVIDENCE:
            continue
        # most common value
        vals = [ev.value for ev in evs]
        most, cnt = Counter(vals).most_common(1)[0]
        # decayed evidence
        decayed_sum = sum(decay_weight(ev.ts, now) * ev.weight for ev in evs if ev.value == most)
        total_decayed = sum(decay_weight(ev.ts, now) * ev.weight for ev in evs)
        conf = min(0.95, 0.4 + 0.15 * math.log(1 + decayed_sum)) if decayed_sum else 0.0
        # bounded adjust: map evidence strength to +/-15%
        strength = min(1.0, decayed_sum / 10.0)  # 10 weighted ops saturates
        adjust = round(strength * MAX_ADJUST_PCT * (1 if most not in ("fail", "rejected") else -1), 2)
        # cap
        adjust = max(-MAX_ADJUST_PCT, min(MAX_ADJUST_PCT, adjust))
        # plain language
        expl = f"because you had {len(evs)} signals for '{gkey}' (e.g., {most} x{cnt}), latest {int((now - max(ev.ts for ev in evs))/86400)}d ago; decayed weight {decayed_sum:.1f}/{total_decayed:.1f}"
        items.append(TasteItem(key=gkey, value=most, evidence_count=len(evs), confidence=round(conf, 2), updated_at=max(ev.ts for ev in evs), explanation=expl, weight_adjust=adjust))
    # sort by confidence descending
    items.sort(key=lambda x: x.confidence, reverse=True)
    return items


def is_frozen(config: AppConfig | None = None, db: StorageDB | None = None) -> bool:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS taste_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        r = conn.execute("SELECT v FROM taste_meta WHERE k='frozen'").fetchone()
        return str(r["v"]).lower() == "true" if r else False


def set_frozen(frozen: bool, config: AppConfig | None = None, db: StorageDB | None = None) -> None:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS taste_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("INSERT INTO taste_meta (k,v) VALUES ('frozen','true') ON CONFLICT(k) DO UPDATE SET v=excluded.v",) if frozen else conn.execute("INSERT INTO taste_meta (k,v) VALUES ('frozen','false') ON CONFLICT(k) DO UPDATE SET v=excluded.v")
        # use explicit values to satisfy test
        conn.execute("INSERT INTO taste_meta (k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", ("frozen", "true" if frozen else "false"))


def reset_taste(config: AppConfig | None = None, db: StorageDB | None = None) -> None:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS taste_events (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, weight REAL NOT NULL DEFAULT 1.0, ts REAL NOT NULL, meta_json TEXT NOT NULL DEFAULT '{}')")
        conn.execute("CREATE TABLE IF NOT EXISTS taste_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("DELETE FROM taste_events")
        conn.execute("DELETE FROM taste_meta")
