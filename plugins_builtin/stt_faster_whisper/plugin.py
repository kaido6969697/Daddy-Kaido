"""Built-in STT plugin wrapper for FasterWhisperEngine."""

from __future__ import annotations

from typing import Any

from daddykaido.hear.engines.faster_whisper_engine import FasterWhisperEngine


def create_engine(
    model_name: str = "small",
    models_dir: str = "~/.daddykaido/models",
    **_: Any,
) -> FasterWhisperEngine:
    """Create a lazy FasterWhisperEngine instance."""
    return FasterWhisperEngine(model_name=model_name, models_dir=models_dir)
