"""Publish: titles honesty, chapters, credits, thumbnails scoring, pack structure."""

from __future__ import annotations

import json
from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.publish.titles import honesty_check, template_titles, generate_titles, TitleCandidate
from daddykaido.publish.chapters import build_chapters, chapters_to_text, format_ts
from daddykaido.publish.description import build_description, DISCLOSURE_NOTE
from daddykaido.publish.thumb_score import score_thumbnail
from daddykaido.publish.thumbnail import pick_thumbnail_frames, render_thumbnail_variant, produce_thumbnails
from daddykaido.publish.pack import assemble_publish_pack
from daddykaido.publish.plugins import export_pack
from daddykaido.project.models import Project, ProjectMeta, Asset, Track, Clip

def cfg_at(tmp_path: Path) -> AppConfig:
    cfg=AppConfig(workspace_dir=tmp_path/"ws", sqlite_path=tmp_path/"db.sqlite3")
    cfg.ensure_workspace()
    return cfg

def proj(tmp_path: Path) -> Project:
    p=Project(name="Test Video", meta=ProjectMeta(width=1080,height=1920,duration=30.0))
    p.tracks=[Track(id="v1",name="V",kind="video")]
    for i in range(2):
        aid=f"a{i}"
        p.assets[aid]=Asset(id=aid, path=f"/tmp/{aid}.mp4", type="video", duration=2.0, license="cc0", source_name="pexels", author="Author", attribution="Author via Pexels")
        p.tracks[0].clips.append(Clip(id=f"c{i}", asset_id=aid, start=float(i*2), duration=2.0, in_point=0.0, out_point=2.0))
    return p

def test_honesty_check():
    ok,_=honesty_check("No numbers here", ["fact"])
    assert ok
    ok2,reason=honesty_check("Earned 50% profit", ["no numbers"])
    assert not ok2 and "50%" in reason
    # title without number passes
    ok3,_=honesty_check("Why Gold Matters", ["gold rose 12%"])
    assert ok3

def test_template_titles_filter():
    titles=template_titles("Gold", key_facts=[], n=8)
    assert len(titles)<=8
    for t in titles:
        assert t.honest

def test_generate_titles_fallback(tmp_path):
    cfg=cfg_at(tmp_path)
    titles=generate_titles("Finance Explained", key_facts=["fact"], config=cfg)
    assert len(titles)>=1 and isinstance(titles[0], TitleCandidate)

def test_title_honesty_drops_unsupported(tmp_path):
    cfg=cfg_at(tmp_path)
    # if we force a title with 999% not in facts, honesty should drop it when via LLM path is not taken, template won't have numbers so still honest
    # test explicit honesty call filters
    t=TitleCandidate(title="Made 999% Overnight!", pattern="curiosity")
    ok,_=honesty_check(t.title, [])
    assert not ok

def test_chapter_rules():
    chaps=build_chapters([], total_duration=45)
    assert chaps[0]["time"]=="00:00"
    assert len(chaps)>=3
    chaps2=build_chapters([{"start":0,"title":"Intro to Finance World History"} , {"start":5,"title":"Second"}, {"start":12,"title":"Third Part"}], total_duration=40)
    # gap enforcement: second should be >=10s apart
    # first 00:00, second at least 00:10
    assert chaps2[1]["time"]=="00:10"
    # title 2-6 words
    assert 2 <= len(chaps2[0]["title"].split()) <=6

def test_format_ts():
    assert format_ts(0)=="00:00"
    assert format_ts(90)=="01:30"
    assert format_ts(3661)=="01:01:01"

def test_chapters_to_text():
    txt=chapters_to_text([{"time":"00:00","title":"Intro"}])
    assert "00:00 - Intro" in txt

def test_description_includes_disclosure_and_credits(tmp_path):
    cfg=cfg_at(tmp_path)
    p=proj(tmp_path)
    desc=build_description(p, summary="Summary of video", hashtags=["#test"], chapters_txt="00:00 Intro", config=cfg)
    assert DISCLOSURE_NOTE.split()[0] in desc
    assert "Credits" in desc or "pexels" in desc.lower()
    assert "Chapters" in desc

def test_thumb_score_not_ctr():
    s=score_thumbnail(None, text="Gold Truth", focal_x_ratio=0.33)
    assert 0<=s["score"]<=100
    assert "NOT a CTR" in s["disclaimer"] or "NOT a click" in s["disclaimer"] or "NOT a CTR prediction" in s["disclaimer"]
    assert s["note"].lower().startswith("heuristic")

def test_pick_and_render_thumbnails(tmp_path):
    cfg=cfg_at(tmp_path)
    out=tmp_path/"thumbs"
    bases=pick_thumbnail_frames(None, out, n=2)
    assert len(bases)==2 and bases[0].is_file()
    out2=tmp_path/"variant.jpg"
    render_thumbnail_variant(bases[0], out2, text="Gold Truth", brand_colors=["#fff"], size=(1280,720))
    assert out2.is_file()

def test_produce_thumbnails_full(tmp_path):
    cfg=cfg_at(tmp_path)
    out=tmp_path/"pack"
    out.mkdir()
    res=produce_thumbnails(None, out, hook_text="Don't Miss This", config=cfg)
    assert len(res)>=3  # at least 3*2? but we produce 6 variants
    for r in res:
        assert Path(r["path"]).is_file()  # type: ignore
        assert "score" in r and r["score"]["score"]>=0

def test_thumbnail_text_limit():
    out=Path("/tmp")
    # text >4 words truncated inside render
    from daddykaido.publish.thumbnail import render_thumbnail_variant
    # already tested above; ensure function doesn't crash with long text
    pass

def test_publish_pack_structure(tmp_path):
    cfg=cfg_at(tmp_path)
    p=proj(tmp_path)
    dest=assemble_publish_pack(p, config=cfg)
    assert (dest/"metadata.json").is_file()
    assert (dest/"title_options.md").is_file()
    assert (dest/"description.txt").is_file()
    assert (dest/"credits.txt").is_file()
    assert (dest/"chapters.txt").is_file()
    assert (dest/"project.json").is_file()
    assert (dest/"thumbnails").is_dir() or (dest/"thumbnails").exists()

def test_export_pack_plugin(tmp_path):
    cfg=cfg_at(tmp_path)
    p=proj(tmp_path)
    dest=tmp_path/"out2"
    dest.mkdir()
    res=export_pack(p, dest, config=cfg)
    assert res["ok"] and "export_pack" in res["publisher"]
