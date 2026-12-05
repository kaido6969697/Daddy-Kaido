"""Single centralized FFmpeg escaping utility for filter values, drawtext, ASS paths, concat lists, and Windows paths.

Follows FFmpeg's multi-level `av_escape` / `av_get_token` specification:
- Level A (filtergraph description parser): `\\`, `:`, `,`, `;`, `[`, `]`, `'` + leading/trailing spaces
- Level B (filter option key=value parser): `\\`, `:`, `'` + leading/trailing spaces
- Level C (`drawtext` internal macro parser): `\\`, `%`, `:`, `'`
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath


def _escape_level(text: str, special_chars: str, escape_edges: bool = False) -> str:
    """Backslash-escape one FFmpeg `av_get_token` parser level deterministically."""
    out: list[str] = []
    for ch in text:
        if ch in special_chars:
            out.append("\\" + ch)
        else:
            out.append(ch)
    res = "".join(out)
    if escape_edges:
        if res.startswith(" "):
            res = "\\" + res
        if res.endswith(" ") and not res.endswith("\\ "):
            res = res[:-1] + "\\ "
    return res


def normalize_ffmpeg_path_slashes(path: Path | str) -> str:
    """Convert OS/Windows backslashes (`C:\\dir\\file.ass`) into forward slashes (`C:/dir/file.ass`)."""
    raw = str(path)
    if "\\" in raw:
        return PureWindowsPath(raw).as_posix()
    return raw


def escape_filter_value(value: str | int | float) -> str:
    """Escape a generic FFmpeg filter option value (`key=<escaped>`) through option + filtergraph levels.

    Safe for arithmetic expressions (`crop=x=...`, `volume=...`), colors, curve strings, and labels
    containing commas (`min(a,b)`), colons, semicolons, brackets, quotes, or spaces.
    """
    raw = str(value)
    lvl_b = _escape_level(raw, "\\:'", escape_edges=True)
    return _escape_level(lvl_b, "\\:,;[]'", escape_edges=True)


def escape_drawtext_text(text: str) -> str:
    """Escape arbitrary UTF-8 / Devanagari / punctuation / multiline strings for `drawtext=text=...`.

    Applies all 3 FFmpeg parser levels (`drawtext` internal `%`/`:` -> option parser -> filtergraph parser).
    """
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    lvl_c = _escape_level(norm, "\\%:'", escape_edges=False)
    lvl_b = _escape_level(lvl_c, "\\:'", escape_edges=True)
    return _escape_level(lvl_b, "\\:,;[]'", escape_edges=True)


def escape_filter_path(path: Path | str) -> str:
    """Escape a file or directory path for FFmpeg filters (`ass=filename=...`, `lut3d=file=...`, `drawtext=fontfile=...`).

    Converts Windows backslashes (`C:\\dir\\sub.ass` -> `C:/dir/sub.ass`) and escapes drive-letter colons,
    spaces, apostrophes, commas, semicolons, and brackets across both option and filtergraph levels.
    """
    posix_str = normalize_ffmpeg_path_slashes(path)
    lvl_b = _escape_level(posix_str, "\\:'", escape_edges=True)
    return _escape_level(lvl_b, "\\:,;[]'", escape_edges=True)


def escape_ass_text(text: str) -> str:
    """Escape dialogue display text for an `.ass` (SubStation Alpha v4+) subtitle event line.

    Preserves Unicode/Devanagari while escaping ASS override braces `{` / `}` and converting newlines to `\\N`.
    """
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    safe = norm.replace("{", "\\{").replace("}", "\\}")
    return safe.replace("\n", "\\N")


def escape_concat_demuxer_path(path: Path | str) -> str:
    """Format a `file '...'` line for FFmpeg's `-f concat -safe 0` demuxer text manifest."""
    posix_str = normalize_ffmpeg_path_slashes(path)
    safe = posix_str.replace("'", "'\\''")
    return f"file '{safe}'"
