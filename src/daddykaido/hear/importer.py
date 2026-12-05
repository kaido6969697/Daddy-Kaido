"""Undoable Phase-1 command 'import_voiceover' populating audio track/clip, smart captions, and editorial markers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.commands.base import BaseCommand, make_result
from daddykaido.errors import CommandError
from daddykaido.hear.models import VoiceAnalysis, Word
from daddykaido.hear.report import load_voice_analysis
from daddykaido.project.models import (
    Asset,
    AudioClip,
    CaptionBlock,
    CaptionWord,
    Marker,
    Track,
    generate_short_id,
)


class ImportVoiceoverArgs(BaseModel):
    """Arguments for import_voiceover."""

    audio_path: str
    analysis_path: str | None = None
    analysis_data: dict[str, Any] | None = None
    audio_track_id: str = "a_vo"
    caption_track_id: str = "c_vo"
    asset_id: str | None = None
    max_words_per_caption: int = Field(default=4, ge=1, le=10)
    emphasis_highlight_threshold: float = Field(default=0.68, ge=0.0, le=1.0)
    top_cuts_count: int = Field(default=10, ge=0, le=50)


def _group_words_into_captions(
    words: list[Word],
    max_words: int = 4,
    max_chars: int = 24,
    emp_threshold: float = 0.68,
) -> list[CaptionBlock]:
    """Chunk non-filler words into readable 3-5 word CaptionBlocks (<=24 chars, breaking on pauses/punctuation)."""
    blocks: list[CaptionBlock] = []
    bucket: list[Word] = []

    def _emit_bucket() -> None:
        if not bucket:
            return
        b_start = bucket[0].start
        b_end = max(b_start + 0.18, bucket[-1].end)
        cap_words = [
            CaptionWord(word=w.text, start=w.start, end=max(w.start + 0.04, w.end))
            for w in bucket
        ]
        # Pick at most 1 highest-emphasis power word per block (matching skills_builtin/captions.md)
        emph_candidates = sorted(
            [w for w in bucket if w.emphasis >= emp_threshold and not w.is_filler],
            key=lambda x: -x.emphasis,
        )
        highlights = [emph_candidates[0].text.strip(".,!?।\"'")] if emph_candidates else []
        blocks.append(
            CaptionBlock(
                id=generate_short_id("cap"),
                start=b_start,
                duration=max(0.18, b_end - b_start),
                text=" ".join(w.text for w in bucket),
                words=cap_words,
                style="basic_captions",
                highlight_words=[h for h in highlights if h],
            )
        )
        bucket.clear()

    for w in words:
        if w.is_filler:
            continue
        projected_chars = sum(len(x.text) for x in bucket) + len(bucket) + len(w.text)
        if bucket and (len(bucket) >= max_words or projected_chars > max_chars):
            _emit_bucket()
        bucket.append(w)
        if w.pause_after >= 0.30 or w.text.rstrip("\"'").endswith((".", "?", "!", "।", ",")):
            _emit_bucket()

    _emit_bucket()
    return blocks


class ImportVoiceoverCommand(BaseCommand):
    """Import a VoiceAnalysis + voiceover audio into a Project (audio clip, word captions, and editorial markers)."""

    command_name = "import_voiceover"
    description = (
        "Import a voiceover and its VoiceAnalysis into the project: registers audio asset, "
        "creates audio & caption tracks, builds word-timed captions with emphasis highlights, "
        "and places markers for sections, beats, emphasis peaks, and top cut candidates."
    )
    args_model = ImportVoiceoverArgs

    def _load_analysis(self) -> VoiceAnalysis:
        if self.params.analysis_data is not None:
            return VoiceAnalysis.model_validate(self.params.analysis_data)
        if self.params.analysis_path:
            return load_voice_analysis(Path(self.params.analysis_path))
        raise CommandError(
            "import_voiceover requires either 'analysis_path' or 'analysis_data'.",
            fix_hint="Run 'daddykaido hear <audio>' first and pass analysis_path='voice_analysis.json'.",
        )

    def _ensure_track(self, track_id: str, name: str, kind: str) -> Track:
        for trk in self.project.tracks:
            if trk.id == track_id:
                if trk.kind != kind:
                    raise CommandError(
                        f"Existing track '{track_id}' has kind='{trk.kind}', expected '{kind}'.",
                        fix_hint="Pass a distinct track ID for audio_track_id / caption_track_id.",
                    )
                return trk
        created = Track(id=track_id, name=name, kind=kind)  # type: ignore[arg-type]
        self.project.tracks.append(created)
        return created

    def _apply(self) -> dict[str, Any]:
        analysis = self._load_analysis()
        audio_path_str = str(Path(self.params.audio_path).expanduser())
        aid = self.params.asset_id or generate_short_id("vo")
        dur = max(0.1, analysis.audio.duration)

        self.project.assets[aid] = Asset(
            id=aid,
            path=audio_path_str,
            type="audio",
            duration=dur,
            license="user-supplied",
        )

        a_track = self._ensure_track(self.params.audio_track_id, "Voiceover", "audio")
        vo_clip_id = generate_short_id("aclip")
        a_track.audio_clips.append(
            AudioClip(
                id=vo_clip_id,
                asset_id=aid,
                start=0.0,
                duration=dur,
                in_point=0.0,
                out_point=dur,
                volume=1.0,
                fade_in=0.02,
                fade_out=0.02,
            )
        )

        c_track = self._ensure_track(self.params.caption_track_id, "VO Captions", "caption")
        cap_blocks = _group_words_into_captions(
            analysis.words,
            max_words=self.params.max_words_per_caption,
            emp_threshold=self.params.emphasis_highlight_threshold,
        )
        c_track.captions.extend(cap_blocks)
        c_track.captions.sort(key=lambda c: c.start)

        added_markers = 0
        for sec in analysis.sections:
            self.project.markers.append(
                Marker(id=generate_short_id("mkr"), time=sec.start, label=f"Section {sec.id}", type="section")
            )
            added_markers += 1
        for beat in analysis.beats:
            self.project.markers.append(
                Marker(
                    id=generate_short_id("mkr"),
                    time=beat.start,
                    label=f"Beat {beat.id} ({beat.label})",
                    type=beat.label,
                )
            )
            added_markers += 1
        for peak_w in sorted([w for w in analysis.words if w.emphasis >= 0.78 and not w.is_filler], key=lambda w: -w.emphasis)[:8]:
            self.project.markers.append(
                Marker(
                    id=generate_short_id("mkr"),
                    time=peak_w.start,
                    label=f"Emphasis: {peak_w.text} ({peak_w.emphasis:.2f})",
                    type="emphasis_peak",
                )
            )
            added_markers += 1
        for cut in analysis.cut_candidates[: self.params.top_cuts_count]:
            self.project.markers.append(
                Marker(
                    id=generate_short_id("mkr"),
                    time=cut.time,
                    label=f"Cut ({cut.score:.2f}: {'+'.join(cut.reasons)})",
                    type="cut_candidate",
                )
            )
            added_markers += 1

        self.project.markers.sort(key=lambda m: m.time)
        return make_result(
            True,
            f"Imported voiceover '{aid}' ({len(cap_blocks)} captions, {added_markers} markers).",
            {
                "asset_id": aid,
                "audio_clip_id": vo_clip_id,
                "captions_added": len(cap_blocks),
                "markers_added": added_markers,
            },
            warnings=list(analysis.warnings),
        )
