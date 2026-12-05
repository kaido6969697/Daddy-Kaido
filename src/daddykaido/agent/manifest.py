"""Agent manifest: versioned machine-readable description."""

from __future__ import annotations

from typing import Any

from daddykaido import __version__


def build_agent_manifest() -> dict[str, Any]:
    """Return manifest with commands, CLI schemas, workflows, error codes."""
    from daddykaido.commands.registry import CommandRegistry
    reg = CommandRegistry(include_builtins=True)
    commands_schema = reg.describe_all()
    cli_commands = [
        {"name": "make", "desc": "One-command pipeline", "json": True},
        {"name": "make-batch", "desc": "Batch process folder", "json": True},
        {"name": "doctor", "desc": "Consolidated health check", "json": True},
        {"name": "debug-bundle", "desc": "Redacted debug bundle", "json": True},
        {"name": "clean", "desc": "Prune caches", "json": True},
        {"name": "studio", "desc": "Local Studio", "json": False},
        {"name": "taste show|explain|reset|freeze|export|import", "desc": "Taste memory", "json": True},
        {"name": "channel new|list|use|edit|export", "desc": "Channel kits", "json": True},
        {"name": "publish pack|titles|thumbnails", "desc": "Publishing pack", "json": True},
        {"name": "agent-manifest", "desc": "This manifest", "json": True},
        {"name": "mcp serve", "desc": "MCP server", "json": False},
    ]
    workflows = {
        "make": ["setup -> hear -> brain -> hunt -> audio_hunt -> render_draft -> qa_loop -> variants -> render_final -> release_gate -> publish_pack"],
        "fix": ["qa inspect -> qa fix -> qa loop"],
        "variants": ["qa variants -> render -> score"],
        "publish": ["publish titles -> publish pack"],
    }
    error_codes = {
        "CONFIG_ERROR": "Check config.yaml or DK_* env",
        "PROJECT_ERROR": "Check project JSON",
        "LLM_ERROR": "Add provider keys via providers Hub",
        "HUNT_ERROR": "Check hunter sources/quotas",
        "RENDER_ERROR": "Check FFmpeg and disk",
        "QA_ERROR": "Check qa_journal.md",
        "HOST_REJECTED": "Host/Origin not allowed (DNS rebinding protection)",
        "UNAUTHORIZED": "Missing access token",
    }
    return {
        "version": __version__,
        "commands": commands_schema,
        "cli": cli_commands,
        "workflows": workflows,
        "error_codes": error_codes,
        "agent_loop": "1. describe_commands --json 2. dry_run apply_commands 3. make_video job_status loop",
        "security": "Zero telemetry; only LLM and asset-source calls leave machine. Tokens required. No secrets in responses.",
    }
