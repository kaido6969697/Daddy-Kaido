"""Phase 5 timeline assembly package (transitions, concat, overlays, polish)."""

from __future__ import annotations

from daddykaido.render.assemble.concat import concat_video_segments, write_concat_manifest
from daddykaido.render.assemble.overlays import append_overlays_to_graph, plan_overlays
from daddykaido.render.assemble.polish import apply_polish_pass
from daddykaido.render.assemble.transitions import expand_segments_with_transitions, plan_transitions, resolve_xfade_name

__all__ = [
    "append_overlays_to_graph",
    "apply_polish_pass",
    "concat_video_segments",
    "expand_segments_with_transitions",
    "plan_overlays",
    "plan_transitions",
    "resolve_xfade_name",
    "write_concat_manifest",
]
