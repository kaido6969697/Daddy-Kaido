"""Pure-Python rule-based Devanagari <-> Hinglish Romanizer and phonetic_key normalizer."""

from __future__ import annotations

import re
import unicodedata

NUKTA = "\u093c"
VIRAMA = "\u094d"
ANUSVARA = "\u0902"
CHANDRABINDU = "\u0901"
VISARGA = "\u0903"

INDEPENDENT_VOWELS: dict[str, str] = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
}

MATRAS: dict[str, str] = {
    "\u093e": "aa", "\u093f": "i", "\u0940": "ee", "\u0941": "u", "\u0942": "oo", "\u0943": "ri",
    "\u0947": "e", "\u0948": "ai", "\u094b": "o", "\u094c": "au", "\u0949": "o", "\u0945": "e",
}

CONSONANTS: dict[str, str] = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
}

NUKTA_CONSONANTS: dict[str, str] = {
    "क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f",
}
PRECOMBINED_NUKTA: dict[str, str] = {
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
}
DEVANAGARI_DIGITS: dict[str, str] = {
    "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
    "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
}
LABIAL_STOPS = {"प", "फ", "ब", "भ", "म"}


def contains_devanagari(text: str) -> bool:
    """Return True if text contains any Unicode Devanagari character (U+0900..U+097F)."""
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def _transliterate_single_token(token: str) -> str:
    """Convert one Devanagari token into natural Hinglish Roman script."""
    norm = unicodedata.normalize("NFC", token)
    units: list[tuple[str, str]] = []
    i, n = 0, len(norm)

    while i < n:
        ch = norm[i]
        if ch in PRECOMBINED_NUKTA:
            units.append(("cons", PRECOMBINED_NUKTA[ch]))
            i += 1
        elif ch in CONSONANTS:
            if i + 1 < n and norm[i + 1] == NUKTA:
                units.append(("cons", NUKTA_CONSONANTS.get(ch, CONSONANTS[ch])))
                i += 2
            else:
                units.append(("cons", CONSONANTS[ch]))
                i += 1
        elif ch in INDEPENDENT_VOWELS:
            units.append(("vowel", INDEPENDENT_VOWELS[ch]))
            i += 1
        elif ch in MATRAS:
            units.append(("matra", MATRAS[ch]))
            i += 1
        elif ch == VIRAMA:
            units.append(("virama", ""))
            i += 1
        elif ch in (ANUSVARA, CHANDRABINDU):
            next_ch = norm[i + 1] if i + 1 < n else ""
            nasal = "m" if (ch == ANUSVARA and next_ch in LABIAL_STOPS) else "n"
            units.append(("nasal", nasal))
            i += 1
        elif ch == VISARGA:
            units.append(("other", "h"))
            i += 1
        elif ch in ("।", "॥"):
            units.append(("punct", "."))
            i += 1
        elif ch in DEVANAGARI_DIGITS:
            units.append(("other", DEVANAGARI_DIGITS[ch]))
            i += 1
        else:
            units.append(("other", ch))
            i += 1

    total_u = len(units)
    last_word_unit = next(
        (u_i for u_i in range(total_u - 1, -1, -1) if units[u_i][0] in ("cons", "vowel", "matra", "virama", "nasal")),
        -1,
    )
    chars: list[str] = []
    for idx, (kind, val) in enumerate(units):
        if kind == "cons":
            chars.append(val)
            next_kind = units[idx + 1][0] if idx + 1 < total_u else "end"
            if next_kind not in ("matra", "virama") and not (idx == last_word_unit and total_u > 1):
                chars.append("a")
        elif kind != "virama":
            chars.append(val)
    return "".join(chars)


def devanagari_to_roman(text: str) -> str:
    """Transliterate Devanagari spans into Hinglish Roman script while preserving English words & punctuation."""
    if not text:
        return ""
    out: list[str] = []
    for tok in re.split(r"(\s+)", text):
        if not tok or tok.isspace():
            out.append(tok)
        elif contains_devanagari(tok) or "।" in tok or "॥" in tok:
            out.append(_transliterate_single_token(tok))
        else:
            out.append(tok)
    return "".join(out)


def convert_output_script(text: str, output_script: str = "as_asr") -> str:
    """Format word/segment text according to output_script ('as_asr' | 'roman' | 'devanagari')."""
    return devanagari_to_roman(text) if output_script == "roman" else text


_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_CANONICAL_HINGLISH_ALIASES: dict[str, str] = {
    "kyun": "kyon", "kyu": "kyon", "kyaa": "kya",
    "hain": "hai", "he": "hai", "hein": "hai",
    "mein": "main", "mai": "main", "me": "main",
    "nahin": "nahi", "nhi": "nahi", "nahee": "nahi",
    "aur": "or", "bahut": "bohot", "bohat": "bohot", "bhot": "bohot",
    "yeh": "ye", "yah": "ye", "woh": "wo", "vo": "wo", "vah": "wo", "wah": "wo",
    "kuchh": "kuch", "mujhe": "mujhko", "video": "vidiyo",
}


def phonetic_key(word: str) -> str:
    """Compute a script-agnostic Hinglish/English phonetic key so 'kyun', 'kyon', and 'क्यों' collide identically."""
    if not word:
        return ""
    clean = _NON_ALNUM_RE.sub("", devanagari_to_roman(word).lower().strip())
    if not clean or clean.isdigit():
        return clean

    s = _CANONICAL_HINGLISH_ALIASES.get(clean, clean)
    for src, dst in (
        ("chh", "ch"), ("sh", "s"), ("ph", "f"), ("w", "v"), ("q", "k"), ("z", "j"),
        ("aa", "a"), ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"),
        ("au", "o"), ("ou", "o"), ("ai", "a"), ("ei", "e"),
    ):
        s = s.replace(src, dst)

    s = re.sub(r"^k(y[ou])n?$", "kyon", s)
    if len(s) > 3 and re.search(r"[aeiou]n$", s):
        s = s[:-1]

    dedup: list[str] = []
    for ch in s:
        if not dedup or dedup[-1] != ch:
            dedup.append(ch)
    s = "".join(dedup).replace("chch", "ch").replace("khkh", "kh").replace("thth", "th")

    if len(s) > 3 and s.endswith("ah"):
        s = s[:-2]
    elif len(s) > 3 and s.endswith("a"):
        s = s[:-1]

    # Collapse medial unstressed vowels ('a', 'e', 'o', 'u') after the first vowel for consonant-skeleton Hinglish matching
    if len(s) >= 4:
        first_v = next((idx for idx, c in enumerate(s) if c in "aeiou"), -1)
        if 0 <= first_v < len(s) - 2:
            head = s[: first_v + 1]
            mid = "".join(c for c in s[first_v + 1 : -1] if c not in "aeou")
            s = head + mid + s[-1].replace("o", "u")
    return s
