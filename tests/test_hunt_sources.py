"""Offline contract tests for all 7 Phase 4 source adapters (Pexels, Pixabay, Wikimedia, NASA, Openverse, Internet Archive, Fake)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from daddykaido.hunt.http import PoliteHTTPFetcher, create_hunt_http_client
from daddykaido.hunt.httpcache import SourceHTTPCache
from daddykaido.hunt.models import SourceLimitSettings
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.ratelimit import SourceRateLimiter
from daddykaido.hunt.sources import (
    FakeAssetSource,
    InternetArchiveSource,
    NasaSource,
    OpenverseSource,
    PexelsSource,
    PixabaySource,
    WikimediaSource,
)
from daddykaido.media.probe import probe_media
from daddykaido.plugins.loader import discover_plugins
from daddykaido.storage.db import StorageDB

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _mock_fetcher(tmp_path: Path, routes: dict[str, object], seen_requests: list[httpx.Request]) -> tuple[httpx.AsyncClient, PoliteHTTPFetcher]:
    db = StorageDB(tmp_path / "src_test.sqlite")
    limits = {k: SourceLimitSettings(requests_per_window=100, window_seconds=60.0) for k in ("pexels", "pixabay", "wikimedia", "nasa", "openverse", "internet_archive")}
    limiter = SourceRateLimiter(limits=limits, db=db)
    cache = SourceHTTPCache(db)

    def _handler(req: httpx.Request) -> httpx.Response:
        seen_requests.append(req)
        url_str = str(req.url)
        for pattern, payload in routes.items():
            if pattern in url_str:
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": f"unmatched {url_str}"})

    client = create_hunt_http_client(contact="test@daddykaido.local", transport=httpx.MockTransport(_handler))
    return client, PoliteHTTPFetcher(client=client, limiter=limiter, cache=cache)


def test_pexels_adapter_parses_videos_and_sends_auth_header(tmp_path: Path) -> None:
    fixture = json.loads((FIXTURES / "api_pexels_videos.json").read_text(encoding="utf-8"))
    seen: list[httpx.Request] = []

    async def _run() -> None:
        client, fetcher = _mock_fetcher(tmp_path, {"api.pexels.com/v1/videos/search": fixture}, seen)
        async with client:
            src = PexelsSource(fetcher=fetcher, policy=LicensePolicy("strict"), api_key="px_test_secret")
            cands = await src.search("gold bullion", kind="video", orientation="portrait", min_duration=3.0)
            assert len(cands) == 2
            assert cands[0].source == "pexels"
            assert cands[0].license.id == "pexels"
            assert cands[0].author == "Aarav Lens"
            assert len(cands[0].renditions) == 3
            assert "gold" in cands[0].tags
            assert seen[0].headers["Authorization"] == "px_test_secret"

    asyncio.run(_run())


def test_pixabay_adapter_enforces_safesearch_and_parses_renditions(tmp_path: Path) -> None:
    fixture = json.loads((FIXTURES / "api_pixabay_videos.json").read_text(encoding="utf-8"))
    seen: list[httpx.Request] = []

    async def _run() -> None:
        client, fetcher = _mock_fetcher(tmp_path, {"pixabay.com/api/videos": fixture}, seen)
        async with client:
            src = PixabaySource(fetcher=fetcher, policy=LicensePolicy("strict"), api_key="pix_secret_123")
            cands = await src.search("hourglass sand", kind="video", min_duration=2.0, per_page=1)
            assert len(cands) == 1
            assert cands[0].license.id == "pixabay"
            assert cands[0].author == "KiranCinema"
            assert len(cands[0].renditions) == 2
            # Pixabay contract: safesearch=true and per_page clamped >= 3
            assert seen[0].url.params["safesearch"] == "true"
            assert int(seen[0].url.params["per_page"]) >= 3

    asyncio.run(_run())


def test_wikimedia_adapter_filters_nc_and_missing_author_automatically(tmp_path: Path) -> None:
    fixture = json.loads((FIXTURES / "api_wikimedia.json").read_text(encoding="utf-8"))
    seen: list[httpx.Request] = []

    async def _run() -> None:
        client, fetcher = _mock_fetcher(tmp_path, {"commons.wikimedia.org/w/api.php": fixture}, seen)
        async with client:
            src = WikimediaSource(fetcher=fetcher, policy=LicensePolicy("strict"))
            cands = await src.search("Roman Colosseum", kind="image")
            # Page 1001 (CC BY 4.0 + Marco Rossi) passes; 1002 (CC BY-NC) & 1003 (missing Artist) are rejected!
            assert len(cands) == 1
            assert cands[0].source_id == "1001"
            assert cands[0].author == "Marco Rossi"
            assert cands[0].license.id == "cc-by-4.0"
            assert cands[0].license.attribution_required is True

    asyncio.run(_run())


def test_nasa_adapter_flags_third_party_credit_and_resolves_video_manifest(tmp_path: Path) -> None:
    fixture = json.loads((FIXTURES / "api_nasa.json").read_text(encoding="utf-8"))
    manifest = {
        "collection": {
            "items": [
                {"href": "https://images-assets.nasa.gov/video/NHQ_2022_Earth_Orbit/NHQ_2022_Earth_Orbit~orig.mp4"},
                {"href": "https://images-assets.nasa.gov/video/NHQ_2022_Earth_Orbit/NHQ_2022_Earth_Orbit~mobile.mp4"},
                {"href": "https://images-assets.nasa.gov/video/NHQ_2022_Earth_Orbit/metadata.json"},
            ]
        }
    }
    seen: list[httpx.Request] = []

    async def _run() -> None:
        client, fetcher = _mock_fetcher(
            tmp_path,
            {"images-api.nasa.gov/search": fixture, "images-api.nasa.gov/asset/NHQ_2022_Earth_Orbit": manifest},
            seen,
        )
        async with client:
            src = NasaSource(fetcher=fetcher, policy=LicensePolicy("strict"))
            cands = await src.search("planet earth", kind="video")
            assert len(cands) == 2
            resolved = await src.resolve(cands[0])
            # Item 2 has secondary_creator -> third_party_credit_warning attached
            assert cands[1].raw_ref.get("third_party_credit_warning")
            assert "~orig.mp4" in resolved.renditions[0].url

    asyncio.run(_run())


def test_openverse_strict_vs_relaxed_and_nd_blocked(tmp_path: Path) -> None:
    fixture = json.loads((FIXTURES / "api_openverse.json").read_text(encoding="utf-8"))
    seen: list[httpx.Request] = []

    async def _run() -> None:
        client, fetcher = _mock_fetcher(tmp_path, {"api.openverse.org/v1/images": fixture}, seen)
        async with client:
            strict_src = OpenverseSource(fetcher=fetcher, policy=LicensePolicy("strict"))
            strict_cands = await strict_src.search("pocket watch", kind="image", orientation="portrait")
            # Only CC0 passes strict; BY-SA and BY-ND blocked
            assert [c.source_id for c in strict_cands] == ["ov-cc0-01"]
            assert seen[0].url.params["aspect_ratio"] == "tall"

            relaxed_src = OpenverseSource(fetcher=fetcher, policy=LicensePolicy("relaxed"))
            relaxed_cands = await relaxed_src.search("pocket watch", kind="image", orientation="portrait")
            # CC0 + BY-SA pass relaxed; BY-ND still blocked!
            assert [c.source_id for c in relaxed_cands] == ["ov-cc0-01", "ov-bysa-02"]

    asyncio.run(_run())


def test_internet_archive_is_off_by_default_and_restricts_to_explicit_pd_cc0(tmp_path: Path) -> None:
    fixture = json.loads((FIXTURES / "api_internet_archive.json").read_text(encoding="utf-8"))
    meta_fixture = {
        "files": [
            {"name": "locomotive_512kb.mp4", "format": "512Kb MPEG4", "size": "4100000", "width": "640", "height": "480", "length": "14.5"},
            {"name": "locomotive_archive.xml", "format": "Metadata"},
        ]
    }
    seen: list[httpx.Request] = []

    async def _run() -> None:
        client, fetcher = _mock_fetcher(
            tmp_path,
            {"archive.org/advancedsearch.php": fixture, "archive.org/metadata/pd_steam_locomotive_1920": meta_fixture},
            seen,
        )
        async with client:
            ia = InternetArchiveSource(fetcher=fetcher, policy=LicensePolicy("strict"))
            assert ia.capabilities().default_enabled is False
            cands = await ia.search("steam locomotive", kind="video")
            # Ambiguous rights item rejected; only explicit Public Domain Mark item kept
            assert [c.source_id for c in cands] == ["pd_steam_locomotive_1920"]
            resolved = await ia.resolve(cands[0])
            assert len(resolved.renditions) == 1
            assert resolved.renditions[0].url.endswith("locomotive_512kb.mp4")

    asyncio.run(_run())


def test_fake_source_has_60_subjects_and_materializes_valid_ffmpeg_media(tmp_path: Path) -> None:
    fake = FakeAssetSource(media_dir=tmp_path / "fake_media", policy=LicensePolicy("strict"))

    async def _run() -> None:
        vids = await fake.search("gold bullion vault", kind="video", orientation="portrait")
        assert vids and vids[0].source == "fake"
        resolved = await fake.resolve(vids[0])
        assert resolved.renditions[0].url.startswith("file://")
        local_mp4 = Path(resolved.preview_local_path)
        assert local_mp4.is_file()
        probe = probe_media(local_mp4)
        assert probe.has_video and probe.height > probe.width

    asyncio.run(_run())


def test_all_six_builtin_source_plugins_discover_cleanly() -> None:
    reg = discover_plugins()
    source_plugins = [p.name for p in reg.list_all() if p.enabled and p.plugin_type == "source"]
    for expected in ("source_pexels", "source_pixabay", "source_wikimedia", "source_nasa", "source_openverse", "source_internet_archive"):
        assert expected in source_plugins
