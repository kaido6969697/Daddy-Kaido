"""Degradation matrix - explicit fallback chain for every stage."""

from __future__ import annotations

from dataclasses import dataclass

DEGRADATION_MATRIX: list[dict[str, str]] = [
    {"stage": "hear", "from": "faster_whisper", "to": "whisper_cpp", "when": "faster-whisper not installed"},
    {"stage": "hear", "from": "whisper_cpp", "to": "cloud (groq)", "when": "no local STT binary, privacy_mode=false"},
    {"stage": "hear", "from": "cloud", "to": "fake", "when": "all STT failed (self-test)"},
    {"stage": "brain", "from": "LLM", "to": "offline planner", "when": "Baddy/all providers failed"},
    {"stage": "brain", "from": "critic LLM", "to": "skipped", "when": "critic budget/min_score already met"},
    {"stage": "hunt", "from": "pexels/pixabay/etc", "to": "wikimedia/nasa fallback", "when": "source rate-limit/auth fail"},
    {"stage": "hunt", "from": "any hunter source", "to": "render_engine text_card", "when": "all sources exhausted"},
    {"stage": "render", "from": "GPU encoder", "to": "CPU libx264", "when": "no NVENC/QSV/VAAPI"},
    {"stage": "render", "from": "libass captions", "to": "drawtext fallback", "when": "libass font missing"},
    {"stage": "qa", "from": "vision judge", "to": "deterministic only", "when": "privacy_mode or no vision provider"},
    {"stage": "publish", "from": "LLM titles/desc", "to": "template-based", "when": "no LLM key"},
]


@dataclass
class DegradationNote:
    """One recorded degradation event."""

    stage: str
    attempted: str
    used: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"stage": self.stage, "attempted": self.attempted, "used": self.used, "reason": self.reason}

    def headline(self) -> str:
        return f"[{self.stage}] {self.attempted} -> {self.used}: {self.reason}"


def record_degradation(stage: str, attempted: str, used: str, reason: str) -> DegradationNote:
    """Create a DegradationNote for make_report.md."""
    return DegradationNote(stage=stage, attempted=attempted, used=used, reason=reason)


def quality_budgets(quality: str) -> dict[str, object]:
    """Map quality mode to budgets."""
    q = quality.lower()
    if q == "draft":
        return {"hear_model": "tiny", "qa_iters": 1, "variants": 0, "render_preset": "draft_540"}
    if q == "best":
        return {"hear_model": "medium", "qa_iters": 3, "variants": 2, "render_preset": "shorts_1080p"}
    return {"hear_model": "small", "qa_iters": 2, "variants": 0, "render_preset": "shorts_1080p"}
