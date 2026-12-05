"""Phase 4 asset source adapters and registry builder."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from daddykaido.config import AppConfig
from daddykaido.errors import SourceError
from daddykaido.hunt.http import PoliteHTTPFetcher
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities, build_sources_hub_rows
from daddykaido.hunt.sources.fake import FakeAssetSource, materialize_fake_media
from daddykaido.hunt.sources.internet_archive import InternetArchiveSource
from daddykaido.hunt.sources.nasa import NasaSource
from daddykaido.hunt.sources.openverse import OpenverseSource
from daddykaido.hunt.sources.pexels import PexelsSource
from daddykaido.hunt.sources.pixabay import PixabaySource
from daddykaido.hunt.sources.wikimedia import WikimediaSource
from daddykaido.llm.vault import KeyVault

SOURCE_CLASSES: dict[str, type[AssetSource]] = {
    "pexels": PexelsSource,
    "pixabay": PixabaySource,
    "wikimedia": WikimediaSource,
    "nasa": NasaSource,
    "openverse": OpenverseSource,
    "internet_archive": InternetArchiveSource,
    "fake": FakeAssetSource,
}


def instantiate_source(
    source_id: str,
    fetcher: PoliteHTTPFetcher | None = None,
    policy: LicensePolicy | None = None,
    vault: KeyVault | None = None,
    config: AppConfig | None = None,
    fake_media_dir: Path | None = None,
) -> AssetSource:
    """Instantiate a concrete AssetSource by `source_id` with vault credentials and license policy."""
    sid = source_id.strip().lower()
    if sid.startswith("source_"):
        sid = sid[len("source_") :]
    cls = SOURCE_CLASSES.get(sid)
    if cls is None:
        raise SourceError(
            f"Unknown asset source '{source_id}'.",
            fix_hint=f"Available sources: {', '.join(sorted(SOURCE_CLASSES.keys()))}",
        )
    spec = next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == sid)
    api_key = ""
    if vault is not None and (spec.needs_key or spec.key_env_var):
        keys = vault.get_service_keys(sid, key_env_var=spec.key_env_var)
        api_key = keys[0] if keys else ""

    pol = policy or (LicensePolicy.from_hunt_config(config.hunt) if config else LicensePolicy(preset="strict"))
    credit_pexels = config.hunt.credit_pexels_by_default if config else True
    credit_pixabay = config.hunt.credit_pixabay_by_default if config else False

    kwargs: dict[str, Any] = {
        "fetcher": fetcher,
        "policy": pol,
        "api_key": api_key,
        "credit_pexels": credit_pexels,
        "credit_pixabay": credit_pixabay,
    }
    if sid == "fake":
        return FakeAssetSource(media_dir=fake_media_dir, **kwargs)
    return cls(**kwargs)


__all__ = [
    "AssetSource",
    "BUILTIN_SOURCE_SPECS",
    "FakeAssetSource",
    "InternetArchiveSource",
    "NasaSource",
    "OpenverseSource",
    "PexelsSource",
    "PixabaySource",
    "SOURCE_CLASSES",
    "SourceCapabilities",
    "WikimediaSource",
    "build_sources_hub_rows",
    "instantiate_source",
    "materialize_fake_media",
]
