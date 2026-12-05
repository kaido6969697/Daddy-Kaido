"""Tests for ProviderRegistry, KeyVault masking, and BaddyEngine failover/hedging/never_stop/privacy/streaming."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from daddykaido.config import AppConfig, BaddyConfig, CustomProviderConfig
from daddykaido.errors import AllProvidersFailed
from daddykaido.llm import (
    AsyncLLMClient,
    BaddyEngine,
    KeyVault,
    LLMRequest,
    ProviderRegistry,
    ProviderSpec,
    load_provider_registry,
    mask_api_key,
)
from daddykaido.plugins.events import EventBus


class _MockScenarioState:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.lock = threading.Lock()

    def bump(self, route: str) -> int:
        with self.lock:
            val = self.counts.get(route, 0) + 1
            self.counts[route] = val
            return val


@pytest.fixture()
def mock_llm_server() -> Any:
    """Start a local multi-route ThreadingHTTPServer simulating 429, 500, hang, bad JSON, mid-stream drop, and OK."""
    state = _MockScenarioState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for hk, hv in (extra_headers or {}).items():
                self.send_header(hk, hv)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.endswith("/models"):
                self._send_json(200, {"data": [{"id": "mock-fast-1"}, {"id": "mock-fast-2"}]})
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            route = self.path.split("/chat/completions")[0].strip("/")
            call_num = state.bump(route)

            if route == "rate429":
                self._send_json(429, {"error": "rate limited"}, {"Retry-After": "0.15"})
                return
            if route == "err500":
                self._send_json(500, {"error": "internal failure"})
                return
            if route == "badjson":
                self._send_json(200, {"choices": [{"message": {"content": "NOT VALID JSON {"}}]})
                return
            if route == "hang":
                time.sleep(0.6)
                self._send_json(200, {"model": "slow-model", "choices": [{"message": {"content": "slow answer"}}]})
                return
            if route == "recover_after_429":
                if call_num == 1:
                    self._send_json(429, {"error": "temp limit"}, {"Retry-After": "0.12"})
                else:
                    self._send_json(200, {"model": "recovered-m", "choices": [{"message": {"content": "recovered ok"}}]})
                return
            if route == "low_remaining":
                self._send_json(
                    200,
                    {"model": "low-rem", "choices": [{"message": {"content": "first call"}}]},
                    {"x-ratelimit-remaining": "1"},
                )
                return
            if route == "midstream_fail":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunk1 = 'data: {"choices": [{"delta": {"content": "PARTIAL_BROKEN_"}}]}\n\n'
                bad_chunk = "data: {corrupted_sse_json\n\n"
                self.wfile.write(chunk1.encode("utf-8"))
                self.wfile.flush()
                self.wfile.write(bad_chunk.encode("utf-8"))
                self.wfile.flush()
                return
            if route == "stream_ok":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for word in ("Clean ", "stream ", "winner"):
                    ev = f'data: {{"choices": [{{"delta": {{"content": "{word}"}}}}]}}\n\n'
                    self.wfile.write(ev.encode("utf-8"))
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return

            content = '{"status":"ok"}' if body.get("response_format") else f"ok-from-{route}"
            self._send_json(200, {"model": body.get("model", "m1"), "choices": [{"message": {"content": content}}]})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()


def test_builtin_providers_yaml_loads_all_required_providers() -> None:
    reg = load_provider_registry(custom_providers=[CustomProviderConfig(id="my_vllm", name="My vLLM", base_url="http://localhost:9000/v1")])
    ids = {p.id for p in reg.list_all()}
    required = {
        "google_ai_studio",
        "groq",
        "openrouter",
        "cerebras",
        "mistral",
        "nvidia_nim",
        "github_models",
        "huggingface",
        "cloudflare_workers_ai",
        "deepinfra",
        "together",
        "sambanova",
        "cohere",
        "fireworks",
        "hyperbolic",
        "nebius",
        "scaleway",
        "novita",
        "siliconflow",
        "zhipu_bigmodel",
        "deepseek",
        "ollama",
        "lm_studio",
        "llamacpp",
        "my_vllm",
    }
    assert required.issubset(ids)
    assert reg.require("nebius").verify is True


def test_key_vault_multi_key_storage_env_override_and_masking(tmp_path: Path) -> None:
    secrets_file = tmp_path / "secrets.yaml"
    vault = KeyVault(secrets_path=secrets_file, environ={"GROQ_API_KEY": "gsk_envOverrideKey99"})
    m1 = vault.add_key("groq", "gsk_storedPrimaryKey11")
    m2 = vault.add_key("groq", "gsk_storedBackupKey22")
    assert m1 == "gsk_...11" and m2 == "gsk_...22"
    assert mask_api_key("short") == "***"

    keys = vault.get_keys("groq", key_env_var="GROQ_API_KEY")
    assert keys == ["gsk_envOverrideKey99", "gsk_storedPrimaryKey11", "gsk_storedBackupKey22"]
    masked = vault.get_masked_keys("groq", key_env_var="GROQ_API_KEY")
    assert all("storedPrimary" not in m for m in masked)

    assert vault.remove_key("groq", index=0) == 1
    assert vault.remove_key("groq") == 1


def _make_spec(pid: str, base_url: str, trains: str = "false") -> ProviderSpec:
    return ProviderSpec(
        id=pid,
        name=pid,
        api_style="openai_compatible",
        base_url=f"{base_url}/{pid}",
        trains_on_data=trains,  # type: ignore[arg-type]
        models_hint=["test-model"],
    )


def test_baddy_failover_chain_429_500_badjson_to_success_and_fast_switch(mock_llm_server: Any, tmp_path: Path) -> None:
    base_url, _ = mock_llm_server
    specs = [
        _make_spec("rate429", base_url),
        _make_spec("err500", base_url),
        _make_spec("badjson", base_url),
        _make_spec("good_provider", base_url),
    ]
    reg = ProviderRegistry(specs)
    vault = KeyVault(tmp_path / "s.yaml", environ={})
    for s in specs:
        vault.add_key(s.id, f"sk-testkey-{s.id}-1234")

    cfg = AppConfig(
        workspace_dir=tmp_path / "ws",
        baddy=BaddyConfig(enabled=True, priority_order=[s.id for s in specs], hedge_after_ms=5000),
    )
    events: list[tuple[str, dict[str, Any]]] = []
    bus = EventBus()
    bus.on("*", lambda ev, data: events.append((ev, data)))

    async def _go() -> Any:
        async with AsyncLLMClient(timeout_seconds=5.0) as client:
            baddy = BaddyEngine(config=cfg, registry=reg, vault=vault, client=client, event_bus=bus)
            resp = await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "json please"}], require=["json"]))
            return resp, baddy.last_switch_latency_ms

    resp, switch_ms = asyncio.run(_go())
    assert resp.provider == "good_provider"
    assert json.loads(resp.text)["status"] == "ok"
    assert resp.attempts == 4
    assert switch_ms is not None and switch_ms < 1000.0
    event_names = [e[0] for e in events]
    assert "baddy.switch" in event_names and "baddy.cooldown" in event_names and "baddy.recovered" in event_names


def test_baddy_hedging_returns_fast_provider_when_primary_hangs(mock_llm_server: Any, tmp_path: Path) -> None:
    base_url, _ = mock_llm_server
    specs = [_make_spec("hang", base_url), _make_spec("fast_backup", base_url)]
    reg = ProviderRegistry(specs)
    vault = KeyVault(tmp_path / "s.yaml", environ={})
    for s in specs:
        vault.add_key(s.id, f"sk-key-{s.id}-9999")

    cfg = AppConfig(
        workspace_dir=tmp_path / "ws",
        baddy=BaddyConfig(enabled=True, priority_order=["hang", "fast_backup"], hedge_after_ms=80),
    )

    async def _go() -> Any:
        async with AsyncLLMClient(timeout_seconds=5.0) as client:
            baddy = BaddyEngine(config=cfg, registry=reg, vault=vault, client=client)
            t0 = time.perf_counter()
            resp = await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "hi"}]))
            return resp, (time.perf_counter() - t0) * 1000.0

    resp, total_ms = asyncio.run(_go())
    assert resp.provider == "fast_backup"
    assert resp.text == "ok-from-fast_backup"
    assert total_ms < 500.0


def test_baddy_never_stop_waits_for_cooldown_and_recovers(mock_llm_server: Any, tmp_path: Path) -> None:
    base_url, _ = mock_llm_server
    spec = _make_spec("recover_after_429", base_url)
    reg = ProviderRegistry([spec])
    vault = KeyVault(tmp_path / "s.yaml", environ={})
    vault.add_key(spec.id, "sk-recover-key-123456")
    cfg = AppConfig(
        workspace_dir=tmp_path / "ws",
        baddy=BaddyConfig(enabled=True, priority_order=[spec.id], never_stop=True),
    )

    async def _go() -> Any:
        async with AsyncLLMClient(timeout_seconds=5.0) as client:
            baddy = BaddyEngine(config=cfg, registry=reg, vault=vault, client=client)
            return await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "wait and win"}]))

    resp = asyncio.run(_go())
    assert resp.text == "recovered ok"
    assert resp.attempts == 2


def test_baddy_privacy_mode_skips_training_and_unknown_providers(mock_llm_server: Any, tmp_path: Path) -> None:
    base_url, _ = mock_llm_server
    specs = [
        _make_spec("trains_yes", base_url, trains="true"),
        _make_spec("trains_unk", base_url, trains="unknown"),
        _make_spec("private_safe", base_url, trains="false"),
    ]
    reg = ProviderRegistry(specs)
    vault = KeyVault(tmp_path / "s.yaml", environ={})
    for s in specs:
        vault.add_key(s.id, f"sk-priv-{s.id}-1234")
    cfg = AppConfig(
        workspace_dir=tmp_path / "ws",
        baddy=BaddyConfig(enabled=True, priority_order=[s.id for s in specs], privacy_mode=True),
    )

    async def _go() -> Any:
        async with AsyncLLMClient(timeout_seconds=5.0) as client:
            baddy = BaddyEngine(config=cfg, registry=reg, vault=vault, client=client)
            return await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "secret script"}]))

    resp = asyncio.run(_go())
    assert resp.provider == "private_safe"
    assert resp.attempts == 1


def test_baddy_proactive_rate_limit_header_and_midstream_restart(mock_llm_server: Any, tmp_path: Path) -> None:
    base_url, _ = mock_llm_server
    # 1. Proactive x-ratelimit-remaining <= 1 routing
    p_specs = [_make_spec("low_remaining", base_url), _make_spec("healthy_next", base_url)]
    p_reg = ProviderRegistry(p_specs)
    vault = KeyVault(tmp_path / "s.yaml", environ={})
    for s in p_specs:
        vault.add_key(s.id, f"sk-pro-{s.id}-1234")
    p_cfg = AppConfig(workspace_dir=tmp_path / "ws", baddy=BaddyConfig(priority_order=["low_remaining", "healthy_next"]))

    async def _proactive() -> tuple[str, str]:
        async with AsyncLLMClient(timeout_seconds=5.0) as client:
            baddy = BaddyEngine(config=p_cfg, registry=p_reg, vault=vault, client=client)
            r1 = await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "1"}]))
            r2 = await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "2"}]))
            return r1.provider, r2.provider

    first_p, second_p = asyncio.run(_proactive())
    assert first_p == "low_remaining"
    assert second_p == "healthy_next"

    # 2. Mid-stream failure discards partial output and restarts cleanly on next provider
    s_specs = [_make_spec("midstream_fail", base_url), _make_spec("stream_ok", base_url)]
    s_reg = ProviderRegistry(s_specs)
    for s in s_specs:
        vault.add_key(s.id, f"sk-str-{s.id}-1234")
    s_cfg = AppConfig(workspace_dir=tmp_path / "ws", baddy=BaddyConfig(priority_order=["midstream_fail", "stream_ok"]))

    async def _stream_recover() -> Any:
        async with AsyncLLMClient(timeout_seconds=5.0) as client:
            baddy = BaddyEngine(config=s_cfg, registry=s_reg, vault=vault, client=client)
            return await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "stream"}], stream=True))

    s_resp = asyncio.run(_stream_recover())
    assert s_resp.provider == "stream_ok"
    assert s_resp.text == "Clean stream winner"
    assert "PARTIAL_BROKEN_" not in s_resp.text


def test_baddy_raises_all_providers_failed_when_no_keys_configured(tmp_path: Path) -> None:
    reg = ProviderRegistry([_make_spec("groq", "http://127.0.0.1:9")])
    vault = KeyVault(tmp_path / "empty_secrets.yaml", environ={})
    cfg = AppConfig(workspace_dir=tmp_path / "ws")

    async def _go() -> None:
        async with AsyncLLMClient(timeout_seconds=2.0) as client:
            baddy = BaddyEngine(config=cfg, registry=reg, vault=vault, client=client)
            await baddy.ask(LLMRequest(messages=[{"role": "user", "content": "hi"}]))

    with pytest.raises(AllProvidersFailed) as exc_info:
        asyncio.run(_go())
    assert exc_info.value.fix_hint
