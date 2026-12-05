"""Taste, channel, injections."""

from __future__ import annotations

import time
from pathlib import Path
import json

from daddykaido.config import AppConfig
from daddykaido.taste.events import record_event, collect_events
from daddykaido.taste.profile import compute_taste_profile, decay_weight, is_frozen, set_frozen, reset_taste
from daddykaido.taste.channel import ChannelKit, save_channel, load_channel, list_channels, use_channel, active_channel
from daddykaido.taste.inject import channel_dna_text, hunter_priors, polish_defaults, should_apply_learning
from daddykaido.taste.explain import explain_key, export_taste, import_taste

def cfg_at(tmp_path: Path) -> AppConfig:
    cfg = AppConfig(workspace_dir=tmp_path/"ws", sqlite_path=tmp_path/"db.sqlite3")
    cfg.ensure_workspace()
    return cfg

def test_record_and_collect(tmp_path):
    cfg=cfg_at(tmp_path)
    record_event("manual_swap", "shot_001", "asset_123", project_id="p1", config=cfg)
    evs=collect_events(project_id="p1", config=cfg)
    assert any(e.kind=="manual_swap" for e in evs)

def test_decay_weight():
    import time as t
    now=t.time()
    assert abs(decay_weight(now, now) - 1.0) < 0.01
    assert abs(decay_weight(now-0.001, now) - 1.0) < 0.01
    half = 60*86400
    assert abs(decay_weight(now-half, now) - 0.5) < 0.01

def test_taste_min_evidence(tmp_path):
    cfg=cfg_at(tmp_path)
    for i in range(2):
        record_event("style", "preset", "dark", project_id="t1", config=cfg)
    items=compute_taste_profile(project_id="t1", config=cfg)
    assert items==[]  # need 3
    record_event("style","preset","dark", project_id="t1", config=cfg)
    items=compute_taste_profile(project_id="t1", config=cfg)
    assert len(items)>=1
    assert items[0].confidence<=0.95

def test_taste_bounded(tmp_path):
    cfg=cfg_at(tmp_path)
    for i in range(10):
        record_event("source", "pexels", "good", project_id="t2", config=cfg)
    items=compute_taste_profile(project_id="t2", config=cfg)
    assert items[0].weight_adjust <=15.0 and items[0].weight_adjust >= -15.0

def test_frozen(tmp_path):
    cfg=cfg_at(tmp_path)
    set_frozen(True, config=cfg)
    assert is_frozen(config=cfg) is True
    assert should_apply_learning(config=cfg) is False
    set_frozen(False, config=cfg)
    assert is_frozen(config=cfg) is False

def test_reset(tmp_path):
    cfg=cfg_at(tmp_path)
    record_event("x","y","z", config=cfg)
    reset_taste(config=cfg)
    assert collect_events(config=cfg)==[]

def test_explain(tmp_path):
    cfg=cfg_at(tmp_path)
    for i in range(3):
        record_event("k","k1","v1", config=cfg)
    msg=explain_key("k1", config=cfg)
    assert "evidence" in msg.lower()
    msg2=explain_key("nonexistent", config=cfg)
    assert "No taste" in msg2

def test_export_import(tmp_path):
    cfg=cfg_at(tmp_path)
    for i in range(3):
        record_event("style","preset","dark", config=cfg)
    out=tmp_path/"exp.json"
    export_taste(out, config=cfg)
    assert out.is_file()
    data=json.loads(out.read_text())
    assert "items" in data
    reset_taste(config=cfg)
    n=import_taste(out, config=cfg)
    assert n>=1

def test_channel_crud(tmp_path):
    cfg=cfg_at(tmp_path)
    kit=ChannelKit(name="MyChan", niche="finance", language="hinglish")
    save_channel(kit, config=cfg)
    loaded=load_channel("MyChan", config=cfg)
    assert loaded and loaded.niche=="finance"
    assert len(list_channels(config=cfg))>=1
    use_channel("MyChan", config=cfg)
    act=active_channel(config=cfg)
    assert act and act.name=="MyChan"

def test_channel_dna(tmp_path):
    cfg=cfg_at(tmp_path)
    kit=ChannelKit(name="C1", niche="history", brand_colors=["#111","#222"], hashtags=["#test"])
    txt=channel_dna_text(kit)
    assert "Channel:" in txt and len(txt)<=800
    assert channel_dna_text(None)==""

def test_hunter_polish(tmp_path):
    kit=ChannelKit(name="C2", niche="history")
    pri=hunter_priors(kit)
    assert "wikimedia" in pri or pri=={}
    pol=polish_defaults(kit)
    assert "caption_style" in pol

def test_channel_edit_flow(tmp_path):
    cfg=cfg_at(tmp_path)
    kit=ChannelKit(name="EditMe", niche="general")
    save_channel(kit, config=cfg)
    kit2=load_channel("EditMe", config=cfg)
    assert kit2
    kit2.style_preset="tech-clean"
    save_channel(kit2, config=cfg)
    assert load_channel("EditMe", config=cfg).style_preset=="tech-clean"
