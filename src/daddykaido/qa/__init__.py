"""Phase 6 'Aankhein' (Eyes): Autonomous visual critic, deterministic inspector, fix loop, variants, and release gate."""

from __future__ import annotations

from typing import Any


def __getattr__(name: str) -> Any:
    """Lazily expose high-level Phase 6 models and entrypoints."""
    if name in (
        "FixAction",
        "Issue",
        "IssueType",
        "QAIteration",
        "ShotVerdict",
        "VideoScore",
    ):
        from daddykaido.qa import models

        return getattr(models, name)
    if name == "run_qa_loop":
        from daddykaido.qa.loop import run_qa_loop

        return run_qa_loop
    if name == "evaluate_release_gate":
        from daddykaido.qa.release import evaluate_release_gate

        return evaluate_release_gate
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "FixAction",
    "Issue",
    "IssueType",
    "QAIteration",
    "ShotVerdict",
    "VideoScore",
    "evaluate_release_gate",
    "run_qa_loop",
]
