"""Channel Kit: per-channel presets and brand kit."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from daddykaido.config import AppConfig, load_config
from daddykaido.storage.db import StorageDB


class ChannelKit(BaseModel):
    name: str = Field(description="Unique channel name")
    niche: str = "general"
    language: str = "en"  # e.g., en, hinglish, hi
    audience: str = "general audience"
    default_format: Literal["short", "long"] = "short"
    style_preset: str = "documentary-dark"
    caption_style: str = "highlight_box"
    music_mood: str = "calm"
    brand_colors: list[str] = Field(default_factory=lambda: ["#0F172A", "#F59E0B"])
    fonts: list[str] = Field(default_factory=list)
    logo_path: str = ""
    watermark_path: str = ""
    intro_template: str = ""
    outro_template: str = ""
    hashtags: list[str] = Field(default_factory=list)
    title_style: str = "curiosity"
    disclaimers: str = ""
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


def channel_table_sql() -> str:
    return """CREATE TABLE IF NOT EXISTS channel_kits (
        name TEXT PRIMARY KEY, niche TEXT NOT NULL, language TEXT NOT NULL, audience TEXT NOT NULL,
        default_format TEXT NOT NULL, style_preset TEXT NOT NULL, caption_style TEXT NOT NULL, music_mood TEXT NOT NULL,
        brand_colors_json TEXT NOT NULL, fonts_json TEXT NOT NULL, logo_path TEXT NOT NULL, watermark_path TEXT NOT NULL,
        intro_template TEXT NOT NULL, outro_template TEXT NOT NULL, hashtags_json TEXT NOT NULL, title_style TEXT NOT NULL,
        disclaimers TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
    )"""


def save_channel(kit: ChannelKit, config: AppConfig | None = None, db: StorageDB | None = None) -> None:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute(channel_table_sql())
        conn.execute("INSERT INTO channel_kits (name,niche,language,audience,default_format,style_preset,caption_style,music_mood,brand_colors_json,fonts_json,logo_path,watermark_path,intro_template,outro_template,hashtags_json,title_style,disclaimers,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET niche=excluded.niche, language=excluded.language, audience=excluded.audience, default_format=excluded.default_format, style_preset=excluded.style_preset, caption_style=excluded.caption_style, music_mood=excluded.music_mood, brand_colors_json=excluded.brand_colors_json, fonts_json=excluded.fonts_json, logo_path=excluded.logo_path, watermark_path=excluded.watermark_path, intro_template=excluded.intro_template, outro_template=excluded.outro_template, hashtags_json=excluded.hashtags_json, title_style=excluded.title_style, disclaimers=excluded.disclaimers, updated_at=excluded.updated_at",
                     (kit.name, kit.niche, kit.language, kit.audience, kit.default_format, kit.style_preset, kit.caption_style, kit.music_mood, json.dumps(kit.brand_colors), json.dumps(kit.fonts), kit.logo_path, kit.watermark_path, kit.intro_template, kit.outro_template, json.dumps(kit.hashtags), kit.title_style, kit.disclaimers, kit.created_at, time.time()))
        # workspace active channel marker
        conn.execute("CREATE TABLE IF NOT EXISTS taste_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        # do not overwrite unless explicit use() called
        pass


def load_channel(name: str, config: AppConfig | None = None, db: StorageDB | None = None) -> ChannelKit | None:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute(channel_table_sql())
        r = conn.execute("SELECT * FROM channel_kits WHERE name=?", (name,)).fetchone()
        if not r:
            return None
        d = dict(r)
        return ChannelKit(name=d["name"], niche=d["niche"], language=d["language"], audience=d["audience"], default_format=d["default_format"], style_preset=d["style_preset"], caption_style=d["caption_style"], music_mood=d["music_mood"], brand_colors=json.loads(d["brand_colors_json"] or "[]"), fonts=json.loads(d["fonts_json"] or "[]"), logo_path=d["logo_path"], watermark_path=d["watermark_path"], intro_template=d["intro_template"], outro_template=d["outro_template"], hashtags=json.loads(d["hashtags_json"] or "[]"), title_style=d["title_style"], disclaimers=d["disclaimers"], created_at=float(d["created_at"]), updated_at=float(d["updated_at"]))


def list_channels(config: AppConfig | None = None, db: StorageDB | None = None) -> list[ChannelKit]:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute(channel_table_sql())
        rows = conn.execute("SELECT * FROM channel_kits ORDER BY updated_at DESC").fetchall()
        out: list[ChannelKit] = []
        for r in rows:
            ck = load_channel(str(r["name"]), config=cfg, db=store)
            if ck:
                out.append(ck)
        return out


def use_channel(name: str, config: AppConfig | None = None, db: StorageDB | None = None) -> None:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS taste_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("INSERT INTO taste_meta (k,v) VALUES ('active_channel',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (name,))


def active_channel(config: AppConfig | None = None, db: StorageDB | None = None) -> ChannelKit | None:
    cfg = config or load_config()
    store = db or StorageDB(cfg.resolved_sqlite_path())
    with store.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS taste_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        r = conn.execute("SELECT v FROM taste_meta WHERE k='active_channel'").fetchone()
        if not r:
            return None
        return load_channel(str(r["v"]), config=cfg, db=store)
