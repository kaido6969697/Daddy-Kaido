"""Permissions for MCP tools: read-only by default, workspace-restricted, no secrets."""

from __future__ import annotations

from pathlib import Path
from daddykaido.config import AppConfig, load_config

DENIED_PATHS = {"/etc", "/root"}


def is_path_allowed(path: Path, config: AppConfig | None = None) -> bool:
    cfg = config or load_config()
    ws = cfg.ensure_workspace().root.resolve()
    try:
        p = Path(path).resolve()
        return str(p).startswith(str(ws))
    except Exception:
        return False


def can_write(allow_write: bool) -> bool:
    return bool(allow_write)


def secrets_check(payload: dict) -> dict:
    """Strip secrets from any payload before returning to LLM."""
    # never return api keys
    out = {}
    for k, v in payload.items():
        lk = k.lower()
        if "key" in lk or "secret" in lk or "token" in lk or "password" in lk:
            out[k] = "[REDACTED]"
        else:
            out[k] = v
    return out


def check_tool_allowed(tool: str, allow_write: bool) -> tuple[bool, str]:
    write_tools = {"make_video", "apply_commands", "render_draft", "qa_run", "publish_pack"}
    if tool in write_tools and not allow_write:
        return False, "Write tools require --allow-write"
    return True, ""
