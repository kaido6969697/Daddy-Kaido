"""Async persistent-connection LLM client supporting completion, streaming, discovery, and 1-token ping."""

from __future__ import annotations

import time
from typing import Any, AsyncIterator

import httpx

from daddykaido.llm.adapters import (
    BaseLLMAdapter,
    GeminiNativeAdapter,
    LLMRequest,
    LLMResponse,
    OpenAICompatibleAdapter,
    ProviderCallFailure,
)
from daddykaido.llm.health import validate_response_content
from daddykaido.llm.registry import ProviderSpec


class AsyncLLMClient:
    """Persistent httpx.AsyncClient wrapper dispatching to OpenAI-compatible or Gemini-native adapters."""

    def __init__(
        self,
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds, connect=min(10.0, timeout_seconds)),
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=40),
        )
        self._openai_adapter = OpenAICompatibleAdapter()
        self._gemini_adapter = GeminiNativeAdapter()

    async def aclose(self) -> None:
        """Close the underlying persistent HTTP connection pool if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> AsyncLLMClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    def _adapter_for(self, spec: ProviderSpec) -> BaseLLMAdapter:
        if spec.api_style == "gemini_native":
            return self._gemini_adapter
        return self._openai_adapter

    def select_model(self, spec: ProviderSpec, requested_model: str | None = None) -> str:
        """Pick explicit model, first models_hint entry, or sensible fallback."""
        if requested_model and requested_model.strip():
            return requested_model.strip()
        if spec.models_hint:
            return spec.models_hint[0]
        return "gpt-4o-mini"

    async def complete_once(
        self,
        spec: ProviderSpec,
        api_key: str,
        request: LLMRequest,
        model: str | None = None,
        extra_fields: dict[str, str] | None = None,
    ) -> LLMResponse:
        """Execute one chat completion call and validate non-empty / JSON requirements."""
        base_url = spec.resolve_base_url(extra_fields)
        chosen_model = self.select_model(spec, model or request.model)
        adapter = self._adapter_for(spec)

        response = await adapter.complete(
            client=self._client,
            base_url=base_url,
            api_key=api_key,
            model=chosen_model,
            request=request,
            provider_id=spec.id,
        )
        content_issue = validate_response_content(response.text, require_json=("json" in request.require))
        if content_issue is not None:
            raise ProviderCallFailure(content_issue, response.headers)
        return response

    async def stream_once(
        self,
        spec: ProviderSpec,
        api_key: str,
        request: LLMRequest,
        model: str | None = None,
        extra_fields: dict[str, str] | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, str]]]:
        """Yield (delta_text, headers) from a streaming provider request."""
        base_url = spec.resolve_base_url(extra_fields)
        chosen_model = self.select_model(spec, model or request.model)
        adapter = self._adapter_for(spec)
        async for token, hdrs in adapter.stream_tokens(
            client=self._client,
            base_url=base_url,
            api_key=api_key,
            model=chosen_model,
            request=request,
            provider_id=spec.id,
        ):
            yield token, hdrs

    async def discover_models(
        self,
        spec: ProviderSpec,
        api_key: str,
        extra_fields: dict[str, str] | None = None,
    ) -> list[str]:
        """Query GET /models on the provider endpoint."""
        base_url = spec.resolve_base_url(extra_fields)
        adapter = self._adapter_for(spec)
        return await adapter.list_models(self._client, base_url, api_key)

    async def ping_test(
        self,
        spec: ProviderSpec,
        api_key: str,
        model: str | None = None,
        extra_fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run a lightweight 1-token completion ping to verify credentials and connectivity."""
        t0 = time.perf_counter()
        ping_req = LLMRequest(
            messages=[{"role": "user", "content": "ping"}],
            task="ping",
            max_tokens=1,
            temperature=0.0,
        )
        resp = await self.complete_once(spec, api_key=api_key, request=ping_req, model=model, extra_fields=extra_fields)
        latency = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "provider": spec.id,
            "model": resp.model,
            "latency_ms": latency,
            "sample": resp.text[:32],
        }
