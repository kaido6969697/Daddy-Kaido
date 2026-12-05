"""Typed, verified FFmpeg filtergraph builder (`FilterNode`, `StreamRef`, `FilterGraph`) with zero raw concat."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from daddykaido.errors import RenderError
from daddykaido.render.escape import escape_drawtext_text, escape_filter_path, escape_filter_value

StreamKind = Literal["video", "audio"]


@dataclass(frozen=True)
class RawVal:
    """Wrapper for pre-escaped or numeric literal values in `FilterNode` options."""

    text: str


@dataclass(frozen=True)
class PathVal:
    """Wrapper marking an option value as a filesystem path routed through `escape_filter_path`."""

    path: Path | str


@dataclass(frozen=True)
class DrawtextVal:
    """Wrapper marking an option value as `drawtext` display text routed through `escape_drawtext_text`."""

    text: str


@dataclass(frozen=True)
class StreamRef:
    """Typed handle to a labeled FFmpeg stream pad (`[0:v]`, `[1:a]`, `[v0]`, etc.)."""

    label: str
    kind: StreamKind = "video"

    def bracketed(self) -> str:
        return f"[{self.label}]"


@dataclass
class FilterNode:
    """Single FFmpeg filter step (`[in0][in1]name=k1=v1:k2=v2[out0]`)."""

    name: str
    inputs: list[StreamRef]
    outputs: list[StreamRef]
    options: dict[str, Any] = field(default_factory=dict)
    positional: list[Any] = field(default_factory=list)

    def _serialize_val(self, val: Any) -> str:
        if isinstance(val, RawVal):
            return val.text
        if isinstance(val, PathVal):
            return escape_filter_path(val.path)
        if isinstance(val, DrawtextVal):
            return escape_drawtext_text(val.text)
        if isinstance(val, bool):
            return "1" if val else "0"
        if isinstance(val, int):
            return str(val)
        if isinstance(val, float):
            return f"{val:.6f}".rstrip("0").rstrip(".") if val != int(val) else str(int(val))
        if isinstance(val, Path):
            return escape_filter_path(val)
        return escape_filter_value(str(val))

    def serialize(self) -> str:
        in_str = "".join(ref.bracketed() for ref in self.inputs)
        out_str = "".join(ref.bracketed() for ref in self.outputs)
        parts: list[str] = [self._serialize_val(p) for p in self.positional if p is not None]
        for key, val in self.options.items():
            if val is None:
                continue
            parts.append(f"{key}={self._serialize_val(val)}")
        body = f"{self.name}=" + ":".join(parts) if parts else self.name
        return f"{in_str}{body}{out_str}"


class FilterGraph:
    """Builder for `-filter_complex` graphs that validates stream existence and forbids dangling pads."""

    def __init__(self) -> None:
        self._nodes: list[FilterNode] = []
        self._external_inputs: dict[str, StreamRef] = {}
        self._produced: dict[str, StreamRef] = {}
        self._consumed: set[str] = set()
        self._final_outputs: list[StreamRef] = []
        self._counter: int = 0

    def input_video(self, index: int, stream_spec: str = "v") -> StreamRef:
        """Register an external FFmpeg `-i` video input pad (`[0:v]`)."""
        lbl = f"{index}:{stream_spec}"
        ref = StreamRef(label=lbl, kind="video")
        self._external_inputs[lbl] = ref
        return ref

    def input_audio(self, index: int, stream_spec: str = "a") -> StreamRef:
        """Register an external FFmpeg `-i` audio input pad (`[0:a]`)."""
        lbl = f"{index}:{stream_spec}"
        ref = StreamRef(label=lbl, kind="audio")
        self._external_inputs[lbl] = ref
        return ref

    def _next_label(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def add_source(
        self,
        name: str,
        kind: StreamKind = "video",
        out_label: str | None = None,
        positional: list[Any] | None = None,
        **options: Any,
    ) -> StreamRef:
        """Append a source filter with zero inputs (`color`, `anullsrc`, `sine`) and return its output pad."""
        lbl = out_label or self._next_label("v" if kind == "video" else "a")
        if lbl in self._produced or lbl in self._external_inputs:
            raise RenderError(f"Duplicate filtergraph stream label '{lbl}'.")
        out_ref = StreamRef(label=lbl, kind=kind)
        node = FilterNode(name=name, inputs=[], outputs=[out_ref], options=dict(options), positional=list(positional or []))
        self._nodes.append(node)
        self._produced[lbl] = out_ref
        return out_ref

    def add(
        self,
        name: str,
        in_streams: StreamRef | list[StreamRef],
        kind: StreamKind | None = None,
        out_label: str | None = None,
        positional: list[Any] | None = None,
        **options: Any,
    ) -> StreamRef:
        """Add a single-output filter step, automatically allocating a unique output pad label."""
        in_list = [in_streams] if isinstance(in_streams, StreamRef) else list(in_streams)
        if not in_list:
            raise RenderError(f"Filter '{name}' requires at least one input StreamRef (use add_source for sources).")
        for ref in in_list:
            self._require_available(ref, consumer=name)
            self._consumed.add(ref.label)
        out_kind: StreamKind = kind or in_list[0].kind
        lbl = out_label or self._next_label("v" if out_kind == "video" else "a")
        if lbl in self._produced or lbl in self._external_inputs:
            raise RenderError(f"Duplicate filtergraph output label '{lbl}'.")
        out_ref = StreamRef(label=lbl, kind=out_kind)
        node = FilterNode(name=name, inputs=in_list, outputs=[out_ref], options=dict(options), positional=list(positional or []))
        self._nodes.append(node)
        self._produced[lbl] = out_ref
        return out_ref

    def split(self, stream: StreamRef, count: int = 2) -> list[StreamRef]:
        """Split a video (`split`) or audio (`asplit`) pad into `count` independent pads."""
        if count < 2:
            return [stream]
        self._require_available(stream, consumer="split")
        self._consumed.add(stream.label)
        fname = "split" if stream.kind == "video" else "asplit"
        prefix = "v" if stream.kind == "video" else "a"
        outs = [StreamRef(label=self._next_label(prefix), kind=stream.kind) for _ in range(count)]
        for o in outs:
            self._produced[o.label] = o
        self._nodes.append(FilterNode(name=fname, inputs=[stream], outputs=outs, positional=[count]))
        return outs

    def mark_output(self, *streams: StreamRef) -> None:
        """Designate final mapped output stream(s) (`-map [vout]`)."""
        for s in streams:
            self._require_available(s, consumer="output")
            self._final_outputs.append(s)

    def _require_available(self, ref: StreamRef, consumer: str) -> None:
        lbl = ref.label
        known = (lbl in self._external_inputs) or (lbl in self._produced)
        if not known:
            raise RenderError(f"Filter '{consumer}' references unknown stream pad '[{lbl}]'.")
        if lbl in self._consumed and lbl not in self._external_inputs:
            raise RenderError(
                f"Stream pad '[{lbl}]' consumed more than once (by '{consumer}'); call graph.split() first."
            )

    def validate(self) -> None:
        """Verify graph non-emptiness, mapped outputs, and zero unconsumed internal pads."""
        if not self._nodes:
            raise RenderError("FilterGraph has no filter nodes.")
        if not self._final_outputs:
            raise RenderError("FilterGraph has no marked final outputs (call graph.mark_output(...) first).")
        final_labels = {s.label for s in self._final_outputs}
        dangling = [
            lbl for lbl in self._produced if lbl not in self._consumed and lbl not in final_labels
        ]
        if dangling:
            raise RenderError(f"FilterGraph has dangling unconsumed output pad(s): {dangling}")

    def compile(self) -> str:
        """Validate and serialize into a deterministic `-filter_complex` string."""
        self.validate()
        return ";".join(node.serialize() for node in self._nodes)

    def map_args(self) -> list[str]:
        """Return `['-map', '[vout]', ...]` CLI arguments matching `mark_output` order."""
        self.validate()
        args: list[str] = []
        for s in self._final_outputs:
            args.extend(["-map", s.bracketed()])
        return args
