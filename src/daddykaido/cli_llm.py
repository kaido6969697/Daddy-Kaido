"""Typer subcommands for Providers Hub, API key management, Baddy toggle, and LLM ask."""

from __future__ import annotations

import asyncio
from typing import Optional

import typer

from daddykaido import format_baddy_label
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.config import CustomProviderConfig, save_config
from daddykaido.errors import LLMError
from daddykaido.llm.adapters import LLMRequest
from daddykaido.llm.baddy import BaddyEngine
from daddykaido.llm.client import AsyncLLMClient
from daddykaido.llm.hub import build_hub_snapshot, render_hub

providers_app = typer.Typer(help="Manage LLM providers and API keys.")
baddy_app = typer.Typer(help="Control Baddy ('Yes 🫦 Daddy') automatic failover engine.")
llm_app = typer.Typer(help="Send prompts through the LLM Hub and Baddy.")


@providers_app.command("list")
def providers_list(as_json: bool = JsonOpt) -> None:
    """List all registered LLM providers and their current status."""
    try:
        rt = RuntimeBundle()
        if as_json:
            emit_output(build_hub_snapshot(rt.config, rt.registry, rt.vault), as_json=True)
        else:
            render_hub(rt.config, rt.registry, rt.vault, console=rt.console)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@providers_app.command("add-key")
def providers_add_key(
    provider_id: str = typer.Argument(..., help="Provider ID (e.g. groq, google_ai_studio)."),
    api_key: str = typer.Argument(..., help="Raw API key string."),
    account_id: Optional[str] = typer.Option(None, "--account-id", help="Extra account_id (for Cloudflare)."),
    as_json: bool = JsonOpt,
) -> None:
    """Store an API key securely in the vault (~/.daddykaido/secrets.yaml)."""
    try:
        rt = RuntimeBundle()
        rt.registry.require(provider_id)
        extra = {"account_id": account_id} if account_id else None
        masked = rt.vault.add_key(provider_id, api_key, extra=extra)
        emit_output(
            {"ok": True, "provider": provider_id, "masked_key": masked},
            as_json,
            f"[green]Saved key {masked} for '{provider_id}'.[/green]",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@providers_app.command("remove-key")
def providers_remove_key(
    provider_id: str = typer.Argument(..., help="Provider ID."),
    index: Optional[int] = typer.Option(None, "--index", help="Optional 0-based key index."),
    as_json: bool = JsonOpt,
) -> None:
    """Remove stored API key(s) for a provider."""
    try:
        rt = RuntimeBundle()
        removed = rt.vault.remove_key(provider_id, index=index)
        emit_output(
            {"ok": True, "provider": provider_id, "removed": removed},
            as_json,
            f"Removed {removed} key(s) for '{provider_id}'.",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@providers_app.command("test")
def providers_test(
    provider_id: str = typer.Argument(..., help="Provider ID to ping."),
    model: Optional[str] = typer.Option(None, "--model", help="Optional model override."),
    as_json: bool = JsonOpt,
) -> None:
    """Run a 1-token ping test against a provider."""
    try:
        rt = RuntimeBundle()
        spec = rt.registry.require(provider_id)
        keys = rt.vault.get_keys(provider_id, key_env_var=spec.key_env_var) or (["local"] if spec.local else [])
        if not keys:
            raise LLMError(
                f"No key configured for '{provider_id}'.",
                fix_hint=f"Run 'daddykaido providers add-key {provider_id} <KEY>'.",
            )

        async def _run() -> dict[str, object]:
            async with AsyncLLMClient(timeout_seconds=20.0) as client:
                return await client.ping_test(
                    spec, api_key=keys[0], model=model, extra_fields=rt.vault.get_extra(provider_id)
                )

        res = asyncio.run(_run())
        emit_output(
            res,
            as_json,
            f"[green]Provider '{provider_id}' OK[/green] (model={res['model']}, latency={res['latency_ms']}ms)",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@providers_app.command("enable")
def providers_enable(provider_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Enable a previously disabled provider."""
    try:
        rt = RuntimeBundle()
        rt.registry.require(provider_id)
        rt.config.disabled_providers = [p for p in rt.config.disabled_providers if p != provider_id]
        save_config(rt.config, rt.config_path)
        emit_output({"ok": True, "provider": provider_id, "enabled": True}, as_json, f"Enabled '{provider_id}'.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@providers_app.command("disable")
def providers_disable(provider_id: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    """Disable a provider from being used by Baddy."""
    try:
        rt = RuntimeBundle()
        rt.registry.require(provider_id)
        if provider_id not in rt.config.disabled_providers:
            rt.config.disabled_providers.append(provider_id)
        save_config(rt.config, rt.config_path)
        emit_output({"ok": True, "provider": provider_id, "enabled": False}, as_json, f"Disabled '{provider_id}'.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@providers_app.command("add-custom")
def providers_add_custom(
    provider_id: str = typer.Argument(..., help="Unique provider slug."),
    base_url: str = typer.Argument(..., help="OpenAI-compatible base URL."),
    model: str = typer.Option("gpt-4o-mini", "--model", help="Default model ID."),
    name: Optional[str] = typer.Option(None, "--name", help="Human-readable name."),
    api_key: Optional[str] = typer.Option(None, "--key", help="Optional API key to store in vault."),
    local: bool = typer.Option(False, "--local", help="Mark as local keyless server."),
    as_json: bool = JsonOpt,
) -> None:
    """Register any custom OpenAI-compatible provider endpoint."""
    try:
        rt = RuntimeBundle()
        entry = CustomProviderConfig(
            id=provider_id, name=name or provider_id, base_url=base_url, default_model=model, local=local
        )
        rt.config.custom_providers = [c for c in rt.config.custom_providers if c.id != provider_id] + [entry]
        if provider_id not in rt.config.baddy.priority_order:
            rt.config.baddy.priority_order.append(provider_id)
        save_config(rt.config, rt.config_path)
        masked = rt.vault.add_key(provider_id, api_key) if api_key else ""
        emit_output(
            {"ok": True, "provider": provider_id, "base_url": base_url, "masked_key": masked},
            as_json,
            f"[green]Added custom provider '{provider_id}' ({base_url}).[/green]",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@baddy_app.command("status")
def baddy_status(as_json: bool = JsonOpt) -> None:
    """Show Baddy ('Yes 🫦 Daddy') failover configuration."""
    try:
        rt = RuntimeBundle()
        label = format_baddy_label()
        data = {"label": label, **rt.config.baddy.model_dump()}
        emit_output(
            data,
            as_json,
            f"{label}: {'ON' if data['enabled'] else 'OFF'} | mode={data['mode']} | hedge={data['hedge_after_ms']}ms | privacy={data['privacy_mode']}",
        )
    except Exception as exc:
        handle_cli_error(exc, as_json)


@baddy_app.command("on")
def baddy_on(as_json: bool = JsonOpt) -> None:
    """Turn 'Yes 🫦 Daddy' automatic failover ON."""
    try:
        rt = RuntimeBundle()
        rt.config.baddy.enabled = True
        save_config(rt.config, rt.config_path)
        label = format_baddy_label()
        emit_output({"ok": True, "label": label, "enabled": True}, as_json, f"[bold green]{label} is now ON.[/bold green]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@baddy_app.command("off")
def baddy_off(as_json: bool = JsonOpt) -> None:
    """Turn 'Yes 🫦 Daddy' automatic failover OFF."""
    try:
        rt = RuntimeBundle()
        rt.config.baddy.enabled = False
        save_config(rt.config, rt.config_path)
        label = format_baddy_label()
        emit_output({"ok": True, "label": label, "enabled": False}, as_json, f"[yellow]{label} is now OFF.[/yellow]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@llm_app.command("ask")
def llm_ask(
    prompt: str = typer.Argument(..., help="Prompt text to send through Baddy."),
    require_json: bool = typer.Option(False, "--require-json", help="Require valid JSON output."),
    max_tokens: int = typer.Option(256, "--max-tokens"),
    as_json: bool = JsonOpt,
) -> None:
    """Send a prompt through Baddy and print response, provider, model, latency, and attempts."""
    try:
        rt = RuntimeBundle()
        req = LLMRequest(
            messages=[{"role": "user", "content": prompt}],
            require=["json"] if require_json else [],
            max_tokens=max_tokens,
        )

        async def _run() -> dict[str, object]:
            async with AsyncLLMClient() as client:
                engine = BaddyEngine(
                    config=rt.config, registry=rt.registry, vault=rt.vault, client=client, logger=rt.logger
                )
                resp = await engine.ask(req)
                return resp.model_dump(exclude={"headers"})

        out = asyncio.run(_run())
        human = (
            f"{out['text']}\n\n"
            f"[dim]provider={out['provider']} | model={out['model']} | latency={out['latency_ms']}ms | attempts={out['attempts']}[/dim]"
        )
        emit_output({"ok": True, **out}, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)
