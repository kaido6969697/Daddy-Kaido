"""Data-driven LLM provider registry supporting built-in YAML, custom endpoints, and model capability tags."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from daddykaido.config import CustomProviderConfig
from daddykaido.errors import LLMError

TriState = Literal["true", "false", "unknown"]

_VISION_MODEL_PATTERNS: tuple[str, ...] = (
    "vision", "vl", "llava", "pixtral", "moondream", "minicpm-v",
    "gemini-1.5", "gemini-2", "gpt-4o", "llama-3.2-11b", "llama-3.2-90b",
    "llama-4-scout", "llama-4-maverick", "internvl", "bakllava",
)


class ModelCapabilities(BaseModel):
    """Capability tags inferred or declared for a specific model on a provider."""

    vision: bool = False
    max_images: int = Field(default=0, ge=0, le=32)
    json_mode: bool = True


def infer_model_capabilities(model_id: str, default_max_images: int = 4) -> ModelCapabilities:
    """Infer vision/json_mode capability tags from a discovered `/models` identifier without hardcoding a single model."""
    low = model_id.strip().lower()
    is_vis = any(tok in low for tok in _VISION_MODEL_PATTERNS)
    return ModelCapabilities(
        vision=is_vis,
        max_images=max(1, default_max_images) if is_vis else 0,
        json_mode=True,
    )


class ProviderSpec(BaseModel):
    """Metadata, capability tags, and connection template for an LLM provider."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    api_style: Literal["openai_compatible", "gemini_native"] = "openai_compatible"
    base_url: str = ""
    verify: bool = False
    signup_url: str = ""
    key_env_var: str = ""
    requires_card: TriState = "unknown"
    trains_on_data: TriState = "unknown"
    local: bool = False
    capabilities: list[str] = Field(default_factory=lambda: ["json"])
    max_images: int = Field(default=0, ge=0, le=32)
    model_capabilities: dict[str, ModelCapabilities] = Field(default_factory=dict)
    extra_fields: list[str] = Field(default_factory=list)
    models_hint: list[str] = Field(default_factory=list)
    limits_note: str = "Limits change frequently; check the provider website."
    status: str = "community-reported"
    last_verified: str = ""
    custom: bool = False

    def capabilities_for_model(self, model_id: str) -> ModelCapabilities:
        """Return explicit `model_capabilities[model_id]` or infer capabilities bounded by provider tags."""
        if model_id in self.model_capabilities:
            return self.model_capabilities[model_id]
        inferred = infer_model_capabilities(model_id, default_max_images=self.max_images or 4)
        prov_vision = "vision" in self.capabilities or self.max_images > 0
        if not prov_vision:
            return ModelCapabilities(vision=False, max_images=0, json_mode=("json" in self.capabilities))
        # On Google AI Studio or explicit custom vision endpoints, default models may also support vision
        if self.id == "google_ai_studio" or (self.custom and prov_vision):
            vis = True
        else:
            vis = inferred.vision
        return ModelCapabilities(
            vision=vis,
            max_images=(self.max_images or 4) if vis else 0,
            json_mode=("json" in self.capabilities),
        )

    def resolve_base_url(self, extra_values: dict[str, str] | None = None) -> str:
        """Interpolate extra_fields (such as {account_id}) into base_url and validate."""
        url = self.base_url.strip()
        if not url:
            raise LLMError(
                f"Provider '{self.id}' has an empty base_url (verify={self.verify}).",
                fix_hint=f"Set a verified base_url for '{self.id}' in providers.yaml or add a custom provider.",
            )
        extras = extra_values or {}
        for field_name in self.extra_fields:
            placeholder = "{" + field_name + "}"
            if placeholder in url:
                val = extras.get(field_name, "").strip()
                if not val:
                    raise LLMError(
                        f"Provider '{self.id}' requires extra field '{field_name}' to build its URL.",
                        fix_hint=f"Configure '{field_name}' for '{self.id}' via KeyVault extra fields.",
                    )
                url = url.replace(placeholder, val)
        return url.rstrip("/")


def default_builtin_providers_path() -> Path:
    """Locate providers_builtin/providers.yaml."""
    repo_candidate = Path(__file__).resolve().parents[3] / "providers_builtin" / "providers.yaml"
    if repo_candidate.is_file():
        return repo_candidate
    return Path(__file__).resolve().parent / "providers.yaml"


class ProviderRegistry:
    """Registry holding built-in and custom OpenAI-compatible LLM providers."""

    def __init__(self, providers: list[ProviderSpec] | None = None) -> None:
        self._providers: dict[str, ProviderSpec] = {}
        for spec in providers or []:
            self._providers[spec.id] = spec

    def register(self, spec: ProviderSpec) -> None:
        """Add or update a provider specification."""
        self._providers[spec.id] = spec

    def add_custom(self, custom_cfg: CustomProviderConfig) -> ProviderSpec:
        """Register a user-defined custom OpenAI-compatible provider."""
        spec = ProviderSpec(
            id=custom_cfg.id,
            name=custom_cfg.name,
            api_style="openai_compatible",
            base_url=custom_cfg.base_url,
            signup_url="",
            key_env_var=custom_cfg.key_env_var,
            requires_card=custom_cfg.requires_card,
            trains_on_data=custom_cfg.trains_on_data,
            local=custom_cfg.local,
            capabilities=list(custom_cfg.capabilities),
            max_images=custom_cfg.max_images,
            models_hint=[custom_cfg.default_model] if custom_cfg.default_model else [],
            limits_note="User-configured custom OpenAI-compatible provider.",
            status="custom",
            custom=True,
        )
        self.register(spec)
        return spec

    def get(self, provider_id: str) -> ProviderSpec | None:
        """Return ProviderSpec for provider_id or None."""
        return self._providers.get(provider_id)

    def require(self, provider_id: str) -> ProviderSpec:
        """Return ProviderSpec for provider_id or raise LLMError."""
        spec = self._providers.get(provider_id)
        if spec is None:
            raise LLMError(
                f"Unknown LLM provider '{provider_id}'.",
                fix_hint="Run 'daddykaido providers list' or add a custom provider with 'daddykaido providers add-custom'.",
            )
        return spec

    def list_all(self) -> list[ProviderSpec]:
        """Return all registered providers in insertion order."""
        return list(self._providers.values())


def load_provider_registry(
    providers_path: Path | None = None,
    custom_providers: list[CustomProviderConfig] | None = None,
) -> ProviderRegistry:
    """Load providers.yaml and merge any user-defined custom providers."""
    target = Path(providers_path).expanduser() if providers_path else default_builtin_providers_path()
    if not target.is_file():
        raise LLMError(
            f"Providers registry file not found: '{target}'.",
            fix_hint="Restore providers_builtin/providers.yaml or set providers_file in config.yaml.",
        )
    try:
        raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise LLMError(f"Failed to read providers YAML '{target}': {exc}", fix_hint="Fix YAML syntax.") from exc

    entries = raw.get("providers") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise LLMError(f"Expected a 'providers' list in '{target}'.", fix_hint="Ensure top-level 'providers:' list.")
    specs: list[ProviderSpec] = []
    for idx, item in enumerate(entries):
        try:
            specs.append(ProviderSpec.model_validate(item))
        except PydanticValidationError as exc:
            raise LLMError(f"Invalid provider entry at index {idx} in '{target}': {exc}") from exc

    registry = ProviderRegistry(specs)
    for custom_cfg in custom_providers or []:
        registry.add_custom(custom_cfg)
    return registry
