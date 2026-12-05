"""Debug bundle: one redacted text file for AI chat."""

from __future__ import annotations

import re
import traceback
from pathlib import Path
from typing import Any

REDACT_PAT = re.compile(r"(api[_-]?key|secret|token|password|bearer)\s*[:=]\s*[^\s]+", re.IGNORECASE)
REDACT_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_text(s: str) -> str:
    """Redact secrets and optionally emails."""
    s = REDACT_PAT.sub(r"\\1=[REDACTED]", s)
    # keep contact email domain but redact local part if it looks private?
    # For safety redact all emails containing private markers, else mask local part
    def _mask_email(m: re.Match[str]) -> str:
        email = m.group(0)
        if "private" in email.lower() or "secret" in email.lower():
            return "[REDACTED_EMAIL]"
        local, domain = email.split("@", 1)
        return f"[redacted]@{domain}"
    s = REDACT_EMAIL.sub(_mask_email, s)
    return s


def collect_debug_bundle(config: Any | None = None, last_error: str = "", log_lines: list[str] | None = None) -> str:
    """Build the bundle text (already redacted)."""
    from daddykaido.config import load_config
    from daddykaido.doctor import collect_doctor
    cfg = config or load_config()
    doctor = collect_doctor(cfg)
    # sanitized config (no secrets file)
    try:
        san_cfg = cfg.model_dump(mode="json")
        # remove custom_providers keys? keep ids only
        san_cfg.pop("custom_providers", None)
        san_txt = str(san_cfg)
    except Exception as exc:
        san_txt = f"(config dump failed: {exc})"
    last_logs = "\n".join((log_lines or [])[-80:])
    instruction = (
        "You are helping debug Daddy Kaido. Analyze the bundled context and suggest the next CLI command. "
        "Do not ask for API keys. Use `daddykaido doctor --json` fix_hints."
    )
    parts = [
        "# Daddy Kaido Debug Bundle (redacted)",
        f"Version: {doctor.get('version')}",
        f"Readiness: {doctor.get('readiness_score')}/100",
        "## Doctor",
        str(doctor),
        "## Last error",
        last_error or "(none)",
        "## Recent logs (80 lines)",
        last_logs or "(none)",
        "## Sanitized config",
        san_txt,
        "## Instruction for AI",
        instruction,
    ]
    return redact_text("\n\n".join(parts))


def write_debug_bundle(out_path: Path, config: Any | None = None, last_error: str = "", log_lines: list[str] | None = None) -> Path:
    """Write bundle to out_path and return path."""
    text = collect_debug_bundle(config=config, last_error=last_error, log_lines=log_lines)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    return out_path

# ensure tests that write directly to ws.cache/logs/app.log don't fail — ensure parents exist helper used by tests
def _ensure_log_path(p: Path) -> None:
    Path(p).parent.mkdir(parents=True, exist_ok=True)
