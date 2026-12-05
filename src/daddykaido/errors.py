"""Structured, JSON-serializable exception hierarchy for Daddy Kaido."""

from __future__ import annotations

import json
from typing import Any


class DaddyKaidoError(Exception):
    """Base exception for all Daddy Kaido errors with human-readable message and fix_hint."""

    error_code: str = "DADDY_KAIDO_ERROR"

    def __init__(
        self,
        message: str,
        fix_hint: str = "Check the documentation or run 'daddykaido doctor' to diagnose.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message: str = message
        self.fix_hint: str = fix_hint
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Serialize the error into a plain JSON-compatible dictionary."""
        return {
            "error_type": self.__class__.__name__,
            "error_code": self.error_code,
            "message": self.message,
            "fix_hint": self.fix_hint,
            "details": self.details,
        }

    def to_json(self, indent: int | None = None) -> str:
        """Serialize the error directly to a JSON string."""
        return json.dumps(self.to_dict(), indent=indent, default=str)

    def __str__(self) -> str:
        return f"{self.message} (Hint: {self.fix_hint})"


class ConfigError(DaddyKaidoError):
    """Raised when configuration loading, parsing, or validation fails."""

    error_code = "CONFIG_ERROR"


class ProjectError(DaddyKaidoError):
    """Raised when reading, saving, migrating, or manipulating a project fails."""

    error_code = "PROJECT_ERROR"


class ValidationError(DaddyKaidoError):
    """Raised when project schema or timeline validation detects invalid state."""

    error_code = "VALIDATION_ERROR"


class CommandError(DaddyKaidoError):
    """Raised when a timeline editing command cannot execute or roll back."""

    error_code = "COMMAND_ERROR"


class PluginError(DaddyKaidoError):
    """Raised when a plugin manifest or entry module is invalid or incompatible."""

    error_code = "PLUGIN_ERROR"


class SkillError(DaddyKaidoError):
    """Raised when a skill markdown file or front matter cannot be loaded."""

    error_code = "SKILL_ERROR"


class MediaError(DaddyKaidoError):
    """Raised when FFmpeg, ffprobe, media probing, or rendering fails."""

    error_code = "MEDIA_ERROR"


class LLMError(DaddyKaidoError):
    """Raised when an LLM request, provider lookup, or vault operation fails."""

    error_code = "LLM_ERROR"


class AllProvidersFailed(LLMError):
    """Raised when Baddy cannot fulfill a request across any configured LLM provider."""

    error_code = "ALL_PROVIDERS_FAILED"

    def __init__(
        self,
        message: str,
        provider_errors: list[dict[str, Any]] | None = None,
        fix_hint: str = (
            "Add at least one working API key via 'daddykaido providers add-key' "
            "or check provider status with 'daddykaido hub'."
        ),
    ) -> None:
        self.provider_errors: list[dict[str, Any]] = provider_errors or []
        super().__init__(
            message=message,
            fix_hint=fix_hint,
            details={"provider_errors": self.provider_errors},
        )


class HuntError(DaddyKaidoError):
    """Base exception for Phase 4 Asset Hunter operations."""

    error_code = "HUNT_ERROR"


class SourceError(HuntError):
    """Raised when an asset source API fails, lacks credentials, or returns an invalid payload."""

    error_code = "SOURCE_ERROR"


class LicenseError(HuntError):
    """Raised when a license violates policy or required attribution/author metadata is missing."""

    error_code = "LICENSE_ERROR"


class RateLimitError(HuntError):
    """Raised when a source rate limit or quota budget is exhausted."""

    error_code = "RATE_LIMIT_ERROR"


class RenderError(DaddyKaidoError):
    """Raised when Phase 5 segment rendering, filtergraph building, assembly, or audio mastering fails."""

    error_code = "RENDER_ERROR"


class QCError(RenderError):
    """Raised when a rendered video fails mandatory Phase 5 automatic quality-control gates."""

    error_code = "QC_ERROR"


class QAError(DaddyKaidoError):
    """Raised when Phase 6 'Aankhein' inspection, snapshot, budget, or release gating fails."""

    error_code = "QA_ERROR"


class NoVisionProviderError(LLMError):
    """Raised when a vision-requiring LLMRequest has no eligible vision-capable provider."""

    error_code = "NO_VISION_PROVIDER"


