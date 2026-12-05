"""Phase 2 'Kaan' (Hear) — Voiceover transcription, Hinglish alignment, acoustic prosody, and cut ranking."""

from daddykaido.hear.align import align_script_to_asr, apply_word_corrections, extract_initial_prompt
from daddykaido.hear.cleanup import (
    build_clean_audio_and_timemap,
    build_cleanup_commands_plan,
    detect_silences_and_breaths,
    tag_filler_words,
)
from daddykaido.hear.engines import (
    FakeSTTEngine,
    FasterWhisperEngine,
    GroqSTTEngine,
    RawSegment,
    RawTranscript,
    RawWord,
    STTEngine,
    WhisperCppEngine,
    build_engine_by_name,
    resolve_stt_engine,
)
from daddykaido.hear.guards import apply_transcript_guards, collapse_ngram_loops
from daddykaido.hear.hardware import HardwareProfile, detect_hardware
from daddykaido.hear.importer import ImportVoiceoverCommand
from daddykaido.hear.model_manager import MODEL_CATALOG, LocalModelInfo, ModelManager
from daddykaido.hear.models import (
    AlignmentReport,
    AnalysisStats,
    AudioAnalysisInfo,
    Beat,
    CutCandidate,
    LanguageInfo,
    Section,
    Sentence,
    TimeAnchor,
    TimeMap,
    VoiceAnalysis,
    Word,
)
from daddykaido.hear.pipeline import rebuild_analysis_with_corrections, run_hear_pipeline
from daddykaido.hear.prep import (
    decode_pcm_float32,
    measure_audio_metrics,
    merge_chunk_words,
    prepare_analysis_audio,
    split_audio_chunks,
    write_mono_wav16k,
)
from daddykaido.hear.prosody import analyze_prosody, build_intensity_curve_1s, populate_word_pauses
from daddykaido.hear.report import format_analysis_markdown, load_voice_analysis, save_voice_analysis, write_hear_reports
from daddykaido.hear.segment import (
    build_beats,
    build_sections,
    build_sentences,
    classify_pause,
    compute_analysis_stats,
    rank_cut_candidates,
)
from daddykaido.hear.translit import contains_devanagari, convert_output_script, devanagari_to_roman, phonetic_key

__all__ = [
    "AlignmentReport",
    "AnalysisStats",
    "AudioAnalysisInfo",
    "Beat",
    "CutCandidate",
    "FakeSTTEngine",
    "FasterWhisperEngine",
    "GroqSTTEngine",
    "HardwareProfile",
    "ImportVoiceoverCommand",
    "LanguageInfo",
    "LocalModelInfo",
    "MODEL_CATALOG",
    "ModelManager",
    "RawSegment",
    "RawTranscript",
    "RawWord",
    "STTEngine",
    "Section",
    "Sentence",
    "TimeAnchor",
    "TimeMap",
    "VoiceAnalysis",
    "WhisperCppEngine",
    "Word",
    "align_script_to_asr",
    "analyze_prosody",
    "apply_transcript_guards",
    "apply_word_corrections",
    "build_beats",
    "build_clean_audio_and_timemap",
    "build_cleanup_commands_plan",
    "build_engine_by_name",
    "build_intensity_curve_1s",
    "build_sections",
    "build_sentences",
    "classify_pause",
    "collapse_ngram_loops",
    "compute_analysis_stats",
    "contains_devanagari",
    "convert_output_script",
    "decode_pcm_float32",
    "detect_hardware",
    "detect_silences_and_breaths",
    "devanagari_to_roman",
    "extract_initial_prompt",
    "format_analysis_markdown",
    "load_voice_analysis",
    "measure_audio_metrics",
    "merge_chunk_words",
    "phonetic_key",
    "populate_word_pauses",
    "prepare_analysis_audio",
    "rank_cut_candidates",
    "rebuild_analysis_with_corrections",
    "resolve_stt_engine",
    "run_hear_pipeline",
    "save_voice_analysis",
    "split_audio_chunks",
    "tag_filler_words",
    "write_hear_reports",
    "write_mono_wav16k",
]
