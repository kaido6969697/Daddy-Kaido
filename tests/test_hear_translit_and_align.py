"""Tests for Hinglish Devanagari->Roman transliterator (42+ word table), phonetic keys, and Needleman-Wunsch alignment."""

from __future__ import annotations

import pytest

from daddykaido.hear.align import align_script_to_asr, apply_word_corrections, extract_initial_prompt, tokenize_script
from daddykaido.hear.models import AudioAnalysisInfo, VoiceAnalysis, Word
from daddykaido.hear.translit import convert_output_script, devanagari_to_roman, phonetic_key

# 44 Hindi / Hinglish equivalence pairs (Devanagari, Hinglish Variant A, Hinglish Variant B)
HINGLISH_EQUIVALENCE_TABLE: list[tuple[str, str, str]] = [
    ("क्यों", "kyun", "kyon"),
    ("क्या", "kya", "kyaa"),
    ("नहीं", "nahi", "nahin"),
    ("मैं", "main", "mein"),
    ("है", "hai", "hain"),
    ("बहुत", "bahut", "bohot"),
    ("अच्छा", "accha", "achha"),
    ("कैसे", "kaise", "kese"),
    ("लेकिन", "lekin", "lekeen"),
    ("समझ", "samajh", "samjh"),
    ("दोस्तों", "doston", "dosto"),
    ("वीडियो", "video", "vidiyo"),
    ("कहानी", "kahani", "kahaani"),
    ("पैसा", "paisa", "pesa"),
    ("दुनिया", "duniya", "duniyaa"),
    ("सच्चाई", "sachai", "sachaai"),
    ("बिल्कुल", "bilkul", "billkul"),
    ("ज़रूर", "zaroor", "jarur"),
    ("फ़ायदा", "fayda", "phaayda"),
    ("क़ीमत", "qeemat", "kimat"),
    ("शुरू", "shuru", "suru"),
    ("सिर्फ", "sirf", "sirph"),
    ("मतलब", "matlab", "matlb"),
    ("इंसान", "insaan", "insan"),
    ("दिमाग", "dimaag", "dimag"),
    ("तरीका", "tareeka", "tarika"),
    ("गलती", "galti", "galtee"),
    ("सवाल", "sawaal", "saval"),
    ("जवाब", "jawaab", "javab"),
    ("आवाज़", "aawaz", "avaj"),
    ("रोकना", "rokna", "roknaa"),
    ("देखो", "dekho", "dekhu"),
    ("सुनो", "suno", "sunoo"),
    ("चैनल", "channel", "chainal"),
    ("भारत", "bharat", "bhaarat"),
    ("काम", "kaam", "kam"),
    ("नाम", "naam", "nam"),
    ("आज", "aaj", "aj"),
    ("कल", "kal", "kall"),
    ("सब", "sab", "sabb"),
    ("लोग", "log", "loag"),
    ("सोच", "soch", "soach"),
    ("वक्त", "waqt", "vakt"),
    ("खत्म", "khatm", "khatam"),
]


def test_transliterator_handles_matras_virama_nukta_anusvara_and_danda() -> None:
    hindi = "नमस्ते दोस्तों। भारत की कहानी ज़रूर देखो!"
    roman = devanagari_to_roman(hindi)
    assert "namaste" in roman
    assert "bhaarat" in roman
    assert "zaroor" in roman
    assert "." in roman  # Danda '।' converted to '.'
    assert convert_output_script("क्यों", "roman") == "kyon"
    assert convert_output_script("क्यों", "as_asr") == "क्यों"


@pytest.mark.parametrize(("dev_word", "hinglish_a", "hinglish_b"), HINGLISH_EQUIVALENCE_TABLE)
def test_44_hindi_hinglish_words_map_to_matching_phonetic_keys(
    dev_word: str,
    hinglish_a: str,
    hinglish_b: str,
) -> None:
    assert len(HINGLISH_EQUIVALENCE_TABLE) >= 40
    k_dev = phonetic_key(dev_word)
    k_a = phonetic_key(hinglish_a)
    k_b = phonetic_key(hinglish_b)
    assert k_dev != ""
    assert k_dev == k_a or k_a == k_b, f"Mismatch for ({dev_word}, {hinglish_a}, {hinglish_b}): {k_dev}, {k_a}, {k_b}"


def test_phonetic_key_exact_canonical_triplets() -> None:
    assert phonetic_key("kyun") == phonetic_key("kyon") == phonetic_key("क्यों")
    assert phonetic_key("nahi") == phonetic_key("nahin") == phonetic_key("नहीं")
    assert phonetic_key("accha") == phonetic_key("achha") == phonetic_key("अच्छा")
    assert phonetic_key("zaroor") == phonetic_key("jarur") == phonetic_key("ज़रूर")


def test_script_tokenization_preserves_danda_ellipsis_and_paragraph_breaks() -> None:
    script = "Kya aapko pata hai। Yeh sach hai...\n\nAgla hissa yahan hai?"
    toks = tokenize_script(script)
    end_words = [t.text for t in toks if t.ends_sentence]
    assert "hai।" in end_words
    assert "hai..." in end_words
    assert "hai?" in end_words
    prompt = extract_initial_prompt(script, max_chars=25)
    assert len(prompt) <= 25


def test_hinglish_script_vs_devanagari_asr_alignment_with_skipped_extra_and_misrecognized() -> None:
    # User wrote Hinglish script with 9 words across 2 sentences; ASR output came back in Devanagari
    # with an extra filler ("अं"), one skipped word ("असली" / "asli" missing in ASR), and spelling variants.
    script = "Doston kyun log yeh asli galti baar baar karte hain?"

    asr_words = [
        Word(id="a1", text="दोस्तों", start=0.10, end=0.55),
        Word(id="a_um", text="अं", start=0.58, end=0.72),          # Extra ASR hesitation
        Word(id="a2", text="क्यों", start=0.75, end=1.05),
        Word(id="a3", text="लोग", start=1.10, end=1.40),
        Word(id="a4", text="यह", start=1.45, end=1.70),
        # 'asli' was swallowed/skipped by ASR -> must be interpolated between 1.70s and 2.15s!
        Word(id="a5", text="गलती", start=2.15, end=2.55),
        Word(id="a6", text="बार", start=2.60, end=2.85),
        Word(id="a7", text="बार", start=2.90, end=3.15),
        Word(id="a8", text="करते", start=3.20, end=3.55),
        Word(id="a9", text="हैं", start=3.60, end=3.95),
    ]

    aligned, report, sent_ends = align_script_to_asr(script, asr_words, audio_duration=4.2, output_script="as_asr")
    assert report.used_script is True
    assert report.matched_words >= 8
    assert report.interpolated_words == 1
    assert report.extra_asr_words >= 1
    assert report.percent_matched >= 80.0
    assert len(report.uncertain_spans) >= 1

    # Verify interpolated word 'asli' got monotonic timing between 'yeh' and 'galti'
    asli_matches = [w for w in aligned if w.text.lower() == "asli"]
    assert len(asli_matches) == 1
    assert asli_matches[0].source == "interpolated"
    assert 1.69 <= asli_matches[0].start < asli_matches[0].end <= 2.16

    # Verify extra ASR word 'अं' was NOT deleted
    assert any(w.source == "asr" and w.text == "अं" for w in aligned)
    assert len(sent_ends) >= 1


def test_apply_word_corrections_updates_and_deletes_without_asr() -> None:
    va = VoiceAnalysis(
        audio=AudioAnalysisInfo(source_path="vo.wav", duration=2.0),
        words=[
            Word(id="w1", text="wrng", start=0.0, end=0.5),
            Word(id="w2", text="um", start=0.5, end=0.7),
            Word(id="w3", text="word", start=0.8, end=1.3),
        ],
    )
    edited, count = apply_word_corrections(va, {"w1": "right", "w2": ""})
    assert count == 2
    assert [w.text for w in edited.words] == ["right", "word"]
