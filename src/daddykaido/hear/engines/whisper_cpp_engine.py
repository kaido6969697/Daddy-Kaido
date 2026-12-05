"""Subprocess STT engine calling a user-installed whisper.cpp binary (for Termux, phones, and low-RAM PCs)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from daddykaido.errors import MediaError
from daddykaido.hear.engines.base import (
    EngineCapabilities,
    ProgressCallback,
    RawSegment,
    RawTranscript,
    RawWord,
    STTEngine,
)

_SRT_TS_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def _ts_to_sec(h: str, m: str, s: str, ms: str) -> float:
    return round(int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0, 3)


def parse_whisper_cpp_json(payload: dict[str, Any], default_lang: str = "en") -> tuple[str, list[RawSegment]]:
    """Parse whisper.cpp '-ojf' / '-oj' JSON output into RawSegments with word timings."""
    result_meta = payload.get("result") or {}
    detected_lang = str(result_meta.get("language") or default_lang or "en")
    raw_list = payload.get("transcription") or []
    segments: list[RawSegment] = []

    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        offsets = entry.get("offsets") or {}
        seg_start = float(offsets.get("from", 0.0)) / 1000.0
        seg_end = float(offsets.get("to", seg_start * 1000.0 + 100.0)) / 1000.0
        seg_text = str(entry.get("text", "")).strip()

        words: list[RawWord] = []
        for tok in entry.get("tokens") or []:
            if not isinstance(tok, dict):
                continue
            t_txt = str(tok.get("text", ""))
            if not t_txt.strip() or (t_txt.startswith("[_") and t_txt.endswith("]")):
                continue
            t_off = tok.get("offsets") or {}
            w_start = float(t_off.get("from", seg_start * 1000.0)) / 1000.0
            w_end = max(w_start + 0.02, float(t_off.get("to", w_start * 1000.0 + 60.0)) / 1000.0)
            prob = min(1.0, max(0.0, float(tok.get("p", 0.9))))
            if t_txt.startswith(" ") or not words:
                words.append(RawWord(text=t_txt.strip(), start=round(w_start, 3), end=round(w_end, 3), probability=prob))
            else:
                prev = words[-1]
                prev.text = prev.text + t_txt.strip()
                prev.end = round(w_end, 3)

        if not words and seg_text:
            tokens = seg_text.split()
            dur = max(0.05, seg_end - seg_start)
            step = dur / len(tokens)
            for idx, word_str in enumerate(tokens):
                ws = round(seg_start + idx * step, 3)
                words.append(RawWord(text=word_str, start=ws, end=round(ws + step, 3), probability=0.85))

        if seg_text or words:
            segments.append(
                RawSegment(
                    start=round(seg_start, 3),
                    end=round(max(seg_start + 0.02, seg_end), 3),
                    text=seg_text,
                    words=words,
                    probability=0.9,
                    no_speech_prob=0.0,
                    language=detected_lang,
                )
            )
    return detected_lang, segments


def parse_srt_fallback(srt_text: str, language: str = "en") -> list[RawSegment]:
    """Parse word-level or segment-level SRT output from whisper.cpp."""
    blocks = re.split(r"\n\s*\n", srt_text.strip())
    segments: list[RawSegment] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_line = next((ln for ln in lines if "-->" in ln), None)
        if not ts_line:
            continue
        match = _SRT_TS_RE.search(ts_line)
        if not match:
            continue
        start_s = _ts_to_sec(match.group(1), match.group(2), match.group(3), match.group(4))
        end_s = max(start_s + 0.02, _ts_to_sec(match.group(5), match.group(6), match.group(7), match.group(8)))
        ts_idx = lines.index(ts_line)
        txt = " ".join(lines[ts_idx + 1 :]).strip()
        if not txt:
            continue
        parts = txt.split()
        step = (end_s - start_s) / len(parts)
        words = [
            RawWord(text=w, start=round(start_s + i * step, 3), end=round(start_s + (i + 1) * step, 3), probability=0.85)
            for i, w in enumerate(parts)
        ]
        segments.append(RawSegment(start=start_s, end=end_s, text=txt, words=words, language=language))
    return segments


class WhisperCppEngine(STTEngine):
    """Offline subprocess wrapper for whisper.cpp ('whisper-cli' / 'whisper-cpp')."""

    engine_name = "whisper_cpp"
    capabilities = EngineCapabilities(offline=True, cloud=False, languages=["auto", "en", "hi", "ur"])

    def __init__(
        self,
        binary_name: str = "whisper-cli",
        model_path: Path | str | None = None,
        models_dir: Path | str = "~/.daddykaido/models",
        model_name: str = "small",
    ) -> None:
        self.binary_name = binary_name
        self.models_dir = Path(models_dir).expanduser()
        self.model_name = model_name
        self.model_path = Path(model_path).expanduser() if model_path else (self.models_dir / f"ggml-{model_name}.bin")

    def _locate_binary(self) -> Path | None:
        for candidate in (self.binary_name, "whisper-cli", "whisper-cpp"):
            found = shutil.which(candidate)
            if found:
                return Path(found).resolve()
        return None

    def is_available(self) -> tuple[bool, str]:
        bin_path = self._locate_binary()
        if bin_path is None:
            return (
                False,
                "whisper.cpp binary ('whisper-cli' or 'whisper-cpp') not found on PATH. Install whisper.cpp or use faster_whisper.",
            )
        if not self.model_path.is_file():
            return (
                False,
                f"GGML model file '{self.model_path}' not found. Place ggml-{self.model_name}.bin in '{self.models_dir}'.",
            )
        return (True, "")

    def transcribe(
        self,
        wav_path: Path,
        language: str = "auto",
        initial_prompt: str | None = None,
        word_timestamps: bool = True,
        progress_cb: ProgressCallback | None = None,
    ) -> RawTranscript:
        bin_path = self._locate_binary()
        if bin_path is None or not self.model_path.is_file():
            _, hint = self.is_available()
            raise MediaError(f"whisper.cpp engine is not ready: {hint}", fix_hint=hint)

        with tempfile.TemporaryDirectory() as tmp:
            out_prefix = Path(tmp) / "wcpp_out"
            cmd = [
                str(bin_path),
                "-m",
                str(self.model_path),
                "-f",
                str(wav_path),
                "-ojf",
                "-osrt",
                "-of",
                str(out_prefix),
            ]
            if language and language != "auto":
                cmd.extend(["-l", language])
            if initial_prompt:
                cmd.extend(["--prompt", initial_prompt[:240]])

            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False)
            if proc.returncode != 0:
                raise MediaError(
                    f"whisper.cpp exited with code {proc.returncode}: {proc.stderr.strip()[:240]}",
                    fix_hint="Verify whisper.cpp model compatibility and flags.",
                )

            json_file = Path(f"{out_prefix}.json")
            srt_file = Path(f"{out_prefix}.srt")
            if json_file.is_file():
                payload = json.loads(json_file.read_text(encoding="utf-8"))
                detected_lang, segs = parse_whisper_cpp_json(payload, default_lang=language)
            elif srt_file.is_file():
                detected_lang = "en" if language == "auto" else language
                segs = parse_srt_fallback(srt_file.read_text(encoding="utf-8"), language=detected_lang)
            else:
                segs = []
                detected_lang = "en" if language == "auto" else language

        if progress_cb is not None:
            progress_cb(1.0)
        return RawTranscript(engine=self.engine_name, model=self.model_name, language=detected_lang, segments=segs)
