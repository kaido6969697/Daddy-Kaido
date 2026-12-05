"""Phase 5 'Haath' (Render Engine): segment-based FFmpeg pipeline, captions, procedural/ducked audio, mastering & QC."""

from __future__ import annotations

from typing import Any

__all__ = [
    "ExportPreset",
    "FFmpegCapabilities",
    "FilterGraph",
    "Keyframe",
    "RenderConfig",
    "RenderEngineOutput",
    "RenderPlan",
    "RenderReport",
    "SegmentCache",
    "build_render_plan",
    "detect_render_capabilities",
    "render_project_to_mp4",
    "run_qc_gates",
]


def __getattr__(name: str) -> Any:
    """Lazily resolve Phase 5 public exports to avoid import cycles."""
    if name == "RenderConfig":
        from daddykaido.render.config_models import RenderConfig

        return RenderConfig
    if name in ("FFmpegCapabilities", "detect_render_capabilities"):
        from daddykaido.render import caps

        return getattr(caps, name)
    if name == "FilterGraph":
        from daddykaido.render.filtergraph import FilterGraph

        return FilterGraph
    if name == "Keyframe":
        from daddykaido.render.expr import Keyframe

        return Keyframe
    if name == "ExportPreset":
        from daddykaido.render.presets import ExportPreset

        return ExportPreset
    if name == "SegmentCache":
        from daddykaido.render.cache import SegmentCache

        return SegmentCache
    if name in ("RenderPlan", "build_render_plan"):
        from daddykaido.render import plan

        return getattr(plan, name)
    if name in ("RenderEngineOutput", "render_project_to_mp4"):
        from daddykaido.render import engine

        return getattr(engine, name)
    if name in ("RenderReport", "run_qc_gates"):
        from daddykaido.render import qc

        return getattr(qc, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
