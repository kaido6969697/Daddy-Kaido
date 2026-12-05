"""Rich console logging and structured JSON-lines file logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from rich.console import Console
from rich.logging import RichHandler

from daddykaido import ensure_utf8_console

_BEARER_PATTERN = re.compile(r"(Bearer\s+)([A-Za-z0-9._\-]{8,})", re.IGNORECASE)
_COMMON_KEY_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bnvapi-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bcsk-[A-Za-z0-9_\-]{16,}\b"),
]
_SENSITIVE_DICT_KEYS = {
    "api_key",
    "apikey",
    "secret",
    "token",
    "password",
    "authorization",
    "x-api-key",
    "key",
}


def mask_secret_value(secret: str) -> str:
    """Mask a secret showing at most first 4 and last 2 characters, or '***' if short."""
    clean = secret.strip()
    if len(clean) <= 8:
        return "***REDACTED***"
    return f"{clean[:4]}...{clean[-2:]}"


class SecretRedactor:
    """Stateless/instance-scoped secret scrubber ensuring API keys never enter logs."""

    def __init__(self, known_secrets: Iterable[str] | None = None) -> None:
        self._secrets: list[str] = []
        if known_secrets:
            self.register_secrets(known_secrets)

    def register_secrets(self, secrets: Iterable[str]) -> None:
        """Register exact secret strings to be scrubbed whenever they appear."""
        for item in secrets:
            if item and len(item.strip()) >= 6 and item.strip() not in self._secrets:
                self._secrets.append(item.strip())

    def scrub_text(self, text: str) -> str:
        """Replace known secrets and recognizable API token formats in text."""
        if not text:
            return text
        result = text
        for secret in self._secrets:
            if secret in result:
                result = result.replace(secret, mask_secret_value(secret))
        result = _BEARER_PATTERN.sub(lambda m: f"{m.group(1)}***REDACTED***", result)
        for pattern in _COMMON_KEY_PATTERNS:
            result = pattern.sub("***REDACTED***", result)
        return result

    def scrub_value(self, value: Any) -> Any:
        """Recursively scrub strings, dicts, and sequences."""
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                key_str = str(k)
                if key_str.lower() in _SENSITIVE_DICT_KEYS and isinstance(v, str) and v:
                    cleaned[key_str] = mask_secret_value(v)
                else:
                    cleaned[key_str] = self.scrub_value(v)
            return cleaned
        if isinstance(value, (list, tuple)):
            return [self.scrub_value(item) for item in value]
        return value


class RedactingFilter(logging.Filter):
    """Logging filter that scrubs messages, args, and structured extra data in place."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self.redactor.scrub_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = self.redactor.scrub_value(record.args)
            elif isinstance(record.args, tuple):
                record.args = tuple(self.redactor.scrub_value(a) for a in record.args)
        structured = getattr(record, "structured", None)
        if structured is not None:
            record.structured = self.redactor.scrub_value(structured)
        return True


class JsonLinesFileHandler(logging.FileHandler):
    """File handler writing one UTF-8 JSON object per log record."""

    def __init__(self, filename: Path, redactor: SecretRedactor) -> None:
        filename.parent.mkdir(parents=True, exist_ok=True)
        super().__init__(str(filename), mode="a", encoding="utf-8")
        self.redactor = redactor

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.redactor.scrub_text(record.getMessage())
            payload: dict[str, Any] = {
                "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "message": message,
            }
            structured = getattr(record, "structured", None)
            if isinstance(structured, dict):
                payload["data"] = self.redactor.scrub_value(structured)
            if record.exc_info and record.exc_info[1] is not None:
                payload["exception"] = self.redactor.scrub_text(
                    self.formatter.formatException(record.exc_info)
                    if self.formatter
                    else str(record.exc_info[1])
                )
            line = json.dumps(payload, ensure_ascii=False, default=str)
            self.stream.write(line + self.terminator)
            self.flush()
        except Exception:
            self.handleError(record)


def setup_logging(
    log_dir: Path | None = None,
    level: str = "INFO",
    known_secrets: Iterable[str] | None = None,
    console_output: bool = True,
    logger_name: str = "daddykaido",
) -> tuple[logging.Logger, SecretRedactor]:
    """Configure and return the Daddy Kaido logger and its SecretRedactor instance."""
    ensure_utf8_console()
    redactor = SecretRedactor(known_secrets=known_secrets)
    redacting_filter = RedactingFilter(redactor)

    logger = logging.getLogger(logger_name)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)
    logger.propagate = False

    for existing in list(logger.handlers):
        existing.close()
        logger.removeHandler(existing)
    for existing_filter in list(logger.filters):
        logger.removeFilter(existing_filter)

    logger.addFilter(redacting_filter)

    if console_output:
        console = Console(stderr=True, legacy_windows=False)
        rich_handler = RichHandler(
            console=console,
            show_time=False,
            show_path=False,
            markup=False,
            rich_tracebacks=False,
        )
        rich_handler.setLevel(numeric_level)
        rich_handler.addFilter(redacting_filter)
        logger.addHandler(rich_handler)

    if log_dir is not None:
        log_file = Path(log_dir) / "daddykaido.jsonl"
        json_handler = JsonLinesFileHandler(log_file, redactor=redactor)
        json_handler.setLevel(logging.DEBUG)
        json_handler.addFilter(redacting_filter)
        logger.addHandler(json_handler)

    return logger, redactor
