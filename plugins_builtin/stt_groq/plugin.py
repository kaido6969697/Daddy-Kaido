"""Built-in STT plugin wrapper for GroqSTTEngine."""

from __future__ import annotations

from typing import Any

from daddykaido.hear.engines.groq_engine import GroqSTTEngine


def create_engine(
    model_name: str = "whisper-large-v3-turbo",
    privacy_mode: bool = False,
    vault: Any = None,
    provider_registry: Any = None,
    notice_cb: Any = None,
    **_: Any,
) -> GroqSTTEngine:
    """Create a GroqSTTEngine wired to the Phase-1 KeyVault, ProviderRegistry, and privacy guard."""
    return GroqSTTEngine(
        vault=vault,
        registry=provider_registry,
        privacy_mode=bool(privacy_mode),
        model_name=model_name,
        notice_cb=notice_cb,
    )
