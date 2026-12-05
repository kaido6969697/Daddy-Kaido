"""Caption editing commands."""

from __future__ import annotations

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.commands.clips import find_track
from daddykaido.errors import CommandError
from daddykaido.project.models import CaptionBlock, CaptionWord, generate_short_id


class AddCaptionBlockArgs(BaseModel):
    """Arguments for add_caption_block."""

    track_id: str
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.0)
    text: str = ""
    words: list[CaptionWord] = Field(default_factory=list)
    style: str = "basic_captions"
    highlight_words: list[str] = Field(default_factory=list)
    caption_id: str | None = None


class AddCaptionBlockCommand(BaseCommand):
    """Add a timed caption block onto a caption track."""

    command_name = "add_caption_block"
    description = "Add an on-screen caption block (with optional word timings and highlights) to a caption track."
    args_model = AddCaptionBlockArgs

    def _apply(self) -> dict[str, object]:
        track = find_track(self.project, self.params.track_id)
        if track.kind != "caption":
            raise CommandError(
                f"Track '{track.id}' has kind='{track.kind}', expected 'caption'.",
                fix_hint="Create a caption track with add_track(kind='caption') first.",
            )
        if not self.params.text.strip() and not self.params.words:
            raise CommandError(
                "Caption block requires non-empty 'text' or 'words'.",
                fix_hint="Provide 'text' or word-level timing entries.",
            )
        cid = self.params.caption_id or generate_short_id("cap")
        block = CaptionBlock(
            id=cid,
            start=self.params.start,
            duration=self.params.duration,
            text=self.params.text,
            words=list(self.params.words),
            style=self.params.style,
            highlight_words=list(self.params.highlight_words),
        )
        track.captions.append(block)
        track.captions.sort(key=lambda c: c.start)
        return make_result(
            True,
            f"Added caption block '{cid}' to track '{track.id}'.",
            {"caption_id": cid, "track_id": track.id},
        )
