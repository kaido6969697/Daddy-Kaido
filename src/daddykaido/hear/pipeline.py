"""End-to-end Phase 2 'Kaan' (Hear) orchestrator with SQLite content-hash cache, chunk resume, and EventBus events."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any, Literal

import numpy as np

from daddykaido.config import AppConfig, load_config
from daddykaido.hear.align import align_script_to_asr, apply_word_corrections, extract_initial_prompt
from daddykaido.hear.cleanup import (
    build_clean_audio_and_timemap,
    build_cleanup_commands_plan,
    detect_silences_and_breaths,
    tag_filler_words,
)
from daddykaido.hear.engines import RawSegment, RawTranscript, RawWord, STTEngine, resolve_stt_engine
from daddykaido.hear.guards import apply_transcript_guards
from daddykaido.hear.models import AlignmentReport, LanguageInfo, SegmentLanguage, VoiceAnalysis, Word
from daddykaido.hear.prep import (
    SAMPLE_RATE,
    decode_pcm_float32,
    merge_chunk_words,
    prepare_analysis_audio,
    split_audio_chunks,
)
from daddykaido.hear.prosody import analyze_prosody, populate_word_pauses
from daddykaido.hear.report import format_analysis_markdown, save_voice_analysis, write_hear_reports
from daddykaido.hear.segment import (
    build_beats,
    build_sections,
    build_sentences,
    compute_analysis_stats,
    rank_cut_candidates,
)
from daddykaido.hear.translit import convert_output_script
from daddykaido.llm.registry import ProviderRegistry, load_provider_registry
from daddykaido.llm.vault import KeyVault
from daddykaido.plugins.events import EventBus
from daddykaido.plugins.loader import discover_plugins
from daddykaido.storage.cache import ContentCache, sha256_bytes, sha256_file
from daddykaido.storage.db import StorageDB


def _pipeline_cache_key(
    audio_hash: str,
    engine_name: str,
    model_name: str,
    language: str,
    output_script: str,
    script_text: str | None,
    clean_silence: bool,
) -> str:
    meta = {
        "audio_sha256": audio_hash,
        "engine": engine_name,
        "model": model_name,
        "language": language,
        "output_script": output_script,
        "script_sha256": sha256_bytes((script_text or "").encode("utf-8")),
        "clean_silence": clean_silence,
    }
    return hashlib.sha256(json.dumps(meta, sort_keys=True).encode("utf-8")).hexdigest()


def _transcribe_resumable(
    stt: STTEngine,
    asr_wav: Path,
    samples: np.ndarray,
    work_dir: Path,
    language: str,
    initial_prompt: str | None,
    chunk_seconds: float,
    overlap_seconds: float,
    cache: ContentCache | None,
    audio_hash: str,
    event_bus: EventBus,
) -> RawTranscript:
    total_dur = len(samples) / float(SAMPLE_RATE)
    if total_dur <= chunk_seconds + 0.05:
        return stt.transcribe(
            asr_wav,
            language=language,
            initial_prompt=initial_prompt,
            word_timestamps=True,
            progress_cb=lambda p: event_bus.emit("hear.progress", {"stage": "stt", "progress": round(0.15 + 0.45 * p, 3)}),
        )

    chunks = split_audio_chunks(samples, work_dir / "chunks", SAMPLE_RATE, chunk_seconds, overlap_seconds)
    chunk_word_lists: list[tuple[Any, list[dict[str, Any]]]] = []
    detected_lang = "en" if language == "auto" else language
    lang_prob = 1.0
    notices: list[str] = []

    for idx, ch in enumerate(chunks):
        chunk_key = f"stt_chunk:{audio_hash}:{stt.engine_name}:{idx}:{chunk_seconds}:{overlap_seconds}:{language}"
        cached_dict = cache.get_json(chunk_key, namespace="hear_chunks") if cache else None
        if cached_dict is not None:
            ch_tr = RawTranscript.model_validate(cached_dict)
        else:
            ch_tr = stt.transcribe(ch.wav_path, language=language, initial_prompt=initial_prompt, word_timestamps=True)
            if cache is not None:
                cache.put_json(chunk_key, ch_tr.model_dump(mode="json"), namespace="hear_chunks")

        detected_lang = ch_tr.language or detected_lang
        lang_prob = ch_tr.language_probability
        notices.extend(nt for nt in ch_tr.notices if nt not in notices)
        flat = [{"text": w.text, "start": w.start, "end": w.end, "probability": w.probability} for s in ch_tr.segments for w in s.words]
        chunk_word_lists.append((ch, flat))
        event_bus.emit("hear.progress", {"stage": "stt_chunk", "chunk": idx + 1, "total_chunks": len(chunks)})

    merged_words = [RawWord(**wd) for wd in merge_chunk_words(chunk_word_lists)]
    segs = (
        [RawSegment(start=merged_words[0].start, end=merged_words[-1].end, text=" ".join(w.text for w in merged_words), words=merged_words, language=detected_lang)]
        if merged_words
        else []
    )
    return RawTranscript(engine=stt.engine_name, model=str(getattr(stt, "model_name", "default")), language=detected_lang, language_probability=lang_prob, segments=segs, notices=notices)


def _enrich_downstream_stages(
    words: list[Word],
    explicit_sent_ends: set[str],
    samples: np.ndarray,
    audio_info: Any,
    lang_info: LanguageInfo,
    engine_used: str,
    model_used: str,
    alignment_report: AlignmentReport,
    warnings: list[str],
    clean_silence: bool = False,
    clean_wav_out: Path | None = None,
) -> VoiceAnalysis:
    paused = populate_word_pauses(words, total_duration=audio_info.duration)
    tagged = tag_filler_words(paused, language=lang_info.detected_language)
    prosodic_words, intensity_1s = analyze_prosody(tagged, samples=samples, sample_rate=SAMPLE_RATE, total_duration=audio_info.duration)
    sentences = build_sentences(prosodic_words, explicit_end_ids=explicit_sent_ends)
    beats = build_beats(sentences, words_by_id={w.id: w for w in prosodic_words})
    sections = build_sections(beats, prosodic_words)
    stats = compute_analysis_stats(prosodic_words, duration=audio_info.duration, intensity_1s=intensity_1s)
    cuts = rank_cut_candidates(prosodic_words, sentences=sentences, sections=sections, average_wpm=stats.average_wpm)

    silences = detect_silences_and_breaths(prosodic_words, samples, SAMPLE_RATE, noise_floor_db=audio_info.noise_floor_db)
    cleanup_plan = build_cleanup_commands_plan(prosodic_words, silences)
    time_map = build_clean_audio_and_timemap(samples, prosodic_words, sample_rate=SAMPLE_RATE, output_wav=(clean_wav_out if clean_silence else None))

    all_warnings = list(warnings)
    if audio_info.clipping_detected:
        all_warnings.append(f"Audio clipping detected (peak={audio_info.peak_db:.2f} dBFS).")
    if audio_info.noise_floor_db > -35.0:
        all_warnings.append(f"High background noise floor ({audio_info.noise_floor_db:.1f} dBFS).")

    return VoiceAnalysis(
        engine_used=engine_used,
        model_used=model_used,
        audio=audio_info,
        language=lang_info,
        words=prosodic_words,
        sentences=sentences,
        beats=beats,
        sections=sections,
        cut_candidates=cuts,
        stats=stats,
        alignment=alignment_report,
        cleanup_plan=cleanup_plan,
        time_map=time_map,
        warnings=all_warnings,
    )


def run_hear_pipeline(
    audio_path: Path | str,
    script_text: str | None = None,
    language: str | None = None,
    output_script: Literal["as_asr", "roman", "devanagari"] | None = None,
    engine_name: str | None = None,
    model_name: str | None = None,
    clean_silence: bool = False,
    out_dir: Path | str | None = None,
    config: AppConfig | None = None,
    stt_engine: STTEngine | None = None,
    event_bus: EventBus | None = None,
    use_cache: bool = True,
) -> VoiceAnalysis:
    """Execute full Phase-2 'Kaan' voiceover analysis with SQLite caching and EventBus notifications."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    bus = event_bus or EventBus()
    cache = ContentCache(ws.cache, db=StorageDB(cfg.resolved_sqlite_path())) if use_cache else None

    src_audio = Path(audio_path).expanduser().resolve()
    lang = language or cfg.hear.language
    out_scr: Literal["as_asr", "roman", "devanagari"] = output_script or cfg.hear.output_script

    vault = KeyVault(secrets_path=cfg.secrets_file)
    prov_reg: ProviderRegistry = load_provider_registry(cfg.providers_file, custom_providers=cfg.custom_providers)
    plug_reg = discover_plugins(user_plugins_dir=cfg.user_plugins_dir, event_bus=bus)

    chosen_engine = stt_engine or resolve_stt_engine(
        requested=engine_name,
        config=cfg,
        model_name=model_name,
        vault=vault,
        provider_registry=prov_reg,
        plugin_registry=plug_reg,
        notice_cb=lambda msg: bus.emit("hear.warning", {"message": msg}),
    )
    resolved_model = str(getattr(chosen_engine, "model_name", model_name or cfg.hear.default_model))
    audio_sha = sha256_file(src_audio)
    cache_key = _pipeline_cache_key(audio_sha, chosen_engine.engine_name, resolved_model, lang, out_scr, script_text, clean_silence)
    target_out = Path(out_dir).expanduser().resolve() if out_dir else None

    if cache is not None and not clean_silence:
        cached = cache.get_json(cache_key, namespace="hear_analysis")
        if cached is not None:
            analysis = VoiceAnalysis.model_validate(cached)
            if target_out is not None:
                write_hear_reports(analysis, target_out)
            bus.emit("hear.done", {"cached": True, "words": len(analysis.words)})
            return analysis

    bus.emit("hear.progress", {"stage": "prep", "progress": 0.05})
    with tempfile.TemporaryDirectory(dir=str(ws.cache)) as tmp_str:
        work_path = Path(tmp_str)
        asr_wav, samples, audio_info = prepare_analysis_audio(src_audio, work_dir=work_path, gentle_asr_cleanup=cfg.hear.asr_gentle_cleanup)
        persist_wav = (target_out / f"{src_audio.stem}_16k_mono.wav") if target_out else (ws.cache / f"{audio_sha[:16]}_16k.wav")
        if asr_wav != persist_wav:
            persist_wav.parent.mkdir(parents=True, exist_ok=True)
            Path(audio_info.analysis_wav_path).replace(persist_wav)
            audio_info.analysis_wav_path = str(persist_wav)
            if not cfg.hear.asr_gentle_cleanup:
                asr_wav = persist_wav

        init_prompt = extract_initial_prompt(script_text) if script_text else None
        raw_tr = _transcribe_resumable(
            chosen_engine, asr_wav, samples, work_path, lang, init_prompt, cfg.hear.chunk_seconds, cfg.hear.overlap_seconds, cache, audio_sha, bus
        )
        guarded_tr, guard_warnings = apply_transcript_guards(raw_tr, samples=samples, sample_rate=SAMPLE_RATE, noise_floor_db=audio_info.noise_floor_db)
        for gw in guard_warnings:
            bus.emit("hear.warning", {"message": gw})

        asr_words = [
            Word(text=convert_output_script(rw.text, out_scr), start=round(rw.start, 4), end=round(max(rw.start + 0.02, rw.end), 4), confidence=round(rw.probability, 4), source="asr")
            for seg in guarded_tr.segments
            for rw in seg.words
        ]
        if script_text and script_text.strip():
            aligned_words, align_rep, explicit_ends = align_script_to_asr(script_text, asr_words, audio_duration=audio_info.duration, output_script=out_scr)
        else:
            aligned_words, align_rep, explicit_ends = asr_words, AlignmentReport(used_script=False), set()

        lang_info = LanguageInfo(
            detected_language=guarded_tr.language,
            confidence=guarded_tr.language_probability,
            output_script=out_scr,
            segment_languages=[SegmentLanguage(start=s.start, end=s.end, language=s.language, confidence=s.probability) for s in guarded_tr.segments],
        )
        clean_wav_dest = ((target_out or ws.output) / f"{src_audio.stem}_cleaned.wav") if clean_silence else None
        analysis = _enrich_downstream_stages(
            aligned_words, explicit_ends, samples, audio_info, lang_info, guarded_tr.engine, guarded_tr.model, align_rep, guard_warnings, clean_silence, clean_wav_dest
        )

    if cache is not None and not clean_silence:
        cache.put_json(cache_key, analysis.model_dump(mode="json"), namespace="hear_analysis")
    if target_out is not None:
        write_hear_reports(analysis, target_out)
    bus.emit("hear.done", {"cached": False, "words": len(analysis.words), "cuts": len(analysis.cut_candidates)})
    return analysis


def rebuild_analysis_with_corrections(
    analysis: VoiceAnalysis,
    corrections: dict[str, str],
    out_analysis_path: Path | str | None = None,
) -> VoiceAnalysis:
    """Apply word_id -> corrected_text edits and recompute prosody, sentences, beats, sections, cuts, and reports without ASR."""
    edited, changed_count = apply_word_corrections(analysis, corrections)
    wav_candidate = Path(edited.audio.analysis_wav_path) if edited.audio.analysis_wav_path else Path(edited.audio.source_path)
    samples = decode_pcm_float32(wav_candidate) if wav_candidate.is_file() else np.zeros(0, dtype=np.float32)

    rebuilt = _enrich_downstream_stages(
        edited.words,
        set(),
        samples,
        edited.audio,
        edited.language,
        edited.engine_used,
        edited.model_used,
        edited.alignment,
        [*edited.warnings, f"Applied {changed_count} manual word correction(s) via 'hear fix'."],
    )
    if out_analysis_path is not None:
        target = Path(out_analysis_path).expanduser().resolve()
        save_voice_analysis(rebuilt, target)
        (target.parent / "analysis.md").write_text(format_analysis_markdown(rebuilt), encoding="utf-8")
    return rebuilt
