"""CLI for taste and channels."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error

taste_app = typer.Typer(help="Taste learning memory (local, transparent, resettable).")
channel_app = typer.Typer(help="Channel kits (presets per channel).")


@taste_app.command("show")
def taste_show(as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.profile import compute_taste_profile, is_frozen
        items = compute_taste_profile(config=rt.config)
        frozen = is_frozen(config=rt.config)
        payload = {"ok": True, "frozen": frozen, "items": [{"key": it.key, "value": it.value, "evidence_count": it.evidence_count, "confidence": it.confidence, "explanation": it.explanation, "weight_adjust": it.weight_adjust} for it in items]}
        human = f"Taste (frozen={frozen}): {len(items)} items\n" + "\n".join(f"- {it.key}={it.value} ({it.evidence_count} ev, {it.confidence:.2f})" for it in items) or "(no taste yet; need 3 signals per key)"
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@taste_app.command("explain")
def taste_explain(key: str = typer.Argument(..., help="Taste key to explain"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.explain import explain_key
        msg = explain_key(key, config=rt.config)
        emit_output({"ok": True, "key": key, "explanation": msg}, as_json, msg)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@taste_app.command("reset")
def taste_reset(yes: bool = typer.Option(False, "--yes", help="Confirm reset"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        if not yes and not as_json:
            rt.console.print("[yellow]Pass --yes to confirm taste reset[/yellow]")
            raise typer.Exit(code=1)
        from daddykaido.taste.profile import reset_taste
        reset_taste(config=rt.config)
        emit_output({"ok": True, "reset": True}, as_json, "Taste reset.")
    except typer.Exit:
        raise
    except Exception as exc:
        handle_cli_error(exc, as_json)


@taste_app.command("freeze")
def taste_freeze(as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.profile import set_frozen
        set_frozen(True, config=rt.config)
        emit_output({"ok": True, "frozen": True}, as_json, "Taste frozen (learning paused).")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@taste_app.command("unfreeze")
def taste_unfreeze(as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.profile import set_frozen
        set_frozen(False, config=rt.config)
        emit_output({"ok": True, "frozen": False}, as_json, "Taste unfrozen.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@taste_app.command("export")
def taste_export(path: Path = typer.Argument(..., help="Export JSON path"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.explain import export_taste
        out = export_taste(path, config=rt.config)
        emit_output({"ok": True, "path": str(out)}, as_json, f"Exported taste to {out}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@taste_app.command("import")
def taste_import(path: Path = typer.Argument(..., help="Import JSON path"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.explain import import_taste
        n = import_taste(path, config=rt.config)
        emit_output({"ok": True, "imported": n}, as_json, f"Imported {n} taste items.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@channel_app.command("new")
def channel_new(name: str = typer.Argument(...), niche: str = typer.Option("general", "--niche"), language: str = typer.Option("en", "--language"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.channel import ChannelKit, save_channel
        kit = ChannelKit(name=name, niche=niche, language=language)
        save_channel(kit, config=rt.config)
        emit_output({"ok": True, "channel": kit.model_dump()}, as_json, f"Created channel '{name}' ({niche}, {language})")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@channel_app.command("list")
def channel_list(as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.channel import list_channels
        kits = list_channels(config=rt.config)
        payload = {"ok": True, "channels": [k.model_dump() for k in kits]}
        human = "\n".join(f"- {k.name} ({k.niche}, {k.language}) style={k.style_preset}" for k in kits) or "(no channels)"
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@channel_app.command("use")
def channel_use(name: str = typer.Argument(...), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.channel import use_channel
        use_channel(name, config=rt.config)
        emit_output({"ok": True, "active": name}, as_json, f"Active channel: {name}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@channel_app.command("edit")
def channel_edit(name: str = typer.Argument(...), set_kv: str = typer.Option("", "--set", help="key=value to update (e.g., style_preset=tech-clean)"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.channel import load_channel, save_channel
        kit = load_channel(name, config=rt.config)
        if not kit:
            raise ValueError(f"Channel '{name}' not found")
        if set_kv and "=" in set_kv:
            k, v = set_kv.split("=", 1)
            if hasattr(kit, k.strip()):
                setattr(kit, k.strip(), v.strip())
                save_channel(kit, config=rt.config)
        emit_output({"ok": True, "channel": kit.model_dump()}, as_json, f"Channel '{name}' updated.")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@channel_app.command("export")
def channel_export(name: str = typer.Argument(...), path: Path = typer.Argument(..., help="Export JSON path"), as_json: bool = JsonOpt) -> None:
    try:
        rt = RuntimeBundle()
        from daddykaido.taste.channel import load_channel
        import json
        kit = load_channel(name, config=rt.config)
        if not kit:
            raise ValueError(f"Channel '{name}' not found")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(kit.model_dump(), indent=2), encoding="utf-8")
        emit_output({"ok": True, "path": str(path)}, as_json, f"Exported channel '{name}' to {path}")
    except Exception as exc:
        handle_cli_error(exc, as_json)
