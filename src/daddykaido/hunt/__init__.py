"""Phase 4 'Hunter' (Asset Hunter) — Free stock/public-domain search, license policy, ranking, download, library & credits."""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.license import normalize_license, strip_html
from daddykaido.hunt.models import (
    Candidate,
    CandidateScoreBreakdown,
    HuntAttemptLog,
    HuntConfig,
    HuntResult,
    License,
    RankingWeights,
    Rendition,
    ScoredCandidate,
    SourceLimitSettings,
)
from daddykaido.hunt.policy import LicensePolicy, PolicyDecision

_LAZY_SUBMODULES: dict[str, str] = {
    "AssetDownloader": "daddykaido.hunt.download",
    "DownloadedAssetInfo": "daddykaido.hunt.download",
    "compute_file_sha256": "daddykaido.hunt.download",
    "AssetLibrary": "daddykaido.hunt.library",
    "make_library_asset_id": "daddykaido.hunt.library",
    "row_to_candidate": "daddykaido.hunt.library",
    "HuntOrchestrator": "daddykaido.hunt.hunter",
    "run_hunt_pipeline": "daddykaido.hunt.hunter",
    "HuntRunReport": "daddykaido.hunt.ladder",
    "HuntStateStore": "daddykaido.hunt.state",
    "PoliteHTTPFetcher": "daddykaido.hunt.http",
    "build_user_agent": "daddykaido.hunt.http",
    "create_hunt_http_client": "daddykaido.hunt.http",
    "SourceHTTPCache": "daddykaido.hunt.httpcache",
    "normalize_request_key": "daddykaido.hunt.httpcache",
    "SourceRateLimiter": "daddykaido.hunt.ratelimit",
    "ResolveAssetCommand": "daddykaido.hunt.apply",
    "SwapAssetCommand": "daddykaido.hunt.apply",
    "pick_best_video_segment": "daddykaido.hunt.apply",
    "build_credits_files": "daddykaido.hunt.credits",
    "collect_project_license_entries": "daddykaido.hunt.credits",
    "format_credits_markdown": "daddykaido.hunt.credits",
    "format_credits_txt": "daddykaido.hunt.credits",
}


def __getattr__(name: str) -> Any:
    """Lazily load runtime hunter submodules so importing `daddykaido.hunt.models` stays zero-cycle."""
    mod_path = _LAZY_SUBMODULES.get(name)
    if mod_path is not None:
        import importlib

        mod = importlib.import_module(mod_path)
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "Candidate",
    "CandidateScoreBreakdown",
    "HuntAttemptLog",
    "HuntConfig",
    "HuntResult",
    "License",
    "LicensePolicy",
    "PolicyDecision",
    "RankingWeights",
    "Rendition",
    "ScoredCandidate",
    "SourceLimitSettings",
    "normalize_license",
    "strip_html",
    *_LAZY_SUBMODULES.keys(),
]
