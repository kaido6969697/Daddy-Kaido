"""Built-in STT plugin wrapper for WhisperCppEngine."""

from __future__ import annotations

from typing import Any

from daddykaido.hear.engines.whisper_cpp_engine import WhisperCppEngine


def create_engine(
    model_name: str = "small",
    models_dir: str = "~/.daddykaido/models",
    whisper_cpp_bin: str = "whisper-cli",
    **_: Any,
) -> WhisperCppEngine:
    """Create a lazy WhisperCppEngine instance."""
    return WhisperCppEngine(binary_name=whisper_cpp_bin, models_dir=models_dir, model_name=model_name)
