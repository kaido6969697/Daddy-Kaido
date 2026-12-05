"""Default offline STT engine backed by faster-whisper (lazy import, int8/CUDA hardware aware)."""

from __future__ import annotations

from pathlib import Path

from daddykaido.errors import MediaError
from daddykaido.hear.engines.base import (
    EngineCapabilities,
    ProgressCallback,
    RawSegment,
    RawTranscript,
    RawWord,
    STTEngine,
)
from daddykaido.hear.hardware import detect_hardware
from daddykaido.hear.model_manager import ModelManager


class FasterWhisperEngine(STTEngine):
    """Offline CTranslate2 Whisper engine using word_timestamps=True and vad_filter=True."""

    engine_name = "faster_whisper"
    capabilities = EngineCapabilities(
        offline=True,
        cloud=False,
        languages=["auto", "en", "hi", "ur", "es", "fr", "de", "ja", "ar", "pt"],
        max_file_mb=None,
    )

    def __init__(
        self,
        model_name: str = "small",
        models_dir: Path | str = "~/.daddykaido/models",
        compute_type: str | None = None,
        device: str | None = None,
        auto_download: bool = False,
    ) -> None:
        self.model_name = model_name
        self.models_dir = Path(models_dir).expanduser()
        hw = detect_hardware()
        self.compute_type = compute_type or hw.recommended_compute_type
        self.device = device or ("cuda" if hw.cuda_available else "cpu")
        self.auto_download = auto_download
        self._cached_model: object | None = None

    def is_available(self) -> tuple[bool, str]:
        try:
            import faster_whisper  # type: ignore[import-not-found]  # noqa: F401
        except Exception:
            return (
                False,
                "faster-whisper is not installed. Install optional STT extra via: pip install 'daddykaido[stt]' (or pip install faster-whisper).",
            )
        mgr = ModelManager(self.models_dir)
        if not mgr.is_installed(self.model_name) and not self.auto_download:
            return (
                False,
                f"Whisper model '{self.model_name}' is not downloaded yet. Run: daddykaido models download {self.model_name}",
            )
        return (True, "")

    def _get_model(self) -> object:
        if self._cached_model is not None:
            return self._cached_model
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except Exception as exc:
            raise MediaError(
                "faster-whisper package is not installed.",
                fix_hint="Install with: pip install 'daddykaido[stt]' or use --engine whisper_cpp / --engine groq.",
            ) from exc

        mgr = ModelManager(self.models_dir)
        if not mgr.is_installed(self.model_name):
            if self.auto_download:
                mgr.download(self.model_name)
            else:
                raise MediaError(
                    f"Local Whisper model '{self.model_name}' not found in '{mgr.models_dir}'.",
                    fix_hint=f"Download it once via 'daddykaido models download {self.model_name}'.",
                )
        model_path = mgr.model_dir(self.model_name)
        self._cached_model = WhisperModel(
            str(model_path),
            device=self.device,
            compute_type=self.compute_type,
        )
        return self._cached_model

    def transcribe(
        self,
        wav_path: Path,
        language: str = "auto",
        initial_prompt: str | None = None,
        word_timestamps: bool = True,
        progress_cb: ProgressCallback | None = None,
    ) -> RawTranscript:
        model = self._get_model()
        lang_arg = None if language in ("", "auto") else language
        segments_iter, info = model.transcribe(  # type: ignore[attr-defined]
            str(wav_path),
            language=lang_arg,
            initial_prompt=initial_prompt,
            word_timestamps=word_timestamps,
            vad_filter=True,
            condition_on_previous_text=False,
            beam_size=5,
        )

        total_dur = max(0.01, float(getattr(info, "duration", 1.0) or 1.0))
        detected_lang = str(getattr(info, "language", lang_arg or "en") or "en")
        lang_prob = float(getattr(info, "language_probability", 1.0) or 1.0)

        out_segments: list[RawSegment] = []
        for seg in segments_iter:
            raw_words: list[RawWord] = []
            for w in getattr(seg, "words", None) or []:
                w_text = str(getattr(w, "word", "")).strip()
                if not w_text:
                    continue
                w_start = max(0.0, float(getattr(w, "start", seg.start)))
                w_end = max(w_start, float(getattr(w, "end", w_start + 0.05)))
                w_prob = min(1.0, max(0.0, float(getattr(w, "probability", 1.0))))
                raw_words.append(RawWord(text=w_text, start=w_start, end=w_end, probability=w_prob))

            seg_prob = 1.0
            if raw_words:
                seg_prob = sum(rw.probability for rw in raw_words) / len(raw_words)
            no_speech = min(1.0, max(0.0, float(getattr(seg, "no_speech_prob", 0.0) or 0.0)))
            out_segments.append(
                RawSegment(
                    start=max(0.0, float(seg.start)),
                    end=max(0.0, float(seg.end)),
                    text=str(seg.text).strip(),
                    words=raw_words,
                    probability=round(seg_prob, 4),
                    no_speech_prob=round(no_speech, 4),
                    language=detected_lang,
                )
            )
            if progress_cb is not None:
                progress_cb(min(1.0, float(seg.end) / total_dur))

        if progress_cb is not None:
            progress_cb(1.0)

        return RawTranscript(
            engine=self.engine_name,
            model=self.model_name,
            language=detected_lang,
            language_probability=round(min(1.0, max(0.0, lang_prob)), 4),
            segments=out_segments,
        )
