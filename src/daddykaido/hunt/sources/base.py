"""Base protocol, capabilities metadata, and SourceCatalog for Phase 4 'source' plugins."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.config import AppConfig
from daddykaido.errors import SourceError
from daddykaido.hunt.http import PoliteHTTPFetcher
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, SourceLimitSettings, default_source_limits
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.llm.vault import KeyVault
from daddykaido.storage.db import StorageDB


class SourceCapabilities(BaseModel):
    """Declared capabilities, terms, and signup metadata of a media source plugin."""

    source_id: str
    display_name: str
    kinds: list[MediaKind] = Field(default_factory=lambda: ["video", "image"])
    needs_key: bool = False
    key_env_var: str = ""
    signup_url: str = ""
    docs_url: str = ""
    supports_orientation: bool = True
    max_per_page: int = 20
    default_enabled: bool = True
    rate_limit_note: str = ""


BUILTIN_SOURCE_SPECS: list[SourceCapabilities] = [
    SourceCapabilities(
        source_id="pexels",
        display_name="Pexels (Videos & Photos)",
        kinds=["video", "image"],
        needs_key=True,
        key_env_var="PEXELS_API_KEY",
        signup_url="https://www.pexels.com/api/",
        docs_url="https://www.pexels.com/api/documentation/",
        supports_orientation=True,
        max_per_page=40,
        default_enabled=True,
        rate_limit_note="200 req/hr, 20,000 req/month",
    ),
    SourceCapabilities(
        source_id="pixabay",
        display_name="Pixabay (Videos & Photos)",
        kinds=["video", "image"],
        needs_key=True,
        key_env_var="PIXABAY_API_KEY",
        signup_url="https://pixabay.com/api/docs/",
        docs_url="https://pixabay.com/api/docs/",
        supports_orientation=True,
        max_per_page=50,
        default_enabled=True,
        rate_limit_note="100 req/60s, >=24h cache required",
    ),
    SourceCapabilities(
        source_id="wikimedia",
        display_name="Wikimedia Commons",
        kinds=["image", "video"],
        needs_key=False,
        signup_url="https://commons.wikimedia.org/wiki/Commons:API",
        docs_url="https://www.mediawiki.org/wiki/API:Imageinfo",
        supports_orientation=False,
        max_per_page=25,
        default_enabled=True,
        rate_limit_note="Polite User-Agent (~30 req/min)",
    ),
    SourceCapabilities(
        source_id="nasa",
        display_name="NASA Image and Video Library",
        kinds=["image", "video"],
        needs_key=False,
        key_env_var="NASA_API_KEY",
        signup_url="https://api.nasa.gov/",
        docs_url="https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf",
        supports_orientation=False,
        max_per_page=25,
        default_enabled=True,
        rate_limit_note="Public domain (warn on 3rd-party credit)",
    ),
    SourceCapabilities(
        source_id="openverse",
        display_name="Openverse (CC & Public Domain Images)",
        kinds=["image"],
        needs_key=False,
        key_env_var="OPENVERSE_API_KEY",
        signup_url="https://api.openverse.org/v1/",
        docs_url="https://api.openverse.org/v1/#tag/images",
        supports_orientation=True,
        max_per_page=20,
        default_enabled=True,
        rate_limit_note="Anonymous ~30 req/min, CC policy filtered",
    ),
    SourceCapabilities(
        source_id="internet_archive",
        display_name="Internet Archive (PD/CC0 Only)",
        kinds=["video", "image"],
        needs_key=False,
        signup_url="https://archive.org/developers/",
        docs_url="https://archive.org/developers/metadata-schema/",
        supports_orientation=False,
        max_per_page=15,
        default_enabled=False,
        rate_limit_note="OFF by default; explicit PD/CC0 only",
    ),
    SourceCapabilities(
        source_id="fake",
        display_name="Offline Synthetic Lavfi Source",
        kinds=["video", "image"],
        needs_key=False,
        signup_url="local://ffmpeg-lavfi",
        docs_url="local://daddykaido-fake-source",
        supports_orientation=True,
        max_per_page=60,
        default_enabled=False,
        rate_limit_note="Deterministic 60-item offline test catalog",
    ),
]


class AssetSource(ABC):
    """Abstract base class implemented by all visual (and Phase 5 audio) source plugins."""

    def __init__(
        self,
        fetcher: PoliteHTTPFetcher | None = None,
        policy: LicensePolicy | None = None,
        api_key: str = "",
        credit_pexels: bool = True,
        credit_pixabay: bool = False,
    ) -> None:
        self.fetcher = fetcher
        self.policy = policy or LicensePolicy(preset="strict")
        self.api_key = api_key.strip()
        self.credit_pexels = credit_pexels
        self.credit_pixabay = credit_pixabay

    @abstractmethod
    def capabilities(self) -> SourceCapabilities:
        """Return static capabilities and rate-limit metadata of this source."""

    @abstractmethod
    async def search(
        self,
        query: str,
        kind: MediaKind = "video",
        orientation: OrientationKind | None = None,
        min_duration: float = 0.0,
        min_size: tuple[int, int] = (0, 0),
        per_page: int = 10,
    ) -> list[Candidate]:
        """Search the source and return ONLY candidates whose licenses pass `self.policy`."""

    async def resolve(self, candidate: Candidate) -> Candidate:
        """Fetch final downloadable rendition URLs when a source requires a second manifest call (e.g. NASA, Archive)."""
        return candidate

    def require_fetcher(self) -> PoliteHTTPFetcher:
        if self.fetcher is None:
            raise SourceError(f"HTTP fetcher not initialized for source '{self.capabilities().source_id}'.")
        return self.fetcher

    def require_api_key(self) -> str:
        caps = self.capabilities()
        if not self.api_key:
            raise SourceError(
                f"Missing API key for '{caps.source_id}' ({caps.display_name}).",
                fix_hint=(
                    f"Get a free API key at {caps.signup_url} and add it via "
                    f"'daddykaido sources keys add {caps.source_id}' or export {caps.key_env_var}."
                ),
            )
        return self.api_key

    def filter_by_policy(self, raw_candidates: list[Candidate]) -> list[Candidate]:
        """Keep only candidates permitted by `self.policy`, preserving policy warnings in `raw_ref`."""
        kept: list[Candidate] = []
        for cand in raw_candidates:
            dec = self.policy.decide(cand)
            if dec.allowed:
                if dec.warning:
                    cand.raw_ref["policy_warning"] = dec.warning
                kept.append(cand)
        return kept


def build_sources_hub_rows(config: AppConfig, vault: KeyVault, db: StorageDB | None = None) -> list[dict[str, Any]]:
    """Build status/quota rows for the Providers Hub 'Asset Sources' tab and `daddykaido sources list`."""
    defaults = default_source_limits()
    quotas: dict[str, dict[str, Any]] = {}
    if db is not None:
        with db.connection() as conn:
            for r in conn.execute("SELECT * FROM source_quotas").fetchall():
                quotas[str(r["source"])] = dict(r)

    rows: list[dict[str, Any]] = []
    for spec in BUILTIN_SOURCE_SPECS:
        src_cfg: SourceLimitSettings = config.hunt.sources.get(spec.source_id) or defaults.get(spec.source_id) or SourceLimitSettings(enabled=spec.default_enabled)
        masked = vault.get_masked_service_keys(spec.source_id, key_env_var=spec.key_env_var) if (spec.needs_key or spec.key_env_var) else []
        if not src_cfg.enabled:
            status = "disabled"
        elif spec.needs_key and not masked:
            status = "no key"
        else:
            status = "ready"

        q_row = quotas.get(spec.source_id) or {}
        q_rem = q_row.get("monthly_remaining") if q_row.get("monthly_remaining") is not None else src_cfg.monthly_quota
        rows.append(
            {
                "id": spec.source_id,
                "name": spec.display_name,
                "kinds": spec.kinds,
                "needs_key": spec.needs_key,
                "keys_masked": masked,
                "enabled": src_cfg.enabled,
                "status": status,
                "quota_remaining": q_rem,
                "rate_limit_note": spec.rate_limit_note,
                "signup_url": spec.signup_url,
            }
        )
    return rows
