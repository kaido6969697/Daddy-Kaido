"""Granular per-command, per-classifier, adapter, and CLI edge-case tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from daddykaido.cli import app
from daddykaido.commands import CommandRegistry
from daddykaido.errors import CommandError, LLMError
from daddykaido.llm.adapters import LLMRequest
from daddykaido.llm.baddy import BaddyEngine
from daddykaido.llm.client import AsyncLLMClient
from daddykaido.llm.health import ErrorCategory, HealthTracker, classify_http_error, validate_response_content
from daddykaido.llm.registry import ProviderRegistry, ProviderSpec
from daddykaido.llm.vault import KeyVault
from daddykaido.project.models import Asset, Project

runner = CliRunner()


@pytest.mark.parametrize(
    ("status_code", "body", "expected"),
    [
        (401, "invalid api key", ErrorCategory.AUTH),
        (403, "forbidden", ErrorCategory.AUTH),
        (404, "model not found", ErrorCategory.MODEL_NOT_FOUND),
        (429, "rate limit reached", ErrorCategory.RATE_LIMIT),
        (429, "insufficient_quota billing", ErrorCategory.QUOTA_EXHAUSTED),
        (402, "payment required", ErrorCategory.QUOTA_EXHAUSTED),
        (502, "bad gateway", ErrorCategory.SERVER),
        (503, "unavailable", ErrorCategory.SERVER),
    ],
)
def test_http_error_classifier_categories(status_code: int, body: str, expected: ErrorCategory) -> None:
    classified = classify_http_error(status_code, body, {"Retry-After": "3"})
    assert classified.category == expected
    assert classified.fix_hint


def test_response_content_validator_catches_empty_and_invalid_json() -> None:
    assert validate_response_content("") is not None
    assert validate_response_content("not json", require_json=True) is not None
    assert validate_response_content('```json\n{"a": 1}\n```', require_json=True) is None


def test_health_tracker_auth_disable_and_key_rotation() -> None:
    tracker = HealthTracker()
    auth_fail = classify_http_error(401, "unauthorized")
    tracker.record_failure("groq", auth_fail, key_fingerprint="fp_old")
    assert tracker.is_available("groq", key_fingerprint="fp_old") is False
    assert tracker.is_available("groq", key_fingerprint="fp_new") is True


def test_cloudflare_provider_requires_account_id_interpolation() -> None:
    spec = ProviderSpec(
        id="cloudflare_workers_ai",
        name="CF",
        base_url="https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
        extra_fields=["account_id"],
    )
    with pytest.raises(LLMError):
        spec.resolve_base_url({})
    assert "acct_99" in spec.resolve_base_url({"account_id": "acct_99"})


def test_locked_track_blocks_clip_mutation() -> None:
    proj = Project(assets={"a1": Asset(id="a1", path="v.mp4", type="video", duration=5.0)})
    reg = CommandRegistry()
    reg.create("add_track", proj, kind="video", track_id="v_locked", locked=True).execute()
    with pytest.raises(CommandError):
        reg.create("add_clip", proj, track_id="v_locked", asset_id="a1", start=0.0, duration=1.0).execute()


def test_split_clip_outside_bounds_raises_command_error() -> None:
    proj = Project(assets={"a1": Asset(id="a1", path="v.mp4", type="video", duration=5.0)})
    reg = CommandRegistry()
    reg.create("add_track", proj, kind="video", track_id="v1").execute()
    reg.create("add_clip", proj, track_id="v1", asset_id="a1", start=1.0, duration=2.0, clip_id="c1").execute()
    with pytest.raises(CommandError):
        reg.create("split_clip", proj, clip_id="c1", split_time=0.5).execute()


def test_baddy_off_mode_uses_single_default_provider_and_reports_errors(tmp_path: Path) -> None:
    from daddykaido.config import AppConfig, BaddyConfig

    spec = ProviderSpec(id="groq", name="Groq", base_url="http://127.0.0.1:9/v1")
    reg = ProviderRegistry([spec])
    vault = KeyVault(tmp_path / "s.yaml", environ={})
    cfg = AppConfig(workspace_dir=tmp_path / "ws", default_provider="groq", baddy=BaddyConfig(enabled=False))

    async def _go() -> None:
        async with AsyncLLMClient(timeout_seconds=1.0) as cl:
            engine = BaddyEngine(config=cfg, registry=reg, vault=vault, client=cl)
            await engine.ask(LLMRequest(messages=[{"role": "user", "content": "hi"}]))

    with pytest.raises(LLMError) as exc_info:
        asyncio.run(_go())
    assert "Baddy is OFF" in exc_info.value.message


def test_cli_custom_provider_and_llm_ask_against_mock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class SimpleHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            raw = json.dumps({"model": "custom-m1", "choices": [{"message": {"content": "Hello from mock CLI!"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), SimpleHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        cfg_path = tmp_path / "config.yaml"
        monkeypatch.setenv("DK_CONFIG_PATH", str(cfg_path))
        monkeypatch.setenv("DK_WORKSPACE_DIR", str(tmp_path / "ws"))
        monkeypatch.setenv("DK_SECRETS_FILE", str(tmp_path / "secrets.yaml"))

        r_add = runner.invoke(
            app,
            [
                "providers",
                "add-custom",
                "local_mock",
                f"http://127.0.0.1:{port}/v1",
                "--model",
                "custom-m1",
                "--key",
                "sk-mockkey123456",
                "--json",
            ],
        )
        assert r_add.exit_code == 0

        r_test = runner.invoke(app, ["providers", "test", "local_mock", "--json"])
        assert r_test.exit_code == 0 and json.loads(r_test.stdout)["ok"] is True

        r_ask = runner.invoke(app, ["llm", "ask", "Give me a hook idea", "--json"])
        assert r_ask.exit_code == 0
        ask_payload: dict[str, Any] = json.loads(r_ask.stdout)
        assert ask_payload["ok"] is True
        assert ask_payload["provider"] == "local_mock"
        assert "Hello from mock CLI!" in ask_payload["text"]
    finally:
        srv.shutdown()
        srv.server_close()
