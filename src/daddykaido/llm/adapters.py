"""OpenAI-compatible and Gemini-native async HTTP adapters (chat, multimodal vision images, streaming, JSON mode)."""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Literal

import httpx
from pydantic import BaseModel, Field

from daddykaido.llm.health import ClassifiedFailure, ErrorCategory, classify_http_error

CapabilityFlag = Literal["json", "long_context", "vision", "fast"]


class LLMImage(BaseModel):
    """Prepared base64-encoded image attachment for multimodal vision LLM calls."""

    data_b64: str = Field(min_length=1)
    mime_type: str = "image/jpeg"
    label: str = ""

    def as_data_url(self) -> str:
        """Format as an OpenAI-compatible `data:<mime>;base64,...` URL."""
        return f"data:{self.mime_type};base64,{self.data_b64}"


class LLMRequest(BaseModel):
    """Unified provider-agnostic chat & multimodal vision completion request."""

    messages: list[dict[str, Any]]
    images: list[LLMImage] = Field(default_factory=list)
    task: str = "general"
    require: list[CapabilityFlag] = Field(default_factory=list)
    exclude_providers: list[str] = Field(default_factory=list)
    only_local: bool = False
    max_tokens: int = Field(default=512, gt=0)
    temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    stream: bool = False
    model: str | None = None


class LLMResponse(BaseModel):
    """Unified provider-agnostic chat completion response."""

    text: str
    provider: str
    model: str
    latency_ms: float
    attempts: int = 1
    headers: dict[str, str] = Field(default_factory=dict)


class ProviderCallFailure(Exception):
    """Internal transport/provider exception carrying a ClassifiedFailure."""

    def __init__(self, failure: ClassifiedFailure, headers: dict[str, str] | None = None) -> None:
        super().__init__(failure.message)
        self.failure = failure
        self.headers = headers or {}


class BaseLLMAdapter(ABC):
    """Abstract adapter interface implemented by OpenAI-compatible and Gemini-native adapters."""

    @abstractmethod
    async def complete(
        self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, request: LLMRequest, provider_id: str
    ) -> LLMResponse:
        """Execute a non-streaming completion request."""

    @abstractmethod
    async def stream_tokens(
        self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, request: LLMRequest, provider_id: str
    ) -> AsyncIterator[tuple[str, dict[str, str]]]:
        """Yield (token_delta, response_headers) chunks from a streaming request."""
        yield "", {}  # pragma: no cover

    @abstractmethod
    async def list_models(self, client: httpx.AsyncClient, base_url: str, api_key: str) -> list[str]:
        """Discover available model IDs via GET /models."""


def _map_httpx_exc(exc: Exception) -> ProviderCallFailure:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderCallFailure(
            ClassifiedFailure(category=ErrorCategory.TIMEOUT, message=f"Request timed out: {exc}", fix_hint="Increase timeout or let Baddy hedge.")
        )
    return ProviderCallFailure(
        ClassifiedFailure(category=ErrorCategory.NETWORK, message=f"Network connection error: {exc}", fix_hint="Check internet connectivity or local server.")
    )


def _inject_openai_images(messages: list[dict[str, Any]], images: list[LLMImage]) -> list[dict[str, Any]]:
    """Attach `LLMRequest.images` as OpenAI `image_url` content parts on the last user message."""
    if not images:
        return messages
    cloned = [dict(m) for m in messages]
    target_idx = next((i for i in range(len(cloned) - 1, -1, -1) if cloned[i].get("role") == "user"), None)
    if target_idx is None:
        cloned.append({"role": "user", "content": ""})
        target_idx = len(cloned) - 1
    orig = cloned[target_idx].get("content", "")
    parts: list[dict[str, Any]] = list(orig) if isinstance(orig, list) else ([{"type": "text", "text": str(orig)}] if orig else [])
    for img in images:
        parts.append({"type": "image_url", "image_url": {"url": img.as_data_url()}})
    cloned[target_idx]["content"] = parts
    return cloned


class OpenAICompatibleAdapter(BaseLLMAdapter):
    """Adapter for OpenAI-compatible /chat/completions and /models endpoints (including data-URL vision parts)."""

    def _headers(self, api_key: str) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def _payload(self, model: str, request: LLMRequest, stream: bool) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": _inject_openai_images(request.messages, request.images),
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "stream": stream,
        }
        if "json" in request.require:
            body["response_format"] = {"type": "json_object"}
        return body

    async def complete(
        self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, request: LLMRequest, provider_id: str
    ) -> LLMResponse:
        url = f"{base_url.rstrip('/')}/chat/completions"
        t0 = time.perf_counter()
        try:
            resp = await client.post(url, headers=self._headers(api_key), json=self._payload(model, request, False))
        except httpx.HTTPError as exc:
            raise _map_httpx_exc(exc) from exc

        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code >= 400:
            raise ProviderCallFailure(classify_http_error(resp.status_code, resp.text, hdrs), hdrs)

        try:
            data = resp.json()
            choices = data.get("choices") or []
            msg = choices[0].get("message") if choices else {}
            content = msg.get("content") or ""
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        except Exception as exc:
            raise ProviderCallFailure(
                ClassifiedFailure(category=ErrorCategory.BAD_RESPONSE, message=f"Malformed OpenAI JSON body: {exc}"), hdrs
            ) from exc

        return LLMResponse(
            text=str(content), provider=provider_id, model=str(data.get("model") or model),
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2), headers=hdrs,
        )

    async def stream_tokens(
        self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, request: LLMRequest, provider_id: str
    ) -> AsyncIterator[tuple[str, dict[str, str]]]:
        url = f"{base_url.rstrip('/')}/chat/completions"
        try:
            async with client.stream(
                "POST", url, headers=self._headers(api_key), json=self._payload(model, request, True)
            ) as resp:
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                if resp.status_code >= 400:
                    err_text = (await resp.aread()).decode("utf-8", errors="replace")
                    raise ProviderCallFailure(classify_http_error(resp.status_code, err_text, hdrs), hdrs)

                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    payload_str = line[5:].strip()
                    if payload_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload_str)
                    except json.JSONDecodeError as exc:
                        raise ProviderCallFailure(
                            ClassifiedFailure(category=ErrorCategory.BAD_RESPONSE, message=f"Corrupted SSE JSON: {exc.msg}"),
                            hdrs,
                        ) from exc
                    choices = chunk.get("choices") or []
                    if choices:
                        delta = (choices[0].get("delta") or {}).get("content")
                        if delta:
                            yield str(delta), hdrs
        except ProviderCallFailure:
            raise
        except httpx.HTTPError as exc:
            raise _map_httpx_exc(exc) from exc

    async def list_models(self, client: httpx.AsyncClient, base_url: str, api_key: str) -> list[str]:
        try:
            resp = await client.get(f"{base_url.rstrip('/')}/models", headers=self._headers(api_key))
        except httpx.HTTPError as exc:
            raise _map_httpx_exc(exc) from exc
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code >= 400:
            raise ProviderCallFailure(classify_http_error(resp.status_code, resp.text, hdrs), hdrs)
        try:
            body = resp.json()
            items = body.get("data", []) if isinstance(body, dict) else []
            return [str(m["id"]) for m in items if isinstance(m, dict) and "id" in m]
        except Exception as exc:
            raise ProviderCallFailure(
                ClassifiedFailure(category=ErrorCategory.BAD_RESPONSE, message=f"Invalid /models JSON: {exc}"), hdrs
            ) from exc


class GeminiNativeAdapter(BaseLLMAdapter):
    """Adapter for native Google Gemini REST endpoints (:generateContent) with inlineData vision support."""

    def _contents_payload(self, request: LLMRequest) -> dict[str, Any]:
        contents: list[dict[str, Any]] = []
        sys_parts: list[str] = []
        for msg in request.messages:
            role, content = msg.get("role", "user"), msg.get("content", "")
            if role == "system":
                sys_parts.append(str(content))
            elif isinstance(content, list):
                g_parts: list[dict[str, Any]] = []
                for p in content:
                    if isinstance(p, dict) and p.get("type") == "text":
                        g_parts.append({"text": str(p.get("text", ""))})
                    elif isinstance(p, dict) and p.get("type") == "image_url":
                        url_s = str((p.get("image_url") or {}).get("url", ""))
                        if ";base64," in url_s and url_s.startswith("data:"):
                            hdr, b64 = url_s.split(";base64,", 1)
                            g_parts.append({"inlineData": {"mimeType": hdr[5:], "data": b64}})
                contents.append({"role": "model" if role == "assistant" else "user", "parts": g_parts or [{"text": ""}]})
            else:
                contents.append({"role": "model" if role == "assistant" else "user", "parts": [{"text": str(content)}]})
        if not contents:
            contents.append({"role": "user", "parts": [{"text": ""}]})
        if request.images:
            user_entry = next((c for c in reversed(contents) if c["role"] == "user"), contents[-1])
            for img in request.images:
                user_entry["parts"].append({"inlineData": {"mimeType": img.mime_type, "data": img.data_b64}})
        gen_cfg: dict[str, Any] = {"maxOutputTokens": request.max_tokens, "temperature": request.temperature}
        if "json" in request.require:
            gen_cfg["responseMimeType"] = "application/json"
        body: dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
        if sys_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n".join(sys_parts)}]}
        return body

    async def complete(
        self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, request: LLMRequest, provider_id: str
    ) -> LLMResponse:
        clean_model = model if model.startswith("models/") else f"models/{model}"
        url = f"{base_url.rstrip('/')}/{clean_model}:generateContent"
        t0 = time.perf_counter()
        try:
            resp = await client.post(
                url, headers={"Content-Type": "application/json", "x-goog-api-key": api_key}, json=self._contents_payload(request)
            )
        except httpx.HTTPError as exc:
            raise _map_httpx_exc(exc) from exc
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code >= 400:
            raise ProviderCallFailure(classify_http_error(resp.status_code, resp.text, hdrs), hdrs)
        try:
            data = resp.json()
            cands = data.get("candidates") or []
            parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
            text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
        except Exception as exc:
            raise ProviderCallFailure(
                ClassifiedFailure(category=ErrorCategory.BAD_RESPONSE, message=f"Malformed Gemini body: {exc}"), hdrs
            ) from exc
        return LLMResponse(
            text=text, provider=provider_id, model=model, latency_ms=round((time.perf_counter() - t0) * 1000.0, 2), headers=hdrs
        )

    async def stream_tokens(self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, request: LLMRequest, provider_id: str) -> AsyncIterator[tuple[str, dict[str, str]]]:
        resp = await self.complete(client, base_url, api_key, model, request, provider_id)
        if resp.text:
            yield resp.text, resp.headers

    async def list_models(self, client: httpx.AsyncClient, base_url: str, api_key: str) -> list[str]:
        try:
            resp = await client.get(f"{base_url.rstrip('/')}/models", headers={"x-goog-api-key": api_key})
        except httpx.HTTPError as exc:
            raise _map_httpx_exc(exc) from exc
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code >= 400:
            raise ProviderCallFailure(classify_http_error(resp.status_code, resp.text, hdrs), hdrs)
        models = (resp.json() or {}).get("models", [])
        return [str(m.get("name", "")).removeprefix("models/") for m in models if isinstance(m, dict) and m.get("name")]
