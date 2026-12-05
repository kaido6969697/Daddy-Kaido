"""Optional Groq cloud Whisper STT engine using Phase-1 provider registry, vault, privacy guard, and cooldowns.

Groq /audio/transcriptions OpenAI-compatible notes:
- Endpoint: POST {base_url}/audio/transcriptions (multipart/form-data)
- Verified fields: file, model (e.g. 'whisper-large-v3-turbo' or 'whisper-large-v3'),
  response_format='verbose_json', timestamp_granularities[]='word', timestamp_granularities[]='segment',
  optional language (ISO-639-1 two-letter code), optional prompt.
- Free-tier upload size limit is typically 25 MB; check https://console.groq.com/docs/speech-to-text
  for current model names and rate/size caps.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

import httpx

from daddykaido.errors import LLMError
from daddykaido.hear.engines.base import (
    EngineCapabilities,
    ProgressCallback,
    RawSegment,
    RawTranscript,
    RawWord,
    STTEngine,
)
from daddykaido.hear.prep import decode_pcm_float32, merge_chunk_words, split_audio_chunks
from daddykaido.llm.health import HealthTracker, classify_http_error
from daddykaido.llm.registry import ProviderRegistry, load_provider_registry
from daddykaido.llm.vault import KeyVault

GROQ_STT_DEFAULT_MODEL = "whisper-large-v3-turbo"
MAX_CHUNK_MB = 20.0


class GroqSTTEngine(STTEngine):
    """Cloud STT engine via Groq's OpenAI-compatible /audio/transcriptions endpoint."""

    engine_name = "groq"
    capabilities = EngineCapabilities(
        offline=False,
        cloud=True,
        languages=["auto", "en", "hi", "ur"],
        max_file_mb=25.0,
    )

    def __init__(
        self,
        vault: KeyVault | None = None,
        registry: ProviderRegistry | None = None,
        health: HealthTracker | None = None,
        privacy_mode: bool = False,
        model_name: str = GROQ_STT_DEFAULT_MODEL,
        notice_cb: Callable[[str], None] | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.vault = vault or KeyVault()
        self.registry = registry or load_provider_registry()
        self.health = health or HealthTracker()
        self.privacy_mode = privacy_mode
        self.model_name = model_name if "whisper" in model_name else GROQ_STT_DEFAULT_MODEL
        self.notice_cb = notice_cb
        self._http_client = http_client

    def is_available(self) -> tuple[bool, str]:
        if self.privacy_mode:
            return (
                False,
                "Groq cloud STT is blocked because baddy.privacy_mode=true (audio would leave your device). Use local faster_whisper or whisper_cpp.",
            )
        spec = self.registry.get("groq")
        if spec is None or not spec.base_url:
            return (False, "Groq provider missing in providers.yaml.")
        keys = self.vault.get_keys("groq", key_env_var=spec.key_env_var)
        if not keys:
            return (
                False,
                "No Groq API key configured. Run 'daddykaido providers add-key groq <KEY>' or use offline faster_whisper.",
            )
        return (True, "")

    def _post_single_wav(self, client: httpx.Client, url: str, api_key: str, wav_path: Path, language: str, prompt: str | None) -> dict[str, Any]:
        for attempt in range(2):
            st = self.health.stats_for("groq_stt")
            wait_s = st.cooldown_until - time.time()
            if wait_s > 0:
                time.sleep(min(wait_s, 5.0))

            with wav_path.open("rb") as audio_fh:
                multipart_files: list[tuple[str, Any]] = [
                    ("file", (wav_path.name, audio_fh, "audio/wav")),
                    ("model", (None, self.model_name)),
                    ("response_format", (None, "verbose_json")),
                    ("timestamp_granularities[]", (None, "word")),
                    ("timestamp_granularities[]", (None, "segment")),
                ]
                if language and language != "auto":
                    multipart_files.append(("language", (None, language[:2].lower())))
                if prompt:
                    multipart_files.append(("prompt", (None, prompt[:220])))
                resp = client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    files=multipart_files,
                )
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            if resp.status_code == 429 and attempt == 0:
                failure = classify_http_error(429, resp.text, hdrs)
                cooldown = self.health.record_failure("groq_stt", failure)
                time.sleep(min(max(0.05, cooldown), 3.0))
                continue
            if resp.status_code >= 400:
                failure = classify_http_error(resp.status_code, resp.text, hdrs)
                self.health.record_failure("groq_stt", failure)
                raise LLMError(f"Groq STT failed: {failure.message}", fix_hint=failure.fix_hint)
            self.health.record_success("groq_stt", latency_ms=50.0, headers=hdrs)
            return dict(resp.json())
        raise LLMError("Groq STT rate limit persisted after cooldown retry.", fix_hint="Use offline faster_whisper or retry shortly.")

    def transcribe(
        self,
        wav_path: Path,
        language: str = "auto",
        initial_prompt: str | None = None,
        word_timestamps: bool = True,
        progress_cb: ProgressCallback | None = None,
    ) -> RawTranscript:
        if self.privacy_mode:
            raise LLMError(
                "Cloud STT ('groq') is blocked when privacy_mode is enabled because voiceover audio would leave this device.",
                fix_hint="Use '--engine faster_whisper' / '--engine whisper_cpp' or disable baddy.privacy_mode.",
            )
        ok, hint = self.is_available()
        if not ok:
            raise LLMError(hint, fix_hint=hint)

        spec = self.registry.require("groq")
        keys = self.vault.get_keys("groq", key_env_var=spec.key_env_var)
        url = f"{spec.resolve_base_url()}/audio/transcriptions"
        notice = "Cloud STT Notice: Sending 16 kHz mono audio to Groq (/audio/transcriptions). Enable privacy_mode to block cloud audio uploads."
        if self.notice_cb is not None:
            self.notice_cb(notice)

        size_mb = wav_path.stat().st_size / (1024 * 1024)
        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=120.0)
        try:
            if size_mb <= MAX_CHUNK_MB:
                payload = self._post_single_wav(client, url, keys[0], wav_path, language, initial_prompt)
                segs = _parse_verbose_json_segments(payload)
                detected_lang = str(payload.get("language") or (language if language != "auto" else "en"))
            else:
                samples = decode_pcm_float32(wav_path)
                chunks = split_audio_chunks(samples, wav_path.parent / "_groq_chunks", chunk_seconds=300.0, overlap_seconds=2.0)
                chunk_words: list[tuple[Any, list[dict[str, Any]]]] = []
                detected_lang = "en"
                for idx, ch in enumerate(chunks):
                    payload = self._post_single_wav(client, url, keys[0], ch.wav_path, language, initial_prompt)
                    detected_lang = str(payload.get("language") or detected_lang)
                    c_segs = _parse_verbose_json_segments(payload)
                    flat = [
                        {"text": w.text, "start": w.start, "end": w.end, "probability": w.probability}
                        for s in c_segs
                        for w in s.words
                    ]
                    chunk_words.append((ch, flat))
                    if progress_cb is not None:
                        progress_cb((idx + 1) / len(chunks))
                merged = merge_chunk_words(chunk_words)
                raw_words = [RawWord(**w) for w in merged]
                segs = (
                    [
                        RawSegment(
                            start=raw_words[0].start,
                            end=raw_words[-1].end,
                            text=" ".join(w.text for w in raw_words),
                            words=raw_words,
                            language=detected_lang,
                        )
                    ]
                    if raw_words
                    else []
                )
        finally:
            if owns_client:
                client.close()

        if progress_cb is not None:
            progress_cb(1.0)
        return RawTranscript(engine=self.engine_name, model=self.model_name, language=detected_lang, segments=segs, notices=[notice])


def _parse_verbose_json_segments(payload: dict[str, Any]) -> list[RawSegment]:
    lang = str(payload.get("language") or "en")
    top_words = [
        RawWord(
            text=str(w.get("word", "")).strip(),
            start=max(0.0, float(w.get("start", 0.0))),
            end=max(0.02, float(w.get("end", 0.05))),
            probability=0.95,
        )
        for w in (payload.get("words") or [])
        if isinstance(w, dict) and str(w.get("word", "")).strip()
    ]
    raw_segs = payload.get("segments") or []
    if not raw_segs and top_words:
        return [RawSegment(start=top_words[0].start, end=top_words[-1].end, text=" ".join(w.text for w in top_words), words=top_words, language=lang)]

    out: list[RawSegment] = []
    for seg in raw_segs:
        if not isinstance(seg, dict):
            continue
        s0 = max(0.0, float(seg.get("start", 0.0)))
        s1 = max(s0 + 0.02, float(seg.get("end", s0 + 0.1)))
        seg_words = [w for w in top_words if s0 - 0.05 <= 0.5 * (w.start + w.end) <= s1 + 0.05]
        txt = str(seg.get("text", "")).strip() or " ".join(w.text for w in seg_words)
        if not seg_words and txt:
            toks = txt.split()
            step = (s1 - s0) / len(toks)
            seg_words = [RawWord(text=t, start=round(s0 + i * step, 3), end=round(s0 + (i + 1) * step, 3), probability=0.9) for i, t in enumerate(toks)]
        no_sp = min(1.0, max(0.0, float(seg.get("no_speech_prob", 0.0) or 0.0)))
        out.append(RawSegment(start=s0, end=s1, text=txt, words=seg_words, probability=0.95, no_speech_prob=no_sp, language=lang))
    return out
