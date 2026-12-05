"""Rich terminal 'Providers Hub' screen with live status table and interactive actions."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

from daddykaido import format_baddy_label
from daddykaido.config import AppConfig, CustomProviderConfig, save_config
from daddykaido.llm.client import AsyncLLMClient
from daddykaido.llm.health import HealthTracker
from daddykaido.llm.registry import ProviderRegistry, ProviderSpec
from daddykaido.llm.vault import KeyVault
from daddykaido.storage.db import StorageDB


def compute_provider_status(
    spec: ProviderSpec,
    config: AppConfig,
    vault: KeyVault,
    health: HealthTracker,
) -> tuple[str, str]:
    """Return (status_label, rich_style) for a provider row in the Providers Hub."""
    if spec.id in config.disabled_providers:
        return "disabled", "dim"
    keys = vault.get_keys(spec.id, key_env_var=spec.key_env_var)
    has_creds = bool(keys) or spec.local
    if not has_creds:
        return "no key", "grey58"

    snap = health.snapshot(spec.id)
    if snap["auth_disabled"]:
        return "failing (auth)", "bold red"
    if snap["cooldown_remaining_s"] > 0:
        return f"cooling down ({snap['cooldown_remaining_s']:.0f}s)", "yellow"
    if snap["last_error"] and snap["success_rate"] < 0.5:
        return "failing", "red"
    return "ready", "bold green"


def count_configured_providers(
    registry: ProviderRegistry,
    vault: KeyVault,
    config: AppConfig,
) -> int:
    """Count non-disabled cloud providers that currently have at least one API key."""
    count = 0
    disabled = set(config.disabled_providers)
    for spec in registry.list_all():
        if spec.id in disabled:
            continue
        if vault.get_keys(spec.id, key_env_var=spec.key_env_var):
            count += 1
    return count


def build_hub_snapshot(
    config: AppConfig,
    registry: ProviderRegistry,
    vault: KeyVault,
    health: HealthTracker | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable snapshot of all providers and Baddy state."""
    tracker = health or HealthTracker()
    rows: list[dict[str, Any]] = []
    for spec in registry.list_all():
        status_label, _ = compute_provider_status(spec, config, vault, tracker)
        masked = vault.get_masked_keys(spec.id, key_env_var=spec.key_env_var)
        rows.append(
            {
                "id": spec.id,
                "name": spec.name,
                "status": status_label,
                "keys_masked": masked,
                "requires_card": spec.requires_card,
                "trains_on_data": spec.trains_on_data,
                "local": spec.local,
                "signup_url": spec.signup_url,
                "models_hint": spec.models_hint,
                "limits_note": spec.limits_note,
            }
        )
    db = StorageDB(config.resolved_sqlite_path())
    return {
        "baddy_label": format_baddy_label(),
        "baddy_enabled": config.baddy.enabled,
        "baddy_mode": config.baddy.mode,
        "privacy_mode": config.baddy.privacy_mode,
        "configured_key_providers": count_configured_providers(registry, vault, config),
        "providers": rows,
        "license_policy": config.hunt.policy_preset,
        "asset_sources": build_sources_hub_rows(config, vault, db=db),
    }


def render_hub(
    config: AppConfig,
    registry: ProviderRegistry,
    vault: KeyVault,
    health: HealthTracker | None = None,
    console: Console | None = None,
) -> None:
    """Render the Rich Providers Hub dashboard table and Baddy toggle banner."""
    out = console or Console(legacy_windows=False)
    tracker = health or HealthTracker()
    baddy_label = format_baddy_label(out.file)
    toggle_state = "[bold green]ON[/bold green]" if config.baddy.enabled else "[bold red]OFF[/bold red]"
    privacy_state = "[bold cyan]ON[/bold cyan]" if config.baddy.privacy_mode else "OFF"
    ready_count = count_configured_providers(registry, vault, config)

    banner = (
        f"[bold magenta]{baddy_label}[/bold magenta]: {toggle_state}   |   "
        f"Mode: [bold]{config.baddy.mode}[/bold]   |   "
        f"Hedge: [bold]{config.baddy.hedge_after_ms}ms[/bold]   |   "
        f"Never-Stop: [bold]{config.baddy.never_stop}[/bold]   |   "
        f"Privacy Mode: {privacy_state}   |   "
        f"Providers w/ Keys: [bold]{ready_count}[/bold]\n"
        "[dim]Note: Free-tier limits change often and are approximate community hints only—always check each provider's signup page.[/dim]"
    )
    out.print(Panel(banner, title="Daddy Kaido — Providers Hub", border_style="magenta"))

    table = Table(show_header=True, header_style="bold cyan", expand=True)
    table.add_column("ID", style="bold", no_wrap=True)
    table.add_column("Provider")
    table.add_column("Status", no_wrap=True)
    table.add_column("Keys", no_wrap=True)
    table.add_column("Card?", justify="center", no_wrap=True)
    table.add_column("Trains on Data?", justify="center", no_wrap=True)
    table.add_column("Signup / Docs URL")

    for spec in registry.list_all():
        status_text, style = compute_provider_status(spec, config, vault, tracker)
        masked_keys = vault.get_masked_keys(spec.id, key_env_var=spec.key_env_var)
        key_cell = ", ".join(masked_keys) if masked_keys else ("(local)" if spec.local else "-")

        if spec.trains_on_data == "true":
            trains_cell = Text("YES (!)", style="bold yellow")
        elif spec.trains_on_data == "unknown":
            trains_cell = Text("unknown (!)", style="yellow")
        else:
            trains_cell = Text("no", style="green")

        card_style = "green" if spec.requires_card == "false" else ("red" if spec.requires_card == "true" else "yellow")
        table.add_row(
            spec.id,
            spec.name,
            Text(status_text, style=style),
            key_cell,
            Text(spec.requires_card, style=card_style),
            trains_cell,
            spec.signup_url or spec.base_url or "(verify URL)",
        )

    out.print(table)

    from daddykaido.hunt.sources.base import build_sources_hub_rows

    src_rows = build_sources_hub_rows(config, vault, db=StorageDB(config.resolved_sqlite_path()))
    src_table = Table(
        title=f"Asset Sources Tab (License Policy: {config.hunt.policy_preset})",
        show_header=True,
        header_style="bold green",
        expand=True,
    )
    src_table.add_column("Source", style="bold", no_wrap=True)
    src_table.add_column("Status", no_wrap=True)
    src_table.add_column("Needs Key?", justify="center", no_wrap=True)
    src_table.add_column("Keys", no_wrap=True)
    src_table.add_column("Quota Rem.", justify="right", no_wrap=True)
    src_table.add_column("Signup / Terms URL")
    for sr in src_rows:
        st_style = "bold green" if sr["status"] == "ready" else ("dim" if sr["status"] == "disabled" else "yellow")
        q_str = str(sr["quota_remaining"]) if sr["quota_remaining"] is not None else "windowed"
        src_table.add_row(
            sr["id"],
            Text(sr["status"], style=st_style),
            "yes" if sr["needs_key"] else "no",
            ", ".join(sr["keys_masked"]) if sr["keys_masked"] else "-",
            q_str,
            sr["signup_url"],
        )
    out.print(src_table)
    out.print(
        "[dim]Actions: [1] Add LLM key  [2] Remove LLM key  [3] Test LLM  [4] Enable/Disable LLM  "
        f"[5] Priority  [6] Custom LLM  [7] Toggle {baddy_label}  [8] Asset Source key/toggle/policy  [q] Quit[/dim]"
    )


def run_hub_interactive(
    config: AppConfig,
    registry: ProviderRegistry,
    vault: KeyVault,
    health: HealthTracker | None = None,
    config_path: Path | None = None,
    console: Console | None = None,
    interactive: bool | None = None,
) -> None:
    """Display the Providers Hub and optionally run interactive menu loop when attached to a TTY."""
    out = console or Console(legacy_windows=False)
    tracker = health or HealthTracker()
    is_tty = interactive if interactive is not None else bool(sys.stdin and sys.stdin.isatty())

    render_hub(config, registry, vault, health=tracker, console=out)
    if not is_tty:
        return

    while True:
        choice = Prompt.ask("Hub action", choices=["1", "2", "3", "4", "5", "6", "7", "8", "q"], default="q", console=out)
        if choice == "q":
            break
        if choice == "1":
            pid = Prompt.ask("Provider ID", console=out).strip()
            spec = registry.require(pid)
            raw_key = Prompt.ask(f"Enter API key for {spec.name}", password=True, console=out)
            extra: dict[str, str] = {}
            for ef in spec.extra_fields:
                extra[ef] = Prompt.ask(f"Enter {ef}", console=out).strip()
            masked = vault.add_key(pid, raw_key, extra=extra or None)
            out.print(f"[green]Added key {masked} for {pid}.[/green]")
        elif choice == "2":
            pid = Prompt.ask("Provider ID", console=out).strip()
            removed = vault.remove_key(pid)
            out.print(f"[yellow]Removed {removed} key(s) for {pid}.[/yellow]")
        elif choice == "3":
            pid = Prompt.ask("Provider ID to test", console=out).strip()
            spec = registry.require(pid)
            keys = vault.get_keys(pid, key_env_var=spec.key_env_var) or (["local"] if spec.local else [])
            if not keys:
                out.print(f"[red]No key configured for {pid}.[/red]")
            else:
                async def _ping() -> dict[str, Any]:
                    async with AsyncLLMClient(timeout_seconds=15.0) as cl:
                        return await cl.ping_test(spec, api_key=keys[0], extra_fields=vault.get_extra(pid))
                res = asyncio.run(_ping())
                out.print(f"[green]Ping OK:[/green] {res}")
        elif choice == "4":
            pid = Prompt.ask("Provider ID to toggle enable/disable", console=out).strip()
            if pid in config.disabled_providers:
                config.disabled_providers.remove(pid)
            else:
                config.disabled_providers.append(pid)
            save_config(config, config_path)
        elif choice == "5":
            order_raw = Prompt.ask("Comma-separated priority provider IDs", console=out)
            config.baddy.priority_order = [p.strip() for p in order_raw.split(",") if p.strip()]
            save_config(config, config_path)
        elif choice == "6":
            cid = Prompt.ask("Custom provider ID", console=out).strip()
            cname = Prompt.ask("Display name", default=cid, console=out).strip()
            curl = Prompt.ask("OpenAI-compatible base_url", console=out).strip()
            cmodel = Prompt.ask("Default model name", console=out).strip()
            ckey = Prompt.ask("API key (leave blank if local)", password=True, default="", console=out)
            custom = CustomProviderConfig(id=cid, name=cname, base_url=curl, default_model=cmodel)
            config.custom_providers.append(custom)
            registry.add_custom(custom)
            if ckey.strip():
                vault.add_key(cid, ckey.strip())
            save_config(config, config_path)
        elif choice == "7":
            config.baddy.enabled = not config.baddy.enabled
            save_config(config, config_path)
        elif choice == "8":
            sub = Prompt.ask("Asset action", choices=["key", "toggle", "policy"], default="key", console=out)
            if sub == "key":
                sid = Prompt.ask("Source ID (pexels/pixabay/nasa/openverse)", console=out).strip().lower()
                skey = Prompt.ask(f"Enter API key for {sid}", password=True, console=out)
                out.print(f"[green]Saved service key {vault.add_service_key(sid, skey)} for {sid}.[/green]")
            elif sub == "toggle":
                sid = Prompt.ask("Source ID to toggle", console=out).strip().lower()
                if sid in config.hunt.sources:
                    config.hunt.sources[sid].enabled = not config.hunt.sources[sid].enabled
                    save_config(config, config_path)
            elif sub == "policy":
                pol = Prompt.ask("License policy", choices=["strict", "relaxed", "custom"], default=config.hunt.policy_preset, console=out)
                config.hunt.policy_preset = pol  # type: ignore[assignment]
                save_config(config, config_path)
        render_hub(config, registry, vault, health=tracker, console=out)
