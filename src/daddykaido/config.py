"""Configuration loader, environment overrides, and workspace setup."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError, field_validator

from daddykaido.errors import ConfigError
from daddykaido.hunt.models import HuntConfig
from daddykaido.qa.config_models import QAConfig
from daddykaido.render.config_models import RenderConfig

DEFAULT_PRIORITY_ORDER: list[str] = [
    "groq", "cerebras", "google_ai_studio", "openrouter", "mistral", "nvidia_nim",
    "github_models", "sambanova", "together", "deepinfra", "fireworks", "cohere", "huggingface", "ollama",
]


class CustomProviderConfig(BaseModel):
    """User-defined custom OpenAI-compatible provider entry."""

    id: str
    name: str
    base_url: str
    default_model: str = ""
    key_env_var: str = ""
    trains_on_data: Literal["true", "false", "unknown"] = "unknown"
    requires_card: Literal["true", "false", "unknown"] = "unknown"
    local: bool = False
    capabilities: list[str] = Field(default_factory=lambda: ["json"])
    max_images: int = Field(default=0, ge=0, le=32)


class BaddyConfig(BaseModel):
    """Configuration for 'Baddy', the automatic multi-provider LLM failover engine."""

    enabled: bool = True
    mode: Literal["priority", "fastest"] = "priority"
    priority_order: list[str] = Field(default_factory=lambda: list(DEFAULT_PRIORITY_ORDER))
    hedge_after_ms: int = Field(default=2000, ge=50, le=120000)
    never_stop: bool = True
    privacy_mode: bool = False


class HearConfig(BaseModel):
    """Configuration for Phase 2 'Kaan' (Hear) speech-to-text and prosody pipeline."""

    default_engine: str = "faster_whisper"
    fallback_order: list[str] = Field(
        default_factory=lambda: ["faster_whisper", "whisper_cpp", "groq", "fake"]
    )
    default_model: str = "small"
    language: str = "auto"
    output_script: Literal["as_asr", "roman", "devanagari"] = "as_asr"
    chunk_seconds: float = Field(default=300.0, gt=5.0)
    overlap_seconds: float = Field(default=2.0, ge=0.0)
    asr_gentle_cleanup: bool = False
    models_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/models"))
    whisper_cpp_bin: str = "whisper-cli"

    @field_validator("models_dir", mode="before")
    @classmethod
    def _expand_models_dir(cls, value: Any) -> Path:
        if isinstance(value, (str, Path)):
            return Path(value).expanduser()
        raise ValueError(f"Expected path, got {type(value).__name__}")


class WorkspacePaths(BaseModel):
    """Resolved workspace subdirectories guaranteed to exist on disk."""

    root: Path
    projects: Path
    cache: Path
    assets: Path
    output: Path
    logs: Path
    models: Path


class AppConfig(BaseModel):
    """Root application configuration model."""

    workspace_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/workspace"))
    user_plugins_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/plugins"))
    user_skills_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/skills"))
    user_styles_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/styles"))
    user_prompts_dir: Path = Field(default_factory=lambda: Path("~/.daddykaido/prompts"))
    providers_file: Path | None = None
    secrets_file: Path = Field(default_factory=lambda: Path("~/.daddykaido/secrets.yaml"))
    sqlite_path: Path | None = None
    contact: str = "opensource@daddykaido.local"
    monetized: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    default_provider: str = "groq"
    default_model: str = ""
    disabled_providers: list[str] = Field(default_factory=list)
    custom_providers: list[CustomProviderConfig] = Field(default_factory=list)

    baddy: BaddyConfig = Field(default_factory=BaddyConfig)
    hear: HearConfig = Field(default_factory=HearConfig)
    hunt: HuntConfig = Field(default_factory=HuntConfig)
    render: RenderConfig = Field(default_factory=RenderConfig)
    qa: QAConfig = Field(default_factory=QAConfig)

    @field_validator(
        "workspace_dir", "user_plugins_dir", "user_skills_dir", "user_styles_dir", "user_prompts_dir", "secrets_file", mode="before"
    )
    @classmethod
    def _expand_path(cls, value: Any) -> Path:
        if isinstance(value, (str, Path)):
            return Path(value).expanduser()
        raise ValueError(f"Expected path string, got {type(value).__name__}")

    @field_validator("providers_file", "sqlite_path", mode="before")
    @classmethod
    def _expand_optional_path(cls, value: Any) -> Path | None:
        if value is None or value == "":
            return None
        if isinstance(value, (str, Path)):
            return Path(value).expanduser()
        raise ValueError(f"Expected optional path, got {type(value).__name__}")

    def ensure_workspace(self) -> WorkspacePaths:
        """Create workspace directories (projects, cache, assets, output, logs, models) if needed."""
        root = self.workspace_dir.expanduser().resolve()
        models_path = self.hear.models_dir.expanduser().resolve()
        paths = WorkspacePaths(
            root=root,
            projects=root / "projects",
            cache=root / "cache",
            assets=root / "assets",
            output=root / "output",
            logs=root / "logs",
            models=models_path,
        )
        try:
            for folder in (
                paths.root, paths.projects, paths.cache, paths.assets,
                paths.output, paths.logs, paths.models,
                self.user_plugins_dir.expanduser().resolve(),
                self.user_skills_dir.expanduser().resolve(),
            ):
                folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigError(
                f"Cannot create workspace directories under '{root}': {exc}",
                fix_hint="Set DK_WORKSPACE_DIR to a writable folder path.",
            ) from exc
        return paths

    def resolved_sqlite_path(self) -> Path:
        """Return path to the SQLite database inside the workspace."""
        if self.sqlite_path is not None:
            return self.sqlite_path.expanduser().resolve()
        return self.workspace_dir.expanduser().resolve() / "daddykaido.sqlite3"


def _parse_env_scalar(raw: str) -> Any:
    lowered = raw.strip().lower()
    if lowered in ("true", "1", "yes", "on"):
        return True
    if lowered in ("false", "0", "no", "off"):
        return False
    if raw.strip().isdigit():
        return int(raw.strip())
    if "," in raw and not raw.strip().startswith("{"):
        return [part.strip() for part in raw.split(",") if part.strip()]
    return raw


def _apply_env_overrides(data: dict[str, Any], environ: dict[str, str]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(data)
    baddy_dict: dict[str, Any] = dict(merged.get("baddy") or {})
    hear_dict: dict[str, Any] = dict(merged.get("hear") or {})
    hunt_dict: dict[str, Any] = dict(merged.get("hunt") or {})
    render_dict: dict[str, Any] = dict(merged.get("render") or {})
    qa_dict: dict[str, Any] = dict(merged.get("qa") or {})

    baddy_fields, hear_fields = set(BaddyConfig.model_fields), set(HearConfig.model_fields)
    hunt_fields, render_fields, qa_fields = set(HuntConfig.model_fields), set(RenderConfig.model_fields), set(QAConfig.model_fields)
    top_fields = set(AppConfig.model_fields) - {"baddy", "hear", "hunt", "render", "qa"}

    section_specs: tuple[tuple[str, dict[str, Any], set[str], bool], ...] = (
        ("baddy", baddy_dict, baddy_fields, False),
        ("hear", hear_dict, hear_fields, True),
        ("hunt", hunt_dict, hunt_fields, False),
        ("render", render_dict, render_fields, True),
        ("qa", qa_dict, qa_fields, False),
    )
    for env_key, env_val in environ.items():
        if not env_key.startswith("DK_"):
            continue
        suffix = env_key[3:].lower()
        if suffix == "config_path":
            continue
        matched_sec = False
        for sec_name, sec_dict, sec_fields, keep_dir_str in section_specs:
            if suffix.startswith(f"{sec_name}__") or suffix.startswith(f"{sec_name}_"):
                sub_key = suffix.split(f"{sec_name}__", 1)[-1] if f"{sec_name}__" in suffix else suffix[len(sec_name) + 1 :]
                if sub_key in sec_fields:
                    sec_dict[sub_key] = env_val if (keep_dir_str and sub_key.endswith("_dir")) else _parse_env_scalar(env_val)
                matched_sec = True
                break
        if matched_sec:
            continue
        if suffix in top_fields:
            if suffix in ("disabled_providers",):
                parsed = _parse_env_scalar(env_val)
                merged[suffix] = parsed if isinstance(parsed, list) else [str(parsed)]
            else:
                merged[suffix] = env_val if suffix.endswith(("_dir", "_file", "_path")) else _parse_env_scalar(env_val)

    for k, sub_d in (("baddy", baddy_dict), ("hear", hear_dict), ("hunt", hunt_dict), ("render", render_dict), ("qa", qa_dict)):
        if sub_d:
            merged[k] = sub_d
    return merged


def resolve_default_config_path(explicit_path: Path | None = None, environ: dict[str, str] | None = None) -> Path:
    """Determine which config.yaml file path to load or save."""
    env = environ if environ is not None else dict(os.environ)
    if explicit_path is not None:
        return explicit_path.expanduser()
    if env.get("DK_CONFIG_PATH"):
        return Path(env["DK_CONFIG_PATH"]).expanduser()
    local_cfg = Path.cwd() / "config.yaml"
    if local_cfg.is_file():
        return local_cfg
    return Path("~/.daddykaido/config.yaml").expanduser()


def load_config(
    config_path: Path | None = None,
    environ: dict[str, str] | None = None,
    auto_create_workspace: bool = True,
) -> AppConfig:
    """Load configuration from YAML, apply DK_* overrides, validate, and create folders."""
    env = environ if environ is not None else dict(os.environ)
    target_path = resolve_default_config_path(config_path, env)

    raw_data: dict[str, Any] = {}
    if target_path.exists():
        try:
            loaded = yaml.safe_load(target_path.read_text(encoding="utf-8"))
            if loaded is not None:
                if not isinstance(loaded, dict):
                    raise ConfigError(
                        f"Configuration file '{target_path}' must contain a YAML mapping.",
                        fix_hint="Compare your config.yaml against config.example.yaml.",
                    )
                raw_data = loaded
        except yaml.YAMLError as exc:
            raise ConfigError(f"Invalid YAML syntax in '{target_path}': {exc}", fix_hint="Fix YAML syntax.") from exc
        except OSError as exc:
            raise ConfigError(f"Could not read '{target_path}': {exc}", fix_hint="Check file permissions.") from exc

    merged = _apply_env_overrides(raw_data, env)
    try:
        cfg = AppConfig.model_validate(merged)
    except PydanticValidationError as exc:
        raise ConfigError(
            f"Configuration validation failed: {exc}",
            fix_hint="Check field values in config.yaml or DK_* environment variables.",
            details={"errors": exc.errors()},
        ) from exc

    if auto_create_workspace:
        cfg.ensure_workspace()
    return cfg


def save_config(config: AppConfig, config_path: Path | None = None) -> Path:
    """Persist configuration safely to YAML on disk."""
    target = resolve_default_config_path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    dumped = config.model_dump(mode="json")
    for key in (
        "workspace_dir", "user_plugins_dir", "user_skills_dir", "user_styles_dir",
        "user_prompts_dir", "secrets_file", "providers_file", "sqlite_path",
    ):
        if dumped.get(key) is not None:
            dumped[key] = str(dumped[key])
    if isinstance(dumped.get("hear"), dict) and dumped["hear"].get("models_dir") is not None:
        dumped["hear"]["models_dir"] = str(dumped["hear"]["models_dir"])
    if isinstance(dumped.get("render"), dict):
        for rkey in ("fonts_dir", "local_audio_dir"):
            if dumped["render"].get(rkey) is not None:
                dumped["render"][rkey] = str(dumped["render"][rkey])
    temp_path = target.with_suffix(".yaml.tmp")
    temp_path.write_text(yaml.safe_dump(dumped, sort_keys=False), encoding="utf-8")
    temp_path.replace(target)
    return target
