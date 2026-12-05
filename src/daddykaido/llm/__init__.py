"""LLM Hub package: provider registry, secret vault, adapters, async client, health, Baddy, and Hub UI."""

from daddykaido.llm.adapters import (
    GeminiNativeAdapter,
    LLMImage,
    LLMRequest,
    LLMResponse,
    OpenAICompatibleAdapter,
    ProviderCallFailure,
)
from daddykaido.llm.baddy import BaddyEngine
from daddykaido.llm.client import AsyncLLMClient
from daddykaido.llm.health import (
    ClassifiedFailure,
    ErrorCategory,
    HealthTracker,
    classify_http_error,
    validate_response_content,
)
from daddykaido.llm.hub import (
    build_hub_snapshot,
    compute_provider_status,
    count_configured_providers,
    render_hub,
    run_hub_interactive,
)
from daddykaido.llm.registry import (
    ProviderRegistry,
    ProviderSpec,
    default_builtin_providers_path,
    load_provider_registry,
)
from daddykaido.llm.vault import KeyVault, mask_api_key

__all__ = [
    "AsyncLLMClient",
    "BaddyEngine",
    "ClassifiedFailure",
    "ErrorCategory",
    "GeminiNativeAdapter",
    "HealthTracker",
    "KeyVault",
    "LLMImage",
    "LLMRequest",
    "LLMResponse",
    "OpenAICompatibleAdapter",
    "ProviderCallFailure",
    "ProviderRegistry",
    "ProviderSpec",
    "build_hub_snapshot",
    "classify_http_error",
    "compute_provider_status",
    "count_configured_providers",
    "default_builtin_providers_path",
    "load_provider_registry",
    "mask_api_key",
    "render_hub",
    "run_hub_interactive",
    "validate_response_content",
]
