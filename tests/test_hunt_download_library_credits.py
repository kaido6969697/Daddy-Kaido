"""Tests for AssetDownloader (HTTP Range resume, corrupt media rejection, 540p proxy/thumb), AssetLibrary (FTS5 + prune), and credits.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from daddykaido.errors import HuntError, LicenseError
from daddykaido.hunt.credits import build_credits_files
from daddykaido.hunt.download import AssetDownloader
from daddykaido.hunt.http import create_hunt_http_client
from daddykaido.hunt.library import AssetLibrary
from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, Rendition
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import Asset, Clip, Project, Track
from daddykaido.storage.db import StorageDB


def _generate_sample_mp4(path: Path) -> bytes:
    run_ffmpeg(
        [
            "-f", "lavfi", "-i", "color=c=#2563EB:s=640x1138:r=30:d=3.0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path),
        ]
    )
    return path.read_bytes()


def test_downloader_resumes_partial_part_file_via_http_range_and_generates_proxy_and_thumb(tmp_path: Path) -> None:
    src_mp4 = tmp_path / "upstream.mp4"
    full_bytes = _generate_sample_mp4(src_mp4)
    split_at = len(full_bytes) // 2

    cand = Candidate(
        source="pexels",
        source_id="9901",
        kind="video",
        title="Ocean Cliff Waves",
        tags=["ocean", "waves"],
        author="Elena Visuals",
        duration=3.0,
        width=640,
        height=1138,
        fps=30.0,
        orientation="portrait",
        renditions=[Rendition(url="https://cdn.example.org/9901.mp4", width=640, height=1138, fps=30.0, size=len(full_bytes), mime="video/mp4")],
        license=normalize_license("Pexels License", source="pexels"),
    )

    assets_dir = tmp_path / "assets"
    orig_dir = assets_dir / "originals"
    orig_dir.mkdir(parents=True, exist_ok=True)
    # Seed interrupted `.part` file with first half of bytes
    (orig_dir / "pexels_9901.mp4.part").write_bytes(full_bytes[:split_at])

    seen_ranges: list[str] = []

    def _range_handler(req: httpx.Request) -> httpx.Response:
        rng = req.headers.get("Range", "")
        seen_ranges.append(rng)
        if rng == f"bytes={split_at}-":
            return httpx.Response(206, content=full_bytes[split_at:], headers={"Content-Range": f"bytes {split_at}-{len(full_bytes)-1}/{len(full_bytes)}"})
        return httpx.Response(200, content=full_bytes)

    async def _run() -> None:
        async with create_hunt_http_client(transport=httpx.MockTransport(_range_handler)) as client:
            dl = AssetDownloader(assets_dir=assets_dir, client=client)
            info = await dl.download_and_verify(cand, "https://cdn.example.org/9901.mp4")
            assert seen_ranges == [f"bytes={split_at}-"]
            assert Path(info.local_path).is_file()
            assert not (orig_dir / "pexels_9901.mp4.part").exists()
            assert Path(info.proxy_path).is_file()
            assert Path(info.thumbnail_path).is_file()
            assert len(info.sha256) == 64
            assert len(info.phash) == 16
            assert info.duration >= 2.8

    asyncio.run(_run())


def test_downloader_deletes_and_rejects_corrupt_non_media_payload(tmp_path: Path) -> None:
    cand = Candidate(
        source="pixabay",
        source_id="bad404",
        kind="video",
        title="Broken",
        license=normalize_license("Pixabay License", source="pixabay"),
    )

    def _corrupt_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"NOT_A_VALID_MP4_STREAM_JUST_GARBAGE_BYTES_1234567890")

    async def _run() -> None:
        from daddykaido.errors import DaddyKaidoError
        async with create_hunt_http_client(transport=httpx.MockTransport(_corrupt_handler)) as client:
            dl = AssetDownloader(assets_dir=tmp_path / "assets", client=client)
            with pytest.raises(DaddyKaidoError):
                await dl.download_and_verify(cand, "https://cdn.example.org/broken.mp4")

    asyncio.run(_run())
    assert not (tmp_path / "assets" / "originals" / "pixabay_bad404.mp4").exists()


def test_asset_library_fts_search_cross_project_usage_and_safe_prune(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "lib.sqlite")
    lib = AssetLibrary(db)
    mp4_a = tmp_path / "gold.mp4"
    mp4_b = tmp_path / "stale.mp4"
    _generate_sample_mp4(mp4_a)
    _generate_sample_mp4(mp4_b)

    async def _seed() -> tuple[str, str]:
        async with create_hunt_http_client() as client:
            dl = AssetDownloader(assets_dir=tmp_path / "assets", client=client)
            c1 = Candidate(
                source="pexels", source_id="g1", kind="video", title="Gold Bullion Vault Bars",
                tags=["gold", "bullion", "finance"], author="Aarav Lens",
                license=normalize_license("Pexels License", source="pexels"),
            )
            c2 = Candidate(
                source="nasa", source_id="n2", kind="video", title="Deep Space Nebula",
                tags=["nebula", "cosmos"], author="NASA",
                license=normalize_license("", source="nasa"),
            )
            i1 = await dl.download_and_verify(c1, mp4_a.as_uri())
            i2 = await dl.download_and_verify(c2, mp4_b.as_uri())
            aid1 = lib.register_downloaded_candidate(c1, i1, matched_query="gold bullion", project_id="proj_1", shot_id="shot_001")
            aid2 = lib.register_downloaded_candidate(c2, i2, matched_query="space nebula")
            return aid1, aid2

    aid1, aid2 = asyncio.run(_seed())
    hits = lib.search_candidates("gold wealth bullion", kind="video")
    assert any(h.source_id == "g1" for h in hits)

    recent = lib.recent_project_usage_counts(current_project_id="proj_2")
    assert recent.get("pexels:g1") == 1

    # Mark aid2 as 60 days old and unreferenced -> dry_run prune lists aid2 but keeps aid1 (used in proj_1)
    with db.connection() as conn:
        conn.execute("UPDATE asset_library SET last_used_ts = 1000.0 WHERE asset_id = ?", (aid2,))

    dry = lib.prune(unused_days=30.0, dry_run=True)
    assert dry["pruned_count"] == 1
    assert dry["items"][0]["asset_id"] == aid2
    assert lib.get(aid2) is not None  # dry_run did not delete!

    applied = lib.prune(unused_days=30.0, dry_run=False)
    assert applied["pruned_count"] == 1
    assert lib.get(aid2) is None
    assert lib.get(aid1) is not None


def test_credits_builder_writes_youtube_ready_credits_and_fails_loudly_on_missing_cc_by_author(tmp_path: Path) -> None:
    proj = Project(
        name="Credits Demo",
        assets={
            "a_ccby": Asset(
                id="a_ccby", path=str(tmp_path / "colosseum.jpg"), type="image", status="ready",
                license="cc-by-4.0", license_url="https://creativecommons.org/licenses/by/4.0/",
                author="Marco Rossi", source_name="wikimedia", source_url="https://commons.wikimedia.org/wiki/File:Colosseum.jpg",
                attribution_required=True, sha256="abc123",
            ),
            "a_pexels": Asset(
                id="a_pexels", path=str(tmp_path / "gold.mp4"), type="video", duration=5.0, status="ready",
                license="pexels", license_url="https://www.pexels.com/license/",
                author="Aarav Lens", source_name="pexels", source_url="https://www.pexels.com/video/9101/",
                attribution_required=False, requires_credit_text=True,
            ),
        },
        tracks=[
            Track(
                id="v1", name="Video", kind="video",
                clips=[
                    Clip(id="clip_shot_001", asset_id="a_ccby", start=0.0, duration=2.0, in_point=0.0, out_point=2.0),
                    Clip(id="clip_shot_002", asset_id="a_pexels", start=2.0, duration=2.0, in_point=0.5, out_point=2.5),
                ],
            )
        ],
    )
    out = tmp_path / "credits_out"
    res = build_credits_files(proj, out_dir=out)
    assert res["ok"] is True
    txt = Path(res["credits_txt"]).read_text(encoding="utf-8")
    md = Path(res["credits_md"]).read_text(encoding="utf-8")
    lic_json = json.loads(Path(res["licenses_json"]).read_text(encoding="utf-8"))
    assert "Marco Rossi" in txt and "CC-BY-4.0" in txt
    assert "Aarav Lens" in txt
    assert "| `a_ccby` |" in md
    assert len(lic_json["licenses"]) == 2

    # Mutate CC-BY asset to erase author -> must raise LicenseError loudly!
    proj.assets["a_ccby"].author = "   "
    with pytest.raises(LicenseError):
        build_credits_files(proj, out_dir=tmp_path / "bad_credits")
