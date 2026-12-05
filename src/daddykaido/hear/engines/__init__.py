"""STT Engine factory and built-in engine exports."""

from __future__ import annotations

from typing import Any

from daddykaido.config import AppConfig
from daddykaido.errors import MediaError
from daddykaido.hear.engines.base import (
    EngineCapabilities,
    ProgressCallback,
    RawSegment,
    RawTranscript,
    RawWord,
    STTEngine,
)
from daddykaido.hear.engines.fake_engine import FakeSTTEngine
from daddykaido.hear.engines.faster_whisper_engine import FasterWhisperEngine
from daddykaido.hear.engines.groq_engine import GroqSTTEngine
from daddykaido.hear.engines.whisper_cpp_engine import WhisperCppEngine
from daddykaido.llm.registry import ProviderRegistry
from daddykaido.llm.vault import KeyVault
from daddykaido.plugins.registry import PluginRegistry


def build_engine_by_name(
    name: str,
    config: AppConfig,
    model_name: str | None = None,
    vault: KeyVault | None = None,
    provider_registry: ProviderRegistry | None = None,
    plugin_registry: PluginRegistry | None = None,
    **kwargs: Any,
) -> STTEngine:
    """Instantiate an STTEngine via discovered 'stt' plugins first, falling back to direct class lookup."""
    chosen_model = model_name or config.hear.default_model
    plugin_key = name if name.startswith("stt_") else f"stt_{name}"

    if plugin_registry is not None:
        rec = plugin_registry.get(plugin_key) or plugin_registry.get(name)
        if rec is not None and rec.enabled:
            return rec.invoke(
                model_name=chosen_model,
                models_dir=str(config.hear.models_dir),
                privacy_mode=config.baddy.privacy_mode,
                whisper_cpp_bin=config.hear.whisper_cpp_bin,
                vault=vault,
                provider_registry=provider_registry,
                **kwargs,
            )

    clean = name.removeprefix("stt_")
    if clean == "faster_whisper":
        return FasterWhisperEngine(model_name=chosen_model, models_dir=config.hear.models_dir)
    if clean == "whisper_cpp":
        return WhisperCppEngine(
            binary_name=config.hear.whisper_cpp_bin,
            models_dir=config.hear.models_dir,
            model_name=chosen_model,
        )
    if clean == "groq":
        return GroqSTTEngine(
            vault=vault,
            registry=provider_registry,
            privacy_mode=config.baddy.privacy_mode,
            model_name=chosen_model,
            notice_cb=kwargs.get("notice_cb"),
        )
    if clean == "fake":
        return FakeSTTEngine(**kwargs)

    raise MediaError(
        f"Unknown STT engine '{name}'.",
        fix_hint="Choose one of: faster_whisper, whisper_cpp, groq, fake.",
    )


def resolve_stt_engine(
    requested: str | None,
    config: AppConfig,
    model_name: str | None = None,
    vault: KeyVault | None = None,
    provider_registry: ProviderRegistry | None = None,
    plugin_registry: PluginRegistry | None = None,
    allow_fallback: bool = True,
    **kwargs: Any,
) -> STTEngine:
    """Select requested STT engine or walk config.hear.fallback_order until an available engine is found."""
    primary = requested or config.hear.default_engine
    chain = [primary]
    if allow_fallback and requested is None:
        for fb in config.hear.fallback_order:
            if fb not in chain and fb != "fake":
                chain.append(fb)

    hints: list[str] = []
    for candidate in chain:
        eng = build_engine_by_name(
            candidate,
            config=config,
            model_name=model_name,
            vault=vault,
            provider_registry=provider_registry,
            plugin_registry=plugin_registry,
            **kwargs,
        )
        ok, hint = eng.is_available()
        if ok:
            return eng
        hints.append(f"{candidate}: {hint}")

    raise MediaError(
        f"No speech-to-text engine is ready ({'; '.join(hints)}).",
        fix_hint=hints[0] if hints else "Run 'daddykaido hear doctor' or 'daddykaido models download small'.",
    )


__all__ = [
    "EngineCapabilities",
    "FakeSTTEngine",
    "FasterWhisperEngine",
    "GroqSTTEngine",
    "ProgressCallback",
    "RawSegment",
    "RawTranscript",
    "RawWord",
    "STTEngine",
    "WhisperCppEngine",
    "build_engine_by_name",
    "resolve_stt_engine",
]
