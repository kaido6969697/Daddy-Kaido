"""Pluginkit CLI: package, install, scaffold, search."""

from __future__ import annotations

from pathlib import Path
import typer
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error

plugin_app = typer.Typer(help="Plugin ecosystem: package as .dkplugin, verify checksums, scaffold.")


@plugin_app.command("package")
def plugin_package(plugin_dir: Path = typer.Argument(..., help="Plugin directory"), out: Path = typer.Argument(..., help="Output .dkplugin path"), as_json: bool = JsonOpt) -> None:
    try:
        from daddykaido.pluginkit.package import package_plugin
        p = package_plugin(plugin_dir, out)
        emit_output({"ok": True, "path": str(p)}, as_json, f"Packaged {p}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@plugin_app.command("install")
def plugin_install(path: Path = typer.Argument(..., help="Path or URL to .dkplugin"), yes: bool = typer.Option(False, "--yes", help="Confirm install (shows permissions otherwise)"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.pluginkit.install import verify_and_install
        res = verify_and_install(path, config=rt.config, confirm=yes)
        if not res.get("ok") and res.get("needs_confirm"):
            perms = res.get("permissions", {})
            human = f"Permissions requested: {perms}\nRun with --yes to confirm install. Only install trusted plugins — Python plugins cannot be sandboxed."
            emit_output(res, as_json, human)
        else:
            emit_output(res, as_json, f"Installed to {res.get('installed_to')}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@plugin_app.command("new")
def plugin_new(type: str = typer.Argument(..., help="Plugin type (publisher, source, effect, etc.)"), name: str = typer.Argument(..., help="Plugin name"), out: Path = typer.Option(Path("."), "--out", help="Output dir"), as_json: bool = JsonOpt) -> None:
    try:
        from daddykaido.pluginkit.scaffold import scaffold_plugin
        dest = scaffold_plugin(type, name, out)
        emit_output({"ok": True, "path": str(dest)}, as_json, f"Scaffold at {dest}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@plugin_app.command("search")
def plugin_search(query: str = typer.Argument(...), index: str = typer.Option("", "--index", help="Index URL or path"), as_json: bool = JsonOpt) -> None:
    try:
        from daddykaido.pluginkit.registry_index import load_index, search_index
        idx_path = index or ""
        if not idx_path:
            emit_output({"ok": True, "plugins": [], "note": "No index configured (default none). Set --index URL."}, as_json, "No index configured.")
            return
        idx = load_index(idx_path)
        res = search_index(idx, query)
        emit_output({"ok": True, "plugins": res}, as_json, f"Found {len(res)} plugins")
    except Exception as exc:
        handle_cli_error(exc, as_json)
