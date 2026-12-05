"""Keyframe animation & easing curve compiler generating both FFmpeg `libavutil/eval` strings and Python evaluators."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from daddykaido.errors import RenderError

EasingName = Literal[
    "linear",
    "ease_in",
    "ease_out",
    "ease_in_out",
    "ease_in_cubic",
    "ease_out_cubic",
    "ease_in_out_cubic",
    "ease_in_expo",
    "ease_out_expo",
    "ease_in_out_expo",
    "ease_in_back",
    "ease_out_back",
    "ease_in_out_back",
]

_BACK_C1 = 1.70158
_BACK_C2 = _BACK_C1 * 1.525
_BACK_C3 = _BACK_C1 + 1.0


@dataclass(frozen=True)
class Keyframe:
    """Single scalar keyframe at `time` (seconds) with outgoing easing to the next keyframe."""

    time: float
    value: float
    easing: EasingName = "linear"


def _fmt(num: float) -> str:
    txt = f"{num:.6f}".rstrip("0").rstrip(".")
    return "0" if txt in ("", "-0") else txt


def eval_easing_python(easing: EasingName, u: float) -> float:
    """Evaluate normalized progress `u in [0, 1]` using the exact formula compiled into FFmpeg."""
    x = max(0.0, min(1.0, float(u)))
    if easing == "linear":
        return x
    if easing in ("ease_in", "ease_in_cubic"):
        return x * x * x
    if easing in ("ease_out", "ease_out_cubic"):
        inv = 1.0 - x
        return 1.0 - inv * inv * inv
    if easing in ("ease_in_out", "ease_in_out_cubic"):
        if x < 0.5:
            return 4.0 * x * x * x
        p = -2.0 * x + 2.0
        return 1.0 - (p * p * p) / 2.0
    if easing == "ease_in_expo":
        return 0.0 if x <= 0.0 else math.pow(2.0, 10.0 * x - 10.0)
    if easing == "ease_out_expo":
        return 1.0 if x >= 1.0 else 1.0 - math.pow(2.0, -10.0 * x)
    if easing == "ease_in_out_expo":
        if x <= 0.0:
            return 0.0
        if x >= 1.0:
            return 1.0
        if x < 0.5:
            return math.pow(2.0, 20.0 * x - 10.0) / 2.0
        return (2.0 - math.pow(2.0, -20.0 * x + 10.0)) / 2.0
    if easing == "ease_in_back":
        return _BACK_C3 * x * x * x - _BACK_C1 * x * x
    if easing == "ease_out_back":
        xm1 = x - 1.0
        return 1.0 + _BACK_C3 * xm1 * xm1 * xm1 + _BACK_C1 * xm1 * xm1
    if easing == "ease_in_out_back":
        if x < 0.5:
            t2 = 2.0 * x
            return (t2 * t2 * ((_BACK_C2 + 1.0) * 2.0 * x - _BACK_C2)) / 2.0
        t2 = 2.0 * x - 2.0
        return (t2 * t2 * ((_BACK_C2 + 1.0) * t2 + _BACK_C2) + 2.0) / 2.0
    raise RenderError(f"Unsupported easing '{easing}'.")


def _easing_ffmpeg_expr(easing: EasingName, u_expr: str) -> str:
    """Compile normalized expression `u_expr` (`0 <= u <= 1`) into an FFmpeg `libavutil/eval` string."""
    u = f"clip({u_expr},0,1)"
    if easing == "linear":
        return u
    if easing in ("ease_in", "ease_in_cubic"):
        return f"pow({u},3)"
    if easing in ("ease_out", "ease_out_cubic"):
        return f"(1-pow(1-{u},3))"
    if easing in ("ease_in_out", "ease_in_out_cubic"):
        return f"if(lt({u},0.5),4*pow({u},3),1-pow(-2*{u}+2,3)/2)"
    if easing == "ease_in_expo":
        return f"if(lte({u},0),0,pow(2,10*{u}-10))"
    if easing == "ease_out_expo":
        return f"if(gte({u},1),1,1-pow(2,-10*{u}))"
    if easing == "ease_in_out_expo":
        return f"if(lte({u},0),0,if(gte({u},1),1,if(lt({u},0.5),pow(2,20*{u}-10)/2,(2-pow(2,-20*{u}+10))/2)))"
    c1, c2, c3 = _fmt(_BACK_C1), _fmt(_BACK_C2), _fmt(_BACK_C3)
    c2p1 = _fmt(_BACK_C2 + 1.0)
    if easing == "ease_in_back":
        return f"({c3}*pow({u},3)-{c1}*pow({u},2))"
    if easing == "ease_out_back":
        return f"(1+{c3}*pow({u}-1,3)+{c1}*pow({u}-1,2))"
    if easing == "ease_in_out_back":
        left = f"(pow(2*{u},2)*({c2p1}*2*{u}-{c2}))/2"
        right = f"(pow(2*{u}-2,2)*({c2p1}*(2*{u}-2)+{c2})+2)/2"
        return f"if(lt({u},0.5),{left},{right})"
    raise RenderError(f"Unsupported easing '{easing}'.")


def _sorted_keyframes(keyframes: list[Keyframe]) -> list[Keyframe]:
    if not keyframes:
        raise RenderError("At least one Keyframe is required to build an expression.")
    ordered = sorted(keyframes, key=lambda k: k.time)
    for idx in range(1, len(ordered)):
        if ordered[idx].time < ordered[idx - 1].time:
            raise RenderError("Keyframes must have non-decreasing timestamps.")
    return ordered


def eval_keyframes_python(keyframes: list[Keyframe], t: float) -> float:
    """Evaluate a piecewise keyframe track in pure Python at timestamp `t` (seconds)."""
    kfs = _sorted_keyframes(keyframes)
    if len(kfs) == 1 or t <= kfs[0].time:
        return float(kfs[0].value)
    if t >= kfs[-1].time:
        return float(kfs[-1].value)
    for idx in range(len(kfs) - 1):
        a, b = kfs[idx], kfs[idx + 1]
        if a.time <= t <= b.time:
            span = b.time - a.time
            if span <= 1e-9:
                return float(b.value)
            u = (t - a.time) / span
            eased = eval_easing_python(a.easing, u)
            return float(a.value + (b.value - a.value) * eased)
    return float(kfs[-1].value)


def compile_keyframes_ffmpeg(keyframes: list[Keyframe], time_var: str = "t") -> str:
    """Compile a piecewise keyframe track into an FFmpeg `if(lt(t,...), ...)` expression."""
    kfs = _sorted_keyframes(keyframes)
    if len(kfs) == 1:
        return _fmt(kfs[0].value)

    def _segment_expr(a: Keyframe, b: Keyframe) -> str:
        span = b.time - a.time
        if span <= 1e-9 or abs(b.value - a.value) <= 1e-9:
            return _fmt(b.value if span <= 1e-9 else a.value)
        u_raw = f"(({time_var}-{_fmt(a.time)})/{_fmt(span)})"
        eased = _easing_ffmpeg_expr(a.easing, u_raw)
        v0 = _fmt(a.value)
        dv = _fmt(b.value - a.value)
        return f"({v0}+({dv})*{eased})"

    expr = _fmt(kfs[-1].value)
    for idx in range(len(kfs) - 2, -1, -1):
        a, b = kfs[idx], kfs[idx + 1]
        seg = _segment_expr(a, b)
        expr = f"if(lt({time_var},{_fmt(b.time)}),{seg},{expr})"
    return f"if(lte({time_var},{_fmt(kfs[0].time)}),{_fmt(kfs[0].value)},{expr})"
