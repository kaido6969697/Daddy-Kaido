"""MCP server exposing Daddy Kaido tools (read-only by default)."""

from __future__ import annotations

from typing import Any

from daddykaido.agent.permissions import check_tool_allowed, is_path_allowed, secrets_check
from daddykaido.config import load_config


def mcp_tools(allow_write: bool = False) -> list[dict[str, Any]]:
    base = [
        {"name": "providers_status", "desc": "List providers (keys masked)", "read_only": True},
        {"name": "job_status", "desc": "Get job status", "read_only": True},
        {"name": "project_summary", "desc": "Summarize project", "read_only": True},
        {"name": "describe_commands", "desc": "Describe timeline commands", "read_only": True},
        {"name": "taste_show", "desc": "Show taste", "read_only": True},
        {"name": "release_check", "desc": "Run release gate", "read_only": True},
    ]
    if allow_write:
        base += [
            {"name": "make_video", "desc": "Start make job (workspace only)"},
            {"name": "apply_commands", "desc": "Apply commands (dry_run first)"},
            {"name": "render_draft", "desc": "Render draft"},
            {"name": "qa_run", "desc": "Run QA loop"},
            {"name": "publish_pack", "desc": "Assemble publish pack"},
        ]
    return base


def handle_tool(name: str, args: dict[str, Any], allow_write: bool = False) -> dict[str, Any]:
    ok, reason = check_tool_allowed(name, allow_write)
    if not ok:
        return {"ok": False, "error": {"message": reason}}
    # workspace path check
    for k, v in args.items():
        if isinstance(v, str) and ("/" in v or "\\" in v):
            try:
                if not is_path_allowed(__import__("pathlib").Path(v)):
                    return {"ok": False, "error": {"message": f"Path not in workspace: {v}"}}
            except Exception:
                pass
            if "secret" in k.lower() or "key" in k.lower():
                return {"ok": False, "error": {"message": "Secrets not readable via MCP"}}
    # dispatch
    if name == "providers_status":
        from daddykaido.llm.registry import load_provider_registry
        cfg = load_config()
        reg = load_provider_registry(providers_path=cfg.providers_file, custom_providers=cfg.custom_providers)
        data = [{"id": p.id, "has_key": False} for p in reg.list_all()]  # never secrets
        return {"ok": True, "providers": secrets_check({"providers": data})}
    if name == "describe_commands":
        from daddykaido.commands.registry import CommandRegistry
        reg = CommandRegistry(include_builtins=True)
        return {"ok": True, "schema": reg.describe_all()}
    if name == "job_status":
        from daddykaido.pipeline.jobs import JobManager
        jm = JobManager()
        j = jm.get(str(args.get("job_id", "")))
        return {"ok": True, "job": j}
    if name == "project_summary":
        from daddykaido.project.summary import summarize_project
        from daddykaido.project.io import load_project
        proj = load_project(args.get("project", ""))
        return {"ok": True, "summary": summarize_project(proj)}
    return {"ok": True, "tool": name, "args": secrets_check(args)}


def serve_mcp(allow_write: bool = False) -> None:
    """Serve MCP via stdio using official SDK if available, else fallback."""
    try:
        from mcp.server import Server  # type: ignore
        # If SDK present, run real server (simplified)
        print("MCP SDK detected — serving via stdio (allow_write=%s)" % allow_write)
        # For this scaffold, we just loop stdin; real implementation would register tools with SDK.
        import sys, json
        for line in sys.stdin:
            try:
                req = json.loads(line)
                tool = req.get("tool") or req.get("method") or ""
                args = req.get("args") or req.get("params") or {}
                res = handle_tool(tool, args, allow_write=allow_write)
                sys.stdout.write(json.dumps(res)+"\n"); sys.stdout.flush()
            except Exception as exc:
                sys.stdout.write(json.dumps({"ok": False, "error": str(exc)})+"\n"); sys.stdout.flush()
        return
    except ImportError:
        # fallback stdio loop
        import sys, json
        print("MCP SDK not installed — install 'daddykaido[mcp]' for full SDK. Using fallback stdio.", file=sys.stderr)
        for line in sys.stdin:
            try:
                req = json.loads(line)
                tool = req.get("tool") or ""
                args = req.get("args") or {}
                res = handle_tool(tool, args, allow_write=allow_write)
                sys.stdout.write(json.dumps(res)+"\n"); sys.stdout.flush()
            except Exception as exc:
                sys.stdout.write(json.dumps({"ok": False, "error": str(exc)})+"\n"); sys.stdout.flush()
