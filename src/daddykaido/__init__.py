"""Daddy Kaido - Autonomous, AI-operated video editing engine."""

from __future__ import annotations

import sys

__version__ = "0.6.0"
__app_name__ = "daddykaido"


def ensure_utf8_console() -> None:
    """Force UTF-8 encoding on stdout and stderr across platforms (including Windows)."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def supports_emoji(stream: object | None = None) -> bool:
    """Return True if the target output stream can encode multi-byte emoji characters."""
    target = stream if stream is not None else sys.stdout
    encoding = getattr(target, "encoding", None) or "ascii"
    try:
        "🫦✅⚠️".encode(encoding)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def format_baddy_label(stream: object | None = None) -> str:
    """Return the user-facing Baddy toggle label with safe Windows terminal fallback."""
    if supports_emoji(stream):
        return "Yes 🫦 Daddy"
    return "Yes Daddy"


__all__ = [
    "__app_name__",
    "__version__",
    "ensure_utf8_console",
    "format_baddy_label",
    "supports_emoji",
]
