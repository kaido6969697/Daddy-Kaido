"""Agent CLI: agent-manifest and mcp serve."""

from __future__ import annotations

import typer
from daddykaido.cli_support import JsonOpt, emit_output, handle_cli_error

agent_app = typer.Typer(help="Agent interfaces: manifest + MCP server (read-only by default).")


@agent_app.command("manifest")
def agent_manifest_cmd(as_json: bool = JsonOpt) -> None:
    try:
        from daddykaido.agent.manifest import build_agent_manifest
        m = build_agent_manifest()
        emit_output(m, True, "")
    except Exception as exc:
        handle_cli_error(exc, True)


@agent_app.command("serve")
def mcp_serve_cmd(allow_write: bool = typer.Option(False, "--allow-write", help="Enable write tools"), as_json: bool = JsonOpt) -> None:
    try:
        from daddykaido.agent.mcp_server import serve_mcp
        serve_mcp(allow_write=allow_write)
    except Exception as exc:
        handle_cli_error(exc, as_json)
