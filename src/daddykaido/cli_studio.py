"""Studio CLI: daddykaido studio [--port 8765] [--lan] [--open]"""

from __future__ import annotations

from pathlib import Path
import typer
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error

studio_app = typer.Typer(help="Local Studio web app (127.0.0.1, token-protected).")


@studio_app.command("studio")
def cmd_studio(
    port: int = typer.Option(8765, "--port", help="Port to bind"),
    lan: bool = typer.Option(False, "--lan", help="Allow LAN access (0.0.0.0) with warning"),
    open_browser: bool = typer.Option(False, "--open", help="Open browser automatically"),
    as_json: bool = JsonOpt,
) -> None:
    """Start Studio (vanilla JS, offline, PWA, token-protected)."""
    try:
        from daddykaido.studio.server import run_studio
        run_studio(port=port, lan=lan, open_browser=open_browser)
    except Exception as exc:
        handle_cli_error(exc, as_json)

# Alias so `daddykaido studio` works as top-level command (Typer add_typer handles it)
# Also expose as single command
@studio_app.callback(invoke_without_command=True)
def studio_root(ctx: typer.Context, port: int = typer.Option(8765, "--port"), lan: bool = typer.Option(False, "--lan"), open_browser: bool = typer.Option(False, "--open")) -> None:
    if ctx.invoked_subcommand is None:
        try:
            from daddykaido.studio.server import run_studio
            run_studio(port=port, lan=lan, open_browser=open_browser)
        except Exception as exc:
            handle_cli_error(exc, False)
